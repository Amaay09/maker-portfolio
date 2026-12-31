from __future__ import annotations

import ast
import re
from typing import Any

from .operations import TYPED_OPERATION_ADAPTER
from .schemas import (
    AxisParallelEdgeReference, DatumAxis, DatumFrame, DatumPlane, DatumPoint,
    DesignSpec, ExtremeFaceReference, Feature, HoleFeature, PlanarFaceReference,
    PrincipalAxisReference, SketchFeature, ExtrudeFeature,
)


def _expr(value: Any) -> Any:
    if isinstance(value, list): return [_expr(item) for item in value]
    if isinstance(value, dict): return {key: _expr(item) for key, item in value.items()}
    if not isinstance(value, str) or "$" not in value: return value
    tree = ast.parse(value.replace("$", ""), mode="eval").body

    def convert(node):
        if isinstance(node, ast.Constant): return {"kind": "literal", "value": float(node.value)}
        if isinstance(node, ast.Name): return {"kind": "parameter", "parameter": node.id}
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return {"kind": "multiply", "left": {"kind": "literal", "value": -1}, "right": convert(node.operand)}
        if isinstance(node, ast.BinOp):
            kind = {ast.Add: "add", ast.Sub: "subtract", ast.Mult: "multiply", ast.Div: "divide"}.get(type(node.op))
            if not kind: raise ValueError(f"Legacy expression uses an unsupported operator: {value}")
            return {"kind": kind, "left": convert(node.left), "right": convert(node.right)}
        raise ValueError(f"Legacy expression cannot be migrated safely: {value}")
    return convert(tree)


def migrate_v1_to_v2(spec: DesignSpec) -> DesignSpec:
    if spec.schema_version in {"2.0", "3.0"}: return spec.model_copy(deep=True)
    features = []
    for legacy in spec.features:
        if not isinstance(legacy, Feature):
            features.append(legacy); continue
        p = _expr(legacy.params)
        base = {"id": legacy.id, "operation": legacy.operation, "inputs": legacy.inputs}
        if legacy.operation == "circular_pattern" and p.get("cut") == "hole":
            features.append(HoleFeature(id=legacy.id, operation="hole", inputs=legacy.inputs,
                                        diameter=p["diameter"], positions=p["positions"], hole_type="through"))
            continue
        if legacy.operation == "extrude" and "points" in p:
            sketch_id = f"{legacy.id}_profile"
            features.append(SketchFeature(id=sketch_id, operation="sketch", elements=[{"kind": "polygon", "points": p["points"]}]))
            features.append(ExtrudeFeature(id=legacy.id, operation="extrude", inputs=[sketch_id], distance=p["height"]))
            continue
        aliases = {
            "centered": lambda v: bool(v),
            "cut": lambda v: v,
        }
        payload = {**base, **{key: aliases.get(key, lambda item: item)(value) for key, value in p.items() if key != "cut"}}
        # Legacy slot and hole imply the same defaults as typed operation v1.
        if legacy.operation == "hole": payload.setdefault("hole_type", "blind" if payload.get("depth") is not None else "through")
        features.append(TYPED_OPERATION_ADAPTER.validate_python(payload))
    parameters = {}
    for key, value in spec.parameters.items():
        parameter = value.model_copy(deep=True)
        parameter.id = key
        if parameter.provenance == "unknown": parameter.provenance = "inferred"
        parameters[key] = parameter
    return DesignSpec(
        schema_version="2.0", revision=spec.revision, name=spec.name, purpose=spec.purpose,
        units="mm", parameters=parameters, features=features,
        relationships=[item.model_copy(deep=True) for item in spec.relationships],
        interfaces=[item.model_copy(deep=True) for item in spec.interfaces],
        manufacturing_profile=spec.manufacturing_profile.model_copy(deep=True) if spec.manufacturing_profile else None,
        requirement_graph=spec.requirement_graph.model_copy(deep=True) if spec.requirement_graph else None,
        result_feature=spec.result_feature,
        manufacturing_intent=spec.manufacturing_intent,
        assumptions=[*spec.assumptions, "Migrated from DesignSpec 1.0 without rewriting its original revision"],
        warnings=spec.warnings,
    )


def migrate_to_v3(spec: DesignSpec) -> DesignSpec:
    """Create a new 3.0 working revision without mutating historical data."""
    if spec.schema_version == "3.0":
        return spec.model_copy(deep=True)
    source_version = spec.schema_version
    typed = migrate_v1_to_v2(spec) if spec.schema_version == "1.0" else spec.model_copy(deep=True)
    parameters = {}
    for key, value in typed.parameters.items():
        parameter = value.model_copy(deep=True)
        parameter.id = key
        # Parameter validation derives the canonical quantity from its internal
        # unit. Confirmed facts become immutable planning constraints in 3.0.
        parameter.quantity_type = {
            "mm": "length", "mm2": "area", "mm3": "volume",
            "deg": "angle", "count": "count", "ratio": "ratio",
        }[parameter.unit]
        parameter.locked = parameter.locked or parameter.provenance == "user_confirmed"
        parameters[key] = parameter
    features = [feature.model_copy(deep=True) for feature in typed.features]
    axis_vectors = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
    for feature in features:
        for field in ("face", "face_selector"):
            selector = getattr(feature, field, None)
            if not isinstance(selector, str):
                continue
            match = re.fullmatch(r"([<>+-])([XYZ])", selector.strip())
            if not match:
                continue
            operator, axis_name = match.groups()
            reference_id = f"ref_{feature.id}_{field}"
            if operator in {">", "<"}:
                reference = ExtremeFaceReference(
                    id=reference_id,
                    axis=PrincipalAxisReference(axis=axis_name.lower()),
                    side="max" if operator == ">" else "min",
                    surface_type="planar", expected_count=1,
                )
            else:
                normal = axis_vectors[axis_name]
                if operator == "-":
                    normal = tuple(-value for value in normal)
                reference = PlanarFaceReference(
                    id=reference_id, normal=normal, side="any", expected_count=1,
                )
            setattr(feature, field, reference)
        selector = getattr(feature, "selector", None)
        if isinstance(selector, str):
            match = re.fullmatch(r"\|([XYZ])", selector.strip())
            if match:
                setattr(feature, "selector", AxisParallelEdgeReference(
                    id=f"ref_{feature.id}_selector",
                    axis=PrincipalAxisReference(axis=match.group(1).lower()),
                    expected_count=None,
                ))

    datums = [datum.model_copy(deep=True) for datum in typed.datums]
    if not datums:
        datums = [
            DatumPoint(id="origin", coordinates=(0, 0, 0), semantic_role="world origin"),
            DatumAxis(id="x_axis", direction=(1, 0, 0), semantic_role="world X axis"),
            DatumAxis(id="y_axis", direction=(0, 1, 0), semantic_role="world Y axis"),
            DatumAxis(id="z_axis", direction=(0, 0, 1), semantic_role="world Z axis"),
            DatumPlane(id="xy_plane", normal=(0, 0, 1), x_direction=(1, 0, 0), semantic_role="world XY plane"),
            DatumPlane(id="xz_plane", normal=(0, 1, 0), x_direction=(1, 0, 0), semantic_role="world XZ plane"),
            DatumPlane(id="yz_plane", normal=(1, 0, 0), x_direction=(0, 1, 0), semantic_role="world YZ plane"),
            DatumFrame(id="world_frame", origin=(0, 0, 0), x_direction=(1, 0, 0), y_direction=(0, 1, 0)),
        ]
    return DesignSpec(
        schema_version="3.0", revision=typed.revision, name=typed.name,
        purpose=typed.purpose, units="mm", parameters=parameters,
        datums=datums, features=features,
        relationships=[item.model_copy(deep=True) for item in typed.relationships],
        interfaces=[item.model_copy(deep=True) for item in typed.interfaces],
        manufacturing_profile=typed.manufacturing_profile.model_copy(deep=True) if typed.manufacturing_profile else None,
        requirement_graph=typed.requirement_graph.model_copy(deep=True) if typed.requirement_graph else None,
        result_feature=typed.result_feature,
        manufacturing_intent=typed.manufacturing_intent,
        assumptions=[
            *typed.assumptions,
            f"Migrated from DesignSpec {source_version} into a new 3.0 working revision without rewriting history",
        ],
        warnings=typed.warnings,
    )
