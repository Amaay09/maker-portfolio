from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .schemas import (
    BinaryExpr, BooleanFeature, BoxFeature, CylinderFeature, DesignSpec,
    ExtremeFaceReference, LiteralExpr, PadFeature, PocketFeature,
    PrincipalAxisReference, ShellFeature, SphereFeature, TranslateFeature,
)
from .operations import REGISTRY


def _binary(kind: str, left: Any, right: Any) -> BinaryExpr:
    if isinstance(left, (int, float)):
        left = LiteralExpr(value=float(left))
    if isinstance(right, (int, float)):
        right = LiteralExpr(value=float(right))
    return BinaryExpr(kind=kind, left=deepcopy(left), right=deepcopy(right))


def _feature_id(message: str) -> str | None:
    match = re.search(r"Feature\s+'?([A-Za-z][A-Za-z0-9_-]*)'?", message)
    return match.group(1) if match else None


def _unique_id(spec: DesignSpec, base: str) -> str:
    used = {feature.id for feature in spec.features}
    if base not in used:
        return base
    index = 2
    while f"{base}_{index}" in used:
        index += 1
    return f"{base}_{index}"


def _z_open_side(selector: Any) -> str | None:
    if isinstance(selector, str):
        if selector.startswith(">Z"):
            return "max"
        if selector.startswith("<Z"):
            return "min"
        return None
    if isinstance(selector, ExtremeFaceReference) and isinstance(selector.axis, PrincipalAxisReference):
        return selector.side if selector.axis.axis == "z" else None
    return None


def _prune_unused_features(spec: DesignSpec) -> DesignSpec:
    """Remove superseded construction branches after a topology repair."""
    by_id = {feature.id: feature for feature in spec.features}
    used: set[str] = set()
    pending = [spec.result_feature]
    while pending:
        current = pending.pop()
        if current in used or current not in by_id:
            continue
        used.add(current)
        pending.extend(by_id[current].inputs)
    spec.features = [feature for feature in spec.features if feature.id in used]
    return spec


def _dependency_repair(spec: DesignSpec, diagnostic: str) -> tuple[DesignSpec, dict] | None:
    legacy = re.search(
        r"Feature\s+'?([A-Za-z][A-Za-z0-9_-]*)'?\s+\(([^)]+)\)\s+requires "
        r"(exactly one input|at least two inputs)", diagnostic,
    )
    current = re.search(
        r"Feature\s+'?([A-Za-z][A-Za-z0-9_-]*)'?\s+\(([^)]+)\)\s+requires "
        r"(\d+)\.\.([^ ]+) input\(s\); got (\d+)", diagnostic,
    )
    match = legacy or current
    if not match:
        return None
    index = next((i for i, feature in enumerate(spec.features) if feature.id == match.group(1)), -1)
    if index <= 0:
        return None
    repaired = spec.model_copy(deep=True)
    feature = repaired.features[index]
    previous = repaired.features[index - 1].id
    operation = match.group(2)
    definition = REGISTRY.get(operation)
    unary = (
        (legacy is not None and match.group(3) == "exactly one input")
        or (current is not None and definition is not None
            and definition.minimum_inputs == definition.maximum_inputs == 1)
    )
    if unary:
        feature.inputs = [previous]
        return repaired, {
            "strategy": "dependency_unary",
            "failing_feature": feature.id,
            "outcome": f"Connected {feature.operation} to preceding feature {previous}",
        }

    # Only variadic solid booleans can be dependency-repaired without guessing
    # the distinct semantic roles of typed inputs such as [base, profile].
    if definition is not None and operation not in {"union", "subtract", "intersect"}:
        return None
    by_id = {item.id: item for item in repaired.features[:index]}
    ancestors: set[str] = set()
    pending = [previous]
    while pending:
        current = pending.pop()
        for source in by_id.get(current).inputs if current in by_id else []:
            if source not in ancestors:
                ancestors.add(source)
                pending.append(source)
    independent = [item.id for item in repaired.features[:index - 1] if item.id not in ancestors]
    if not independent:
        return None
    feature.inputs = [independent[-1], previous]
    return repaired, {
        "strategy": "dependency_boolean",
        "failing_feature": feature.id,
        "outcome": f"Connected {feature.operation} base {independent[-1]} and tool {previous}",
    }


def _primitive_ancestor(spec: DesignSpec, feature_id: str, primitive_types: tuple[type, ...]):
    by_id = {feature.id: feature for feature in spec.features}
    pending = [feature_id]
    visited: set[str] = set()
    while pending:
        current_id = pending.pop()
        if current_id in visited:
            continue
        visited.add(current_id)
        current = by_id.get(current_id)
        if isinstance(current, primitive_types):
            return current
        if current:
            pending.extend(reversed(current.inputs))
    return None


def _replace_shell_with_boolean(spec: DesignSpec, diagnostic: str) -> tuple[DesignSpec, dict] | None:
    """Replace fragile primitive shelling with explicit inner-solid subtraction.

    This is topology-driven rather than object-name-driven: the same strategies
    cover boxes/enclosures, cylinders/cups, and trimmed spheres/domelike vessels.
    """
    failing_id = _feature_id(diagnostic)
    index = next((i for i, feature in enumerate(spec.features) if feature.id == failing_id), -1)
    if index < 0 or not isinstance(spec.features[index], ShellFeature):
        return None
    shell = spec.features[index]
    if not shell.inputs:
        return None
    open_side = _z_open_side(shell.face_selector)
    if open_side is None:
        return None
    primitive = _primitive_ancestor(spec, shell.inputs[0], (SphereFeature, CylinderFeature, BoxFeature))
    if primitive is None:
        return None

    repaired = spec.model_copy(deep=True)
    shell = repaired.features[index]
    primitive = _primitive_ancestor(repaired, shell.inputs[0], (SphereFeature, CylinderFeature, BoxFeature))
    prefix = re.sub(r"[^A-Za-z0-9_-]", "_", shell.id)
    additions = []

    if isinstance(primitive, SphereFeature):
        inner_id = _unique_id(repaired, f"{prefix}_inner_sphere")
        hollow_id = _unique_id(repaired, f"{prefix}_hollow_sphere")
        clip_id = _unique_id(repaired, f"{prefix}_halfspace")
        moved_clip_id = _unique_id(repaired, f"{prefix}_positioned_halfspace")
        radius = deepcopy(primitive.radius)
        thickness = deepcopy(shell.thickness)
        inner = SphereFeature(id=inner_id, operation="sphere", radius=_binary("subtract", radius, thickness))
        hollow = BooleanFeature(id=hollow_id, operation="subtract", inputs=[primitive.id, inner_id])
        clip = BoxFeature(
            id=clip_id, operation="box",
            width=_binary("multiply", radius, 2.0),
            depth=_binary("multiply", radius, 2.0), height=deepcopy(radius), centered=True,
        )
        direction = -1.0 if open_side == "max" else 1.0
        offset = _binary("multiply", _binary("divide", radius, 2.0), direction)
        moved = TranslateFeature(id=moved_clip_id, operation="translate", inputs=[clip_id], vector=(0.0, 0.0, offset))
        replacement = BooleanFeature(id=shell.id, operation="intersect", inputs=[hollow_id, moved_clip_id])
        additions = [inner, hollow, clip, moved]
        strategy = "sphere_inner_subtraction_and_halfspace"
    elif isinstance(primitive, CylinderFeature):
        inner_id = _unique_id(repaired, f"{prefix}_inner_cylinder")
        moved_inner_id = _unique_id(repaired, f"{prefix}_positioned_inner")
        radius = _binary("subtract", primitive.radius, shell.thickness)
        height = _binary("subtract", primitive.height, shell.thickness)
        inner = CylinderFeature(id=inner_id, operation="cylinder", radius=radius, height=height, centered=primitive.centered)
        if primitive.centered:
            z_offset = _binary("divide", shell.thickness, 2.0)
        else:
            z_offset = deepcopy(shell.thickness)
        if open_side == "min":
            z_offset = 0.0 if not primitive.centered else _binary("multiply", z_offset, -1.0)
        moved = TranslateFeature(id=moved_inner_id, operation="translate", inputs=[inner_id], vector=(0.0, 0.0, z_offset))
        replacement = BooleanFeature(id=shell.id, operation="subtract", inputs=[primitive.id, moved_inner_id])
        additions = [inner, moved]
        strategy = "cylinder_inner_subtraction"
    else:
        inner_id = _unique_id(repaired, f"{prefix}_inner_box")
        moved_inner_id = _unique_id(repaired, f"{prefix}_positioned_inner")
        inner = BoxFeature(
            id=inner_id, operation="box",
            width=_binary("subtract", primitive.width, _binary("multiply", shell.thickness, 2.0)),
            depth=_binary("subtract", primitive.depth, _binary("multiply", shell.thickness, 2.0)),
            height=_binary("subtract", primitive.height, shell.thickness), centered=primitive.centered,
        )
        if primitive.centered:
            xy = 0.0
            z_offset = _binary("divide", shell.thickness, 2.0)
        else:
            xy = deepcopy(shell.thickness)
            z_offset = deepcopy(shell.thickness)
        if open_side == "min":
            z_offset = 0.0 if not primitive.centered else _binary("multiply", z_offset, -1.0)
        moved = TranslateFeature(id=moved_inner_id, operation="translate", inputs=[inner_id], vector=(xy, xy, z_offset))
        replacement = BooleanFeature(id=shell.id, operation="subtract", inputs=[primitive.id, moved_inner_id])
        additions = [inner, moved]
        strategy = "box_inner_subtraction"

    repaired.features[index:index + 1] = [*additions, replacement]
    repaired = _prune_unused_features(repaired)
    return repaired, {
        "repair_id": "shell.explicit_inner_subtraction",
        "diagnostic_code": "kernel.shell_failure",
        "operation": "shell",
        "strategy": strategy,
        "failing_feature": shell.id,
        "outcome": "Replaced a fragile shell with explicit outer-minus-inner solid construction",
        "preserved": "Confirmed dimensions, wall thickness, open-face direction, and result feature id",
        "approval_required": False,
        "material_change": False,
    }


def replace_shell_with_boolean(spec: DesignSpec, feature_id: str) -> tuple[DesignSpec, dict] | None:
    """Public, feature-addressed shell equivalence used by strategy search."""
    return _replace_shell_with_boolean(spec, f"Feature '{feature_id}' (shell) failed")


def _flip_profile_direction(spec: DesignSpec, diagnostic: str) -> tuple[DesignSpec, dict] | None:
    failing_id = _feature_id(diagnostic)
    index = next((i for i, feature in enumerate(spec.features) if feature.id == failing_id), -1)
    if index < 0:
        return None
    feature = spec.features[index]
    repaired = spec.model_copy(deep=True)
    replacement = repaired.features[index]
    if isinstance(feature, PadFeature) and not feature.both:
        replacement.direction = "reverse" if feature.direction == "forward" else "forward"
        repair_id = "pad.flip_profile_normal"
        code = "boolean.disconnected"
    elif (isinstance(feature, PocketFeature) and not feature.both
          and feature.termination == "blind"):
        replacement.direction = "outward" if feature.direction == "inward" else "inward"
        repair_id = "pocket.flip_profile_normal"
        code = "boolean.no_intersection"
    else:
        return None
    return repaired, {
        "repair_id": repair_id,
        "diagnostic_code": code,
        "operation": feature.operation,
        "strategy": "flip_profile_normal",
        "failing_feature": feature.id,
        "outcome": f"Tried the opposite local profile normal for {feature.operation}",
        "preserved": "Feature depth, parameter references, dependencies, and additive/subtractive role",
        "approval_required": True,
        "material_change": True,
        "changed_fields": ["direction"],
    }


@dataclass(frozen=True)
class RepairDefinition:
    id: str
    operations: tuple[str, ...]
    diagnostic_codes: tuple[str, ...]
    levels: tuple[int, ...]
    preservation_contract: str
    approval_required: bool
    handler: Any


REPAIR_REGISTRY = (
    RepairDefinition(
        id="shell.explicit_inner_subtraction", operations=("shell",),
        diagnostic_codes=("kernel.shell_failure", "kernel.brep_failure"), levels=(1, 2, 3),
        preservation_contract="Preserve confirmed outer dimensions, thickness, opening side, and result id",
        approval_required=False, handler=_replace_shell_with_boolean,
    ),
    RepairDefinition(
        id="pad.flip_profile_normal", operations=("pad",),
        diagnostic_codes=("boolean.disconnected", "boolean.no_connected_addition"), levels=(1, 2, 3),
        preservation_contract="Preserve distance, profile, dependencies, and additive role; disclose direction change",
        approval_required=True, handler=_flip_profile_direction,
    ),
    RepairDefinition(
        id="pocket.flip_profile_normal", operations=("pocket",),
        diagnostic_codes=("boolean.no_intersection",), levels=(1, 2, 3),
        preservation_contract="Preserve depth, profile, dependencies, and subtractive role; disclose direction change",
        approval_required=True, handler=_flip_profile_direction,
    ),
)


def _diagnostic_code(diagnostic: str) -> str:
    known = sorted(
        {code for definition in REPAIR_REGISTRY for code in definition.diagnostic_codes},
        key=len, reverse=True,
    )
    lower = diagnostic.lower()
    for code in known:
        if code.lower() in lower:
            return code
    if "brep" in lower and "shell" in lower:
        return "kernel.brep_failure"
    if "(shell) failed" in lower:
        return "kernel.shell_failure"
    return "unclassified"


def repair_catalog() -> list[dict[str, Any]]:
    return [{
        "id": definition.id,
        "operations": list(definition.operations),
        "diagnostic_codes": list(definition.diagnostic_codes),
        "levels": list(definition.levels),
        "preservation_contract": definition.preservation_contract,
        "approval_required": definition.approval_required,
    } for definition in REPAIR_REGISTRY]


def apply_deterministic_repair(spec: DesignSpec, diagnostic: str, level: int) -> tuple[DesignSpec, dict] | None:
    dependency = _dependency_repair(spec, diagnostic)
    if dependency:
        repaired, detail = dependency
        detail.update({
            "repair_id": f"graph.{detail['strategy']}",
            "diagnostic_code": "graph.missing_dependency",
            "operation": next((feature.operation for feature in spec.features
                               if feature.id == detail.get("failing_feature")), "unknown"),
            "approval_required": False, "material_change": False,
            "preserved": "Feature identity, values, and semantic operation",
        })
        return repaired, detail
    code = _diagnostic_code(diagnostic)
    failing_id = _feature_id(diagnostic)
    operation = next((feature.operation for feature in spec.features if feature.id == failing_id), None)
    for definition in REPAIR_REGISTRY:
        if level not in definition.levels or operation not in definition.operations:
            continue
        if code not in definition.diagnostic_codes:
            continue
        result = definition.handler(spec, diagnostic)
        if result:
            return result
    return None
