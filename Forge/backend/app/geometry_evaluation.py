from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from time import perf_counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .cad_engine import engine
from .operations import REGISTRY
from .schemas import (
    AlignFeature, AxisParallelEdgeReference, BooleanFeature, BoxFeature,
    ChamferFeature, CircleElement, CircularPatternFeature, ConeFeature,
    ConstrainedSketchFeature, CounterboreHoleFeature, CylinderFeature,
    DesignSpec, DraftFeature, ExtremeFaceReference, ExtrudeFeature,
    FaceWorkplaneFeature, FilletFeature, FixPointConstraint, HoleFeature,
    HorizontalConstraint, LengthConstraint, LinearPatternFeature, LoftFeature,
    MirrorFeature, PadFeature, Parameter, ParameterExpr, PlanarFaceReference,
    PocketFeature, PrincipalAxisReference, RectangleElement, RevolveAddFeature,
    RevolveCutFeature, RevolveFeature, RibFeature, RotateFeature, ShellFeature,
    SketchFeature, SketchLineNode, SketchPointNode, SketchProfileLoop,
    SlotCutFeature, SphereFeature, SplitFeature, SpotfaceFeature, SweepFeature,
    TranslateFeature, VerticalConstraint, WedgeFeature,
)


SUITE_VERSION = "cad-geometry-1.0"


class GeometryExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body_count: int = 1
    bounds: tuple[float, float, float] | None = None
    volume: float | None = None
    relative_tolerance: float = Field(default=1e-6, gt=0, le=0.1)


class GeometryCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    category: str
    description: str
    operations: list[str]
    spec: DesignSpec
    expectation: GeometryExpectation = Field(default_factory=GeometryExpectation)
    parameter_sweeps: list[dict[str, float]] = Field(default_factory=list)
    export_check: bool = False


class GeometryFailure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    category: str
    operations: list[str]
    errors: list[str]


class GeometryEvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suite_version: str = SUITE_VERSION
    started_at: str
    duration_ms: int
    total: int
    passed: int
    failed: int
    pass_rate: float = Field(ge=0, le=1)
    rebuilds: int
    exports_validated: int
    operation_coverage: dict[str, Any]
    operation_results: dict[str, dict[str, int | float]]
    category_results: dict[str, dict[str, int | float]]
    failures: list[GeometryFailure]


def _top(reference_id: str) -> ExtremeFaceReference:
    return ExtremeFaceReference(
        id=reference_id, axis=PrincipalAxisReference(axis="z"), side="max",
        surface_type="planar", expected_count=1,
    )


def _side(reference_id: str) -> PlanarFaceReference:
    return PlanarFaceReference(id=reference_id, normal=(1, 0, 0), expected_count=1)


def _spec(name: str, features: list[Any], result: str,
          parameters: dict[str, Parameter] | None = None) -> DesignSpec:
    return DesignSpec(
        schema_version="3.0", name=name, purpose="Deterministic geometry evaluation",
        parameters=parameters or {}, features=features, result_feature=result,
    )


def _case(case_id: str, category: str, description: str, spec: DesignSpec,
          *, bounds: tuple[float, float, float] | None = None,
          volume: float | None = None, parameter_sweeps: list[dict[str, float]] | None = None,
          export_check: bool = False) -> GeometryCase:
    operations = list(dict.fromkeys(feature.operation for feature in spec.features))
    return GeometryCase(
        id=case_id, category=category, description=description,
        operations=operations, spec=spec,
        expectation=GeometryExpectation(bounds=bounds, volume=volume),
        parameter_sweeps=parameter_sweeps or [], export_check=export_check,
    )


def _constrained_pad() -> GeometryCase:
    parameters = {
        "boss_width": Parameter(id="boss_width", value=5, label="Boss width", min=1, max=12, locked=True, provenance="user_confirmed"),
        "boss_depth": Parameter(id="boss_depth", value=4, label="Boss depth", min=1, max=12, locked=True, provenance="user_confirmed"),
        "boss_height": Parameter(id="boss_height", value=3, label="Boss height", min=1, max=8, locked=True, provenance="user_confirmed"),
    }
    sketch = ConstrainedSketchFeature(
        id="profile", operation="constrained_sketch", inputs=["top_plane"],
        points=[
            SketchPointNode(id="p0", position=(-2, -2)), SketchPointNode(id="p1", position=(2, -2)),
            SketchPointNode(id="p2", position=(2, 2)), SketchPointNode(id="p3", position=(-2, 2)),
        ],
        curves=[
            SketchLineNode(id="bottom", start="p0", end="p1"), SketchLineNode(id="right", start="p1", end="p2"),
            SketchLineNode(id="top", start="p2", end="p3"), SketchLineNode(id="left", start="p3", end="p0"),
        ],
        constraints=[
            FixPointConstraint(id="anchor", point="p0", position=(-2.5, -2)),
            HorizontalConstraint(id="bottom_h", line="bottom"),
            LengthConstraint(id="width", line="bottom", value=ParameterExpr(parameter="boss_width")),
            VerticalConstraint(id="right_v", line="right"),
            LengthConstraint(id="depth", line="right", value=ParameterExpr(parameter="boss_depth")),
            HorizontalConstraint(id="top_h", line="top"), VerticalConstraint(id="left_v", line="left"),
        ],
        profiles=[SketchProfileLoop(id="outer", curve_ids=["bottom", "right", "top", "left"])],
    )
    spec = _spec("Constrained face pad", [
        BoxFeature(id="body", operation="box", width=20, depth=20, height=5),
        FaceWorkplaneFeature(id="top_plane", operation="face_workplane", inputs=["body"], face=_top("pad_top")),
        sketch,
        PadFeature(id="boss", operation="pad", inputs=["body", "profile"], distance=ParameterExpr(parameter="boss_height")),
    ], "boss", parameters)
    return _case(
        "profile-face-pad", "profile_feature", "Constrained profile attached to a persistent face and padded",
        spec, bounds=(20, 20, 8), volume=2060, parameter_sweeps=[{"boss_width": 8}, {"boss_height": 5}],
        export_check=True,
    )


def geometry_corpus() -> list[GeometryCase]:
    pi = 3.141592653589793
    cases = [
        _case("primitive-box", "primitive", "Centered box", _spec("Box", [BoxFeature(id="result", operation="box", width=10, depth=8, height=6)], "result"), bounds=(10, 8, 6), volume=480),
        _case("primitive-cylinder", "primitive", "Centered cylinder", _spec("Cylinder", [CylinderFeature(id="result", operation="cylinder", radius=2, height=10, centered=True)], "result"), bounds=(4, 4, 10), volume=pi * 40),
        _case("primitive-cone", "primitive", "Conical frustum", _spec("Cone", [ConeFeature(id="result", operation="cone", radius1=5, radius2=2, height=10)], "result"), bounds=(10, 10, 10)),
        _case("primitive-wedge", "primitive", "Truncated wedge", _spec("Wedge", [WedgeFeature(id="result", operation="wedge", width=10, depth=8, height=5, top_height=2)], "result"), bounds=(10, 8, 5), volume=280),
        _case("primitive-sphere", "primitive", "Sphere", _spec("Sphere", [SphereFeature(id="result", operation="sphere", radius=5)], "result"), bounds=(10, 10, 10), volume=4 / 3 * pi * 125),
        _case("profile-extrude", "profile_feature", "Literal rectangle extrusion", _spec("Extrude", [SketchFeature(id="profile", operation="sketch", elements=[RectangleElement(kind="rectangle", width=10, height=6)]), ExtrudeFeature(id="result", operation="extrude", inputs=["profile"], distance=4)], "result"), bounds=(10, 6, 4), volume=240),
        _constrained_pad(),
        _case("profile-pocket", "profile_feature", "Through-all face pocket", _spec("Pocket", [BoxFeature(id="body", operation="box", width=20, depth=20, height=5), FaceWorkplaneFeature(id="plane", operation="face_workplane", inputs=["body"], face=_top("pocket_top")), SketchFeature(id="profile", operation="sketch", inputs=["plane"], elements=[RectangleElement(kind="rectangle", width=5, height=5)]), PocketFeature(id="result", operation="pocket", inputs=["body", "profile"], termination="through_all")], "result"), bounds=(20, 20, 5), volume=1875),
        _case("profile-revolve", "profile_feature", "Standalone revolved cylinder", _spec("Revolve", [SketchFeature(id="profile", operation="sketch", plane="XZ", elements=[RectangleElement(kind="rectangle", width=5, height=10, center=(2.5, 5))]), RevolveFeature(id="result", operation="revolve", inputs=["profile"], angle=360, axis_start=(0, 0), axis_end=(0, 1))], "result"), bounds=(10, 10, 10)),
        _case("profile-revolve-add", "profile_feature", "Revolved annular boss", _spec("Revolve add", [CylinderFeature(id="body", operation="cylinder", radius=5, height=10), SketchFeature(id="profile", operation="sketch", plane="XZ", elements=[RectangleElement(kind="rectangle", width=2, height=2, center=(5, 5))]), RevolveAddFeature(id="result", operation="revolve_add", inputs=["body", "profile"], angle=360)], "result"), bounds=(12, 12, 10)),
        _case("profile-revolve-cut", "profile_feature", "Revolved shaft groove", _spec("Revolve cut", [CylinderFeature(id="body", operation="cylinder", radius=5, height=10), SketchFeature(id="profile", operation="sketch", plane="XZ", elements=[RectangleElement(kind="rectangle", width=2, height=2, center=(5, 5))]), RevolveCutFeature(id="result", operation="revolve_cut", inputs=["body", "profile"], angle=360)], "result"), bounds=(10, 10, 10)),
        _case("path-sweep", "path_feature", "Circular profile along a polyline", _spec("Sweep", [SketchFeature(id="profile", operation="sketch", elements=[CircleElement(kind="circle", radius=2)]), SweepFeature(id="result", operation="sweep", inputs=["profile"], path=[(0, 0, 0), (0, 0, 20)])], "result"), bounds=(4, 4, 20)),
        _case("transition-loft", "transition_feature", "Loft between two rectangles", _spec("Loft", [SketchFeature(id="lower", operation="sketch", origin=(0, 0, 0), elements=[RectangleElement(kind="rectangle", width=10, height=10)]), SketchFeature(id="upper", operation="sketch", origin=(0, 0, 10), elements=[RectangleElement(kind="rectangle", width=5, height=5)]), LoftFeature(id="result", operation="loft", inputs=["lower", "upper"])], "result"), bounds=(10, 10, 10), volume=583.333333),
        _case("modify-shell", "modify_feature", "Open-top shell", _spec("Shell", [BoxFeature(id="body", operation="box", width=20, depth=20, height=10), ShellFeature(id="result", operation="shell", inputs=["body"], thickness=1, face_selector=_top("shell_top"))], "result"), bounds=(20, 20, 10)),
        _case("boolean-union", "boolean", "Connected union", _spec("Union", [BoxFeature(id="base", operation="box", width=10, depth=10, height=5), BoxFeature(id="other", operation="box", width=10, depth=10, height=5), TranslateFeature(id="moved", operation="translate", inputs=["other"], vector=(8, 0, 0)), BooleanFeature(id="result", operation="union", inputs=["base", "moved"])], "result"), bounds=(18, 10, 5), volume=900),
        _case("boolean-subtract", "boolean", "Central subtraction", _spec("Subtract", [BoxFeature(id="base", operation="box", width=20, depth=20, height=10), BoxFeature(id="tool", operation="box", width=10, depth=10, height=10), BooleanFeature(id="result", operation="subtract", inputs=["base", "tool"])], "result"), bounds=(20, 20, 10), volume=3000),
        _case("boolean-intersect", "boolean", "Overlapping intersection", _spec("Intersect", [BoxFeature(id="base", operation="box", width=10, depth=10, height=10), BoxFeature(id="tool", operation="box", width=10, depth=10, height=10), TranslateFeature(id="moved", operation="translate", inputs=["tool"], vector=(5, 0, 0)), BooleanFeature(id="result", operation="intersect", inputs=["base", "moved"])], "result"), bounds=(5, 10, 10), volume=500),
        _case("transform-rotate", "transform", "Rotate a rectangular body", _spec("Rotate", [BoxFeature(id="body", operation="box", width=10, depth=4, height=2), RotateFeature(id="result", operation="rotate", inputs=["body"], angle=90)], "result"), bounds=(4, 10, 2), volume=80),
        _case("transform-mirror", "transform", "Mirror a translated body", _spec("Mirror", [BoxFeature(id="body", operation="box", width=4, depth=4, height=4), TranslateFeature(id="moved", operation="translate", inputs=["body"], vector=(5, 0, 0)), MirrorFeature(id="result", operation="mirror", inputs=["moved"], plane="YZ")], "result"), bounds=(4, 4, 4), volume=64),
        _case("transform-align", "transform", "Align one body to a target", _spec("Align", [BoxFeature(id="moving", operation="box", width=2, depth=2, height=2), BoxFeature(id="target", operation="box", width=4, depth=4, height=4), TranslateFeature(id="target_moved", operation="translate", inputs=["target"], vector=(10, 0, 0)), AlignFeature(id="result", operation="align", inputs=["moving", "target_moved"], axis="x", source_anchor="max", target_anchor="min")], "result"), bounds=(2, 2, 2), volume=8),
        _case("cut-hole", "cut_feature", "Through hole", _spec("Hole", [BoxFeature(id="body", operation="box", width=20, depth=20, height=5), HoleFeature(id="result", operation="hole", inputs=["body"], diameter=4, face=_top("hole_top"))], "result"), bounds=(20, 20, 5)),
        _case("cut-slot", "cut_feature", "Blind rounded slot", _spec("Slot", [BoxFeature(id="body", operation="box", width=20, depth=20, height=5), SlotCutFeature(id="result", operation="slot", inputs=["body"], length=10, width=3, depth=2, face=_top("slot_top"))], "result"), bounds=(20, 20, 5)),
        _case("cut-counterbore", "cut_feature", "Counterbored hole", _spec("Counterbore", [BoxFeature(id="body", operation="box", width=20, depth=20, height=5), CounterboreHoleFeature(id="result", operation="counterbore_hole", inputs=["body"], hole_diameter=4, counterbore_diameter=8, counterbore_depth=2, face=_top("cb_top"))], "result"), bounds=(20, 20, 5), export_check=True),
        _case("cut-spotface", "cut_feature", "Flat spotface", _spec("Spotface", [BoxFeature(id="body", operation="box", width=20, depth=20, height=5), SpotfaceFeature(id="result", operation="spotface", inputs=["body"], diameter=8, depth=1, face=_top("sf_top"))], "result"), bounds=(20, 20, 5)),
        _case("add-rib", "add_feature", "Straight face rib", _spec("Rib", [BoxFeature(id="body", operation="box", width=20, depth=20, height=5), RibFeature(id="result", operation="rib", inputs=["body"], face=_top("rib_top"), start=(-7, 0), end=(7, 0), thickness=2, height=5)], "result"), bounds=(20, 20, 10), volume=2140),
        _case("modify-draft", "modify_feature", "Draft one side face", _spec("Draft", [BoxFeature(id="body", operation="box", width=10, depth=10, height=10), DraftFeature(id="result", operation="draft", inputs=["body"], face=_side("draft_side"), pull_direction=(0, 0, 1), angle=5, neutral_plane_origin=(0, 0, -5), neutral_plane_normal=(0, 0, 1))], "result"), bounds=(10, 10, 10)),
        _case("modify-split", "modify_feature", "Retain positive split side", _spec("Split", [BoxFeature(id="body", operation="box", width=20, depth=20, height=10), SplitFeature(id="result", operation="split", inputs=["body"], plane_origin=(0, 0, 2), keep="positive")], "result"), bounds=(20, 20, 3), volume=1200),
        _case("pattern-linear", "pattern", "Connected linear pattern", _spec("Linear pattern", [BoxFeature(id="seed", operation="box", width=10, depth=10, height=2), LinearPatternFeature(id="result", operation="linear_pattern", inputs=["seed"], direction=(1, 0, 0), spacing=8, count=2)], "result"), bounds=(18, 10, 2), volume=360),
        _case("pattern-circular", "pattern", "Connected circular pattern", _spec("Circular pattern", [BoxFeature(id="seed", operation="box", width=8, depth=3, height=2), TranslateFeature(id="positioned", operation="translate", inputs=["seed"], vector=(4, 0, 0)), CircularPatternFeature(id="result", operation="circular_pattern", inputs=["positioned"], count=4)], "result"), bounds=(16, 16, 2)),
        _case("edge-fillet", "edge_feature", "Fillet vertical edges", _spec("Fillet", [BoxFeature(id="body", operation="box", width=10, depth=10, height=5), FilletFeature(id="result", operation="fillet", inputs=["body"], radius=1, selector=AxisParallelEdgeReference(id="vertical_edges", axis=PrincipalAxisReference(axis="z"), expected_count=4))], "result"), bounds=(10, 10, 5)),
        _case("edge-chamfer", "edge_feature", "Chamfer vertical edges", _spec("Chamfer", [BoxFeature(id="body", operation="box", width=10, depth=10, height=5), ChamferFeature(id="result", operation="chamfer", inputs=["body"], length=1, selector=AxisParallelEdgeReference(id="chamfer_edges", axis=PrincipalAxisReference(axis="z"), expected_count=4))], "result"), bounds=(10, 10, 5), export_check=True),
    ]
    covered = {operation for case in cases for operation in case.operations}
    missing = set(REGISTRY) - covered
    if missing:
        raise RuntimeError(f"Geometry corpus does not cover operation(s): {sorted(missing)}")
    if len({case.id for case in cases}) != len(cases):
        raise RuntimeError("Geometry corpus case IDs must be unique")
    return cases


def _close(actual: float, expected: float, tolerance: float) -> bool:
    return abs(actual - expected) <= max(1e-7, abs(expected) * tolerance)


def run_geometry_evaluation() -> GeometryEvaluationReport:
    started = datetime.now(timezone.utc).isoformat()
    start = perf_counter()
    cases = geometry_corpus()
    failures: list[GeometryFailure] = []
    category_totals: Counter[str] = Counter()
    category_passes: Counter[str] = Counter()
    operation_totals: Counter[str] = Counter()
    operation_passes: Counter[str] = Counter()
    rebuilds = 0
    exports_validated = 0

    for case in cases:
        category_totals[case.category] += 1
        for operation in case.operations:
            operation_totals[operation] += 1
        errors: list[str] = []
        try:
            bound, diagnostic = engine.bind_references(case.spec)
            expectation = case.expectation
            if diagnostic["body_count"] != expectation.body_count:
                errors.append(f"Expected {expectation.body_count} body, got {diagnostic['body_count']}")
            if expectation.bounds is not None:
                for axis, (actual, expected) in enumerate(zip(diagnostic["bounds"], expectation.bounds)):
                    if not _close(actual, expected, expectation.relative_tolerance):
                        errors.append(f"Bounds axis {axis}: expected {expected:g}, got {actual:g}")
            if expectation.volume is not None and not _close(
                diagnostic["volume"], expectation.volume, expectation.relative_tolerance
            ):
                errors.append(f"Volume: expected {expectation.volume:g}, got {diagnostic['volume']:g}")
            reported = {item["operation"] for item in diagnostic["feature_reports"]}
            missing_reports = set(case.operations) - reported
            if missing_reports:
                errors.append(f"Missing feature reports for {sorted(missing_reports)}")
            for sweep in case.parameter_sweeps:
                rebuilt = bound.model_copy(deep=True)
                for parameter_id, value in sweep.items():
                    if parameter_id not in rebuilt.parameters:
                        raise ValueError(f"Unknown sweep parameter {parameter_id}")
                    rebuilt.parameters[parameter_id].value = value
                sweep_diagnostic = engine.diagnostics(rebuilt)
                rebuilds += 1
                if sweep_diagnostic["body_count"] != 1:
                    errors.append(f"Parameter sweep {sweep} produced {sweep_diagnostic['body_count']} bodies")
            if case.export_check:
                with TemporaryDirectory(prefix="forge-geometry-eval-") as directory:
                    paths = engine.export(bound, Path(directory))
                    if not all(Path(path).stat().st_size > 0 for path in paths.values()):
                        errors.append("Validated export produced an empty artifact")
                    else:
                        exports_validated += 1
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

        if errors:
            failures.append(GeometryFailure(
                case_id=case.id, category=case.category,
                operations=case.operations, errors=errors,
            ))
        else:
            category_passes[case.category] += 1
            for operation in case.operations:
                operation_passes[operation] += 1

    category_results = {
        category: {
            "total": total, "passed": category_passes[category],
            "failed": total - category_passes[category],
            "pass_rate": category_passes[category] / total,
        }
        for category, total in sorted(category_totals.items())
    }
    operation_results = {
        operation: {
            "total": operation_totals[operation], "passed": operation_passes[operation],
            "failed": operation_totals[operation] - operation_passes[operation],
            "pass_rate": operation_passes[operation] / operation_totals[operation],
        }
        for operation in sorted(REGISTRY)
    }
    covered = sorted(operation_totals)
    passed = len(cases) - len(failures)
    return GeometryEvaluationReport(
        started_at=started, duration_ms=round((perf_counter() - start) * 1000),
        total=len(cases), passed=passed, failed=len(failures), pass_rate=passed / len(cases),
        rebuilds=rebuilds, exports_validated=exports_validated,
        operation_coverage={
            "covered": len(covered), "total": len(REGISTRY),
            "rate": len(covered) / len(REGISTRY),
            "missing": sorted(set(REGISTRY) - set(covered)),
        },
        operation_results=operation_results, category_results=category_results,
        failures=failures,
    )

