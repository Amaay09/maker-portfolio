from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .schemas import BinaryExpr, ConstrainedSketchFeature, DesignSpec, Feature, LiteralExpr, ParameterExpr
from .operations import REGISTRY
from .topology import resolve_edges, resolve_faces
from .sketch_solver import compile_solved_sketch, solve_constrained_sketch
from .relationships import RelationshipVerificationError, verify_semantic_relationships
from .validator import validate_spec
from .requirement_graph import verify_requirement_graph
from .engineering_constraints import EngineeringConstraintError, evaluate_engineering_constraints


class CadBuildError(RuntimeError):
    pass


def _eval_expr(value: Any, variables: dict[str, float]) -> Any:
    if isinstance(value, LiteralExpr):
        return value.value
    if isinstance(value, ParameterExpr):
        if value.parameter not in variables:
            raise CadBuildError(f"Unknown parameter in expression: {value.parameter}")
        return variables[value.parameter]
    if isinstance(value, BinaryExpr):
        left, right = _eval_expr(value.left, variables), _eval_expr(value.right, variables)
        operations = {
            "add": lambda: left + right, "subtract": lambda: left - right,
            "multiply": lambda: left * right,
            "divide": lambda: left / right if right != 0 else (_ for _ in ()).throw(CadBuildError("Division by zero in parameter expression")),
            "minimum": lambda: min(left, right), "maximum": lambda: max(left, right),
        }
        return float(operations[value.kind]())
    if hasattr(value, "model_dump"):
        return {key: _eval_expr(item, variables) for key, item in value.model_dump().items()}
    if isinstance(value, dict):
        return {key: _eval_expr(item, variables) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_eval_expr(v, variables) for v in value]
    if not isinstance(value, str) or "$" not in value:
        return value
    expression = value.replace("$", "")
    tree = ast.parse(expression, mode="eval")
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Name, ast.Load, ast.Constant,
               ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd, ast.Pow)
    if any(not isinstance(node, allowed) for node in ast.walk(tree)):
        raise CadBuildError(f"Unsafe parameter expression: {value}")
    unknown = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} - variables.keys()
    if unknown:
        raise CadBuildError(f"Unknown parameters in expression: {', '.join(sorted(unknown))}")
    return float(eval(compile(tree, "<parameter>", "eval"), {"__builtins__": {}}, variables))


def _resolved(feature: Any, variables: dict[str, float]) -> dict[str, Any]:
    if isinstance(feature, Feature):
        return {key: _eval_expr(value, variables) for key, value in feature.params.items()}
    excluded = {"id", "operation", "operation_version", "inputs"}
    return {key: _eval_expr(value, variables) for key, value in feature.__dict__.items() if key not in excluded}


class CadEngine:
    def __init__(self) -> None:
        try:
            import cadquery as cq
            self.cq = cq
        except ImportError:
            self.cq = None

    @property
    def available(self) -> bool:
        return self.cq is not None

    def build(self, spec: DesignSpec):
        result, _ = self.build_with_report(spec)
        return result

    def build_with_report(self, spec: DesignSpec):
        validate_spec(spec)
        if not self.cq:
            raise CadBuildError("CadQuery is unavailable. Run the app with Python 3.12 and install backend requirements.")
        cq = self.cq
        variables = {key: value.value for key, value in spec.parameters.items()}
        datums = {datum.id: datum for datum in spec.datums}
        reference_resolutions: list[dict[str, Any]] = []
        sketch_solve_reports: list[dict[str, Any]] = []
        feature_reports: list[dict[str, Any]] = []
        objects: dict[str, Any] = {}
        for feature in spec.features:
            p = _resolved(feature, variables)
            inputs = [objects[item] for item in feature.inputs]
            def selected_faces(source, selector, field: str):
                if isinstance(selector, str):
                    return source.faces(selector)
                selected, report = resolve_faces(
                    source, selector, datums,
                    lambda value: _eval_expr(value, variables),
                )
                reference_resolutions.append({"feature_id": feature.id, "field": field, **report})
                return selected

            def selected_edges(source, selector, field: str):
                if isinstance(selector, str):
                    return source.edges(selector)
                selected, report = resolve_edges(
                    source, selector, datums,
                    lambda value: _eval_expr(value, variables),
                )
                reference_resolutions.append({"feature_id": feature.id, "field": field, **report})
                return selected
            try:
                if feature.operation == "box":
                    obj = cq.Workplane("XY").box(p["width"], p["depth"], p["height"], centered=(bool(p.get("centered", 1)),) * 3)
                elif feature.operation == "cylinder":
                    centered = bool(p.get("centered", 0))
                    obj = cq.Workplane("XY").circle(p["radius"]).extrude(
                        p["height"] / 2 if centered else p["height"], both=centered
                    )
                elif feature.operation == "cone":
                    obj = cq.Workplane(obj=cq.Solid.makeCone(p["radius1"], p["radius2"], p["height"]))
                elif feature.operation == "wedge":
                    width, depth, height = p["width"], p["depth"], p["height"]
                    top_height = p.get("top_height", 0)
                    points = [
                        (-width / 2, -height / 2),
                        (width / 2, -height / 2),
                        (width / 2, -height / 2 + top_height),
                        (-width / 2, height / 2),
                    ]
                    # Remove a duplicate point for a sharp triangular wedge.
                    if top_height <= 1e-12:
                        points.pop(2)
                    obj = cq.Workplane("XZ").polyline(points).close().extrude(depth / 2, both=True)
                elif feature.operation == "sphere":
                    obj = cq.Workplane("XY").sphere(p["radius"])
                elif feature.operation == "face_workplane":
                    face_selection = selected_faces(inputs[0], getattr(feature, "face"), "face")
                    faces = face_selection.vals()
                    if len(faces) != 1 or str(faces[0].geomType()).upper() != "PLANE":
                        raise CadBuildError("face_workplane requires exactly one planar face")
                    obj = face_selection.workplane(offset=p.get("offset", 0))
                    rotation = p.get("rotation", 0)
                    if abs(rotation) > 1e-12:
                        obj = obj.transformed(rotate=(0, 0, rotation))
                elif feature.operation == "sketch":
                    obj = inputs[0] if inputs else cq.Workplane(
                        p.get("plane", "XY"), origin=tuple(p.get("origin", (0, 0, 0)))
                    )
                    for element in p["elements"]:
                        kind = element["kind"]
                        if kind == "rectangle":
                            cx, cy = element.get("center", (0, 0)); obj = obj.center(cx, cy).rect(element["width"], element["height"]).center(-cx, -cy)
                        elif kind == "circle":
                            cx, cy = element.get("center", (0, 0)); obj = obj.center(cx, cy).circle(element["radius"]).center(-cx, -cy)
                        elif kind == "polygon":
                            obj = obj.polyline([tuple(point) for point in element["points"]]).close()
                        elif kind == "slot":
                            obj = obj.slot2D(element["length"], element["width"], element.get("angle", 0))
                        elif kind == "line":
                            obj = obj.lineTo(*element["to"])
                        elif kind == "arc":
                            obj = obj.threePointArc(tuple(element["through"]), tuple(element["to"]))
                    # Sketch workplanes are intentionally stored for a following solid operation.
                elif feature.operation == "constrained_sketch":
                    if not isinstance(feature, ConstrainedSketchFeature):
                        raise CadBuildError("constrained_sketch requires the typed constraint graph")
                    solved = solve_constrained_sketch(feature, spec.parameters)
                    obj = compile_solved_sketch(
                        feature, solved, cq, origin=tuple(p.get("origin", (0, 0, 0))),
                        workplane=inputs[0] if inputs else None,
                    )
                    sketch_solve_reports.append(solved.report)
                elif feature.operation == "extrude":
                    if isinstance(feature, Feature):
                        pts = [tuple(point) for point in p["points"]]
                        obj = cq.Workplane("XY").polyline(pts).close().extrude(p["height"])
                    else:
                        both = bool(p.get("both", False))
                        obj = inputs[0].extrude(p["distance"] / 2 if both else p["distance"], both=both)
                elif feature.operation == "revolve":
                    obj = inputs[0].revolve(p.get("angle", 360), tuple(p.get("axis_start", (0, 0))), tuple(p.get("axis_end", (0, 1))))
                elif feature.operation == "pad":
                    base, profile = inputs
                    direction = -1 if p.get("direction") == "reverse" else 1
                    both = bool(p.get("both", False))
                    tool = profile.extrude(
                        direction * (p["distance"] / 2 if both else p["distance"]), combine=False,
                        both=both, taper=p.get("draft_angle", 0),
                    )
                    obj = base.union(tool)
                elif feature.operation == "pocket":
                    base, profile = inputs
                    direction = -1 if p.get("direction", "inward") == "inward" else 1
                    if p.get("termination") == "through_all":
                        box = base.val().BoundingBox()
                        span = max(box.xlen, box.ylen, box.zlen) * 4 + 1
                        tool = profile.extrude(
                            span, combine=False, both=True, taper=-p.get("draft_angle", 0),
                        )
                    else:
                        both = bool(p.get("both", False))
                        tool = profile.extrude(
                            direction * (p["depth"] / 2 if both else p["depth"]), combine=False,
                            both=both, taper=-p.get("draft_angle", 0),
                        )
                    obj = base.cut(tool)
                elif feature.operation in {"revolve_add", "revolve_cut"}:
                    base, profile = inputs
                    tool = profile.revolve(
                        p.get("angle", 360), tuple(p.get("axis_start", (0, 0))),
                        tuple(p.get("axis_end", (0, 1))), combine=False,
                    )
                    obj = base.union(tool) if feature.operation == "revolve_add" else base.cut(tool)
                elif feature.operation == "sweep":
                    points = [cq.Vector(*point) for point in p["path"]]
                    if any(points[index].sub(points[index - 1]).Length < 1e-9
                           for index in range(1, len(points))):
                        raise CadBuildError("Sweep path contains consecutive duplicate points")
                    path = cq.Workplane(obj=cq.Wire.makePolygon(points))
                    obj = inputs[0].sweep(path, transition=p.get("transition", "transformed"))
                elif feature.operation == "loft":
                    # CadQuery expects all profiles in one workplane stack. Combine the
                    # wires from typed sketch inputs before lofting.
                    wires = []
                    for source in inputs:
                        pending = list(source.ctx.pendingWires)
                        wires.extend(pending or source.wires().vals())
                    work = cq.Workplane("XY").newObject(wires).toPending()
                    obj = work.loft(ruled=bool(p.get("ruled", False)))
                elif feature.operation == "shell":
                    obj = selected_faces(inputs[0], getattr(feature, "face_selector", ">Z"), "face_selector").shell(-abs(p["thickness"]))
                elif feature.operation == "union":
                    obj = inputs[0]
                    for other in inputs[1:]: obj = obj.union(other)
                elif feature.operation == "subtract":
                    obj = inputs[0]
                    for other in inputs[1:]: obj = obj.cut(other)
                elif feature.operation == "intersect":
                    obj = inputs[0]
                    for other in inputs[1:]: obj = obj.intersect(other)
                elif feature.operation in {"translate", "rotate", "mirror"}:
                    obj = inputs[0]
                    if feature.operation == "translate": obj = obj.translate(tuple(p.get("vector", [0, 0, 0])))
                    elif feature.operation == "rotate": obj = obj.rotate(tuple(p.get("axis_start", [0, 0, 0])), tuple(p.get("axis_end", [0, 0, 1])), p["angle"])
                    else: obj = obj.mirror(p.get("plane", "YZ"))
                elif feature.operation == "align":
                    if len(inputs) < 2: raise CadBuildError("align requires the moving and target bodies")
                    moving, target = inputs[0], inputs[1]
                    axis = p["axis"]
                    source_box, target_box = moving.val().BoundingBox(), target.val().BoundingBox()
                    lookup = {"x": ("xmin", "xmax"), "y": ("ymin", "ymax"), "z": ("zmin", "zmax")}
                    lo, hi = lookup[axis]
                    def anchor(box, name):
                        return getattr(box, lo) if name == "min" else getattr(box, hi) if name == "max" else (getattr(box, lo) + getattr(box, hi)) / 2
                    delta = anchor(target_box, p["target_anchor"]) - anchor(source_box, p["source_anchor"])
                    vector = [0, 0, 0]; vector[{"x": 0, "y": 1, "z": 2}[axis]] = delta
                    obj = moving.translate(tuple(vector))
                elif feature.operation == "hole":
                    work = selected_faces(inputs[0], getattr(feature, "face", ">Z"), "face").workplane().pushPoints([tuple(v) for v in p.get("positions", [[0, 0]])])
                    if p.get("hole_type") == "countersunk":
                        obj = work.cskHole(p["diameter"], p["countersink_diameter"], p.get("countersink_angle", 82), p.get("depth"))
                    elif p.get("hole_type") == "blind" or p.get("depth") is not None:
                        obj = work.hole(p["diameter"], p.get("depth"))
                    else:
                        obj = work.hole(p["diameter"])
                elif feature.operation == "counterbore_hole":
                    work = selected_faces(inputs[0], getattr(feature, "face"), "face").workplane().pushPoints(
                        [tuple(value) for value in p.get("positions", [[0, 0]])]
                    )
                    obj = work.cboreHole(
                        p["hole_diameter"], p["counterbore_diameter"], p["counterbore_depth"],
                        p.get("hole_depth"),
                    )
                elif feature.operation == "spotface":
                    work = selected_faces(inputs[0], getattr(feature, "face"), "face").workplane().pushPoints(
                        [tuple(value) for value in p.get("positions", [[0, 0]])]
                    )
                    if p.get("pilot_diameter") is not None:
                        obj = work.cboreHole(
                            p["pilot_diameter"], p["diameter"], p["depth"], p.get("pilot_depth")
                        )
                    else:
                        obj = work.circle(p["diameter"] / 2).cutBlind(-abs(p["depth"]))
                elif feature.operation == "rib":
                    start, end = p["start"], p["end"]
                    dx, dy = end[0] - start[0], end[1] - start[1]
                    length = (dx * dx + dy * dy) ** 0.5
                    angle = __import__("math").degrees(__import__("math").atan2(dy, dx))
                    work = selected_faces(inputs[0], getattr(feature, "face"), "face").workplane()
                    work = work.center((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
                    work = work.transformed(rotate=(0, 0, angle)).rect(length, p["thickness"])
                    tool = work.extrude(p["height"], combine=False, taper=p.get("draft_angle", 0))
                    obj = inputs[0].union(tool)
                elif feature.operation == "draft":
                    from math import radians
                    from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
                    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

                    base_shape = inputs[0].val()
                    face_selection = selected_faces(inputs[0], getattr(feature, "face"), "face")
                    pull = p["pull_direction"]
                    normal = p["neutral_plane_normal"]
                    origin = p["neutral_plane_origin"]
                    builder = BRepOffsetAPI_DraftAngle(base_shape.wrapped)
                    neutral = gp_Pln(gp_Pnt(*origin), gp_Dir(*normal))
                    for face in face_selection.vals():
                        builder.Add(face.wrapped, gp_Dir(*pull), radians(p["angle"]), neutral, True)
                        if not builder.AddDone():
                            raise CadBuildError(f"OpenCascade rejected the selected draft face ({builder.Status()})")
                    builder.Build()
                    if not builder.IsDone():
                        raise CadBuildError(f"OpenCascade draft construction failed ({builder.Status()})")
                    obj = cq.Workplane(obj=cq.Shape.cast(builder.Shape()))
                elif feature.operation == "split":
                    origin, normal = p["plane_origin"], p["plane_normal"]
                    # Select a deterministic local X direction perpendicular to
                    # the split normal so arbitrary planes are supported.
                    nx, ny, nz = normal
                    trial = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
                    xdir = (
                        trial[1] * nz - trial[2] * ny,
                        trial[2] * nx - trial[0] * nz,
                        trial[0] * ny - trial[1] * nx,
                    )
                    plane = cq.Plane(origin=tuple(origin), xDir=xdir, normal=tuple(normal))
                    box = inputs[0].val().BoundingBox()
                    span = box.DiagonalLength * 4 + 1
                    # Remove the opposite half-space. CadQuery's workplane
                    # split helper re-centres the plane in some parent-chain
                    # configurations; an explicit prismatic half-space honors
                    # the requested world-space plane origin exactly.
                    cutter_direction = -span if p.get("keep") == "positive" else span
                    cutter = cq.Workplane(plane).rect(span * 2, span * 2).extrude(
                        cutter_direction, combine=False
                    )
                    obj = inputs[0].cut(cutter)
                elif feature.operation == "slot":
                    work = selected_faces(inputs[0], getattr(feature, "face", ">Z"), "face").workplane().slot2D(
                        p["length"], p["width"], p.get("angle", 0)
                    )
                    obj = work.cutBlind(-abs(p["depth"])) if p.get("depth") is not None else work.cutThruAll()
                elif feature.operation == "linear_pattern":
                    if isinstance(feature, Feature):
                        obj = inputs[0].faces(p.get("face", ">Z")).workplane().rarray(p["x_spacing"], p["y_spacing"], int(p["x_count"]), int(p["y_count"])).hole(p["diameter"])
                    else:
                        source = inputs[0]; direction = p["direction"]; obj = source
                        magnitude = sum(component * component for component in direction) ** 0.5
                        if magnitude <= 1e-12: raise CadBuildError("Linear pattern direction cannot be zero")
                        direction = [component / magnitude for component in direction]
                        for index in range(1, int(p["count"])):
                            copy = source.translate(tuple(component * p["spacing"] * index for component in direction))
                            obj = obj.union(copy)
                elif feature.operation == "circular_pattern":
                    if isinstance(feature, Feature) and p.get("cut") == "hole":
                        obj = inputs[0].faces(">Z").workplane().pushPoints([tuple(v) for v in p["positions"]]).hole(p["diameter"])
                    else:
                        source = inputs[0]; obj = source
                        step = p.get("angle", 360) / int(p["count"])
                        for index in range(1, int(p["count"])):
                            obj = obj.union(source.rotate(tuple(p["axis_start"]), tuple(p["axis_end"]), step * index))
                elif feature.operation == "fillet":
                    obj = selected_edges(inputs[0], getattr(feature, "selector", "|Z"), "selector").fillet(p["radius"])
                elif feature.operation == "chamfer":
                    obj = selected_edges(inputs[0], getattr(feature, "selector", "|Z"), "selector").chamfer(p["length"])
                else:
                    raise CadBuildError(f"Operation not yet supported by engine: {feature.operation}")

                definition = REGISTRY.get(feature.operation)
                if definition is not None and definition.result_kind == "solid":
                    solids = obj.solids().vals()
                    if not solids:
                        raise CadBuildError("geometry.empty_result: operation produced no solid")
                    if len(solids) != 1:
                        raise CadBuildError(
                            f"geometry.multiple_solids: operation produced {len(solids)} disconnected solids; "
                            "the current compiler requires one connected mechanical part"
                        )
                    if not solids[0].isValid():
                        raise CadBuildError("geometry.invalid_brep: operation produced an invalid solid")
                    volume = float(solids[0].Volume())
                    if volume <= 1e-12:
                        raise CadBuildError("geometry.zero_volume: operation produced zero volume")
                    base_volume = None
                    first_input_is_solid = (
                        bool(definition.accepted_input_kinds)
                        and "solid" in definition.accepted_input_kinds[0]
                    ) or definition.variadic_input_kind == "solid"
                    if inputs and first_input_is_solid:
                        base_solids = inputs[0].solids().vals()
                        if base_solids:
                            base_volume = float(sum(item.Volume() for item in base_solids))
                    delta = None if base_volume is None else volume - base_volume
                    tolerance = max(1e-8, (base_volume or volume) * 1e-9)
                    additive = {"pad", "revolve_add", "rib", "union"}
                    subtractive = {
                        "pocket", "revolve_cut", "hole", "counterbore_hole", "spotface",
                        "slot", "subtract", "intersect", "shell", "split",
                    }
                    if base_volume is not None and feature.operation in additive and delta <= tolerance:
                        raise CadBuildError(
                            "boolean.no_connected_addition: the additive feature did not add connected material"
                        )
                    if base_volume is not None and feature.operation in subtractive and delta >= -tolerance:
                        raise CadBuildError(
                            "boolean.no_intersection: the subtractive feature did not remove material"
                        )
                    if base_volume is not None and feature.operation == "draft" and abs(delta) <= tolerance:
                        raise CadBuildError("geometry.no_effect: the draft did not change the selected topology")
                    if base_volume is not None and feature.operation in {"fillet", "chamfer"} and abs(delta) <= tolerance:
                        raise CadBuildError(f"geometry.no_effect: the {feature.operation} did not change the selected edges")
                    if base_volume is not None and feature.operation in {"linear_pattern", "circular_pattern"} and int(p.get("count", 1)) > 1 and delta <= tolerance:
                        raise CadBuildError("pattern.no_effect: repeated instances did not add connected material")
                    feature_box = solids[0].BoundingBox()
                    feature_center = solids[0].Center()
                    feature_reports.append({
                        "feature_id": feature.id, "operation": feature.operation,
                        "result_kind": "solid", "body_count": 1,
                        "volume": round(volume, 9),
                        "bounds": [round(feature_box.xlen, 9), round(feature_box.ylen, 9), round(feature_box.zlen, 9)],
                        "center": [round(feature_center.x, 9), round(feature_center.y, 9), round(feature_center.z, 9)],
                        "input_volume": None if base_volume is None else round(base_volume, 9),
                        "volume_delta": None if delta is None else round(delta, 9),
                        "status": "valid",
                    })
                elif definition is not None:
                    feature_reports.append({
                        "feature_id": feature.id, "operation": feature.operation,
                        "result_kind": definition.result_kind, "status": "valid",
                    })
                objects[feature.id] = obj
            except Exception as exc:
                raise CadBuildError(f"Feature '{feature.id}' ({feature.operation}) failed: {exc}") from exc
        try:
            relationship_reports = verify_semantic_relationships(spec, objects)
        except RelationshipVerificationError as exc:
            raise CadBuildError(str(exc)) from exc
        result = objects[spec.result_feature]
        solids = result.solids().vals()
        if not solids or sum(item.Volume() for item in solids) <= 0:
            raise CadBuildError("The resulting solid is empty")
        invalid = [index for index, solid in enumerate(solids, start=1) if not solid.isValid()]
        if invalid:
            raise CadBuildError(f"The resulting B-rep contains invalid solid(s): {invalid}")
        try:
            engineering = evaluate_engineering_constraints(spec, feature_reports, result)
        except EngineeringConstraintError as exc:
            raise CadBuildError(str(exc)) from exc
        return result, {
            "reference_resolutions": reference_resolutions,
            "sketch_solve_reports": sketch_solve_reports,
            "feature_reports": feature_reports,
            "relationship_reports": relationship_reports,
            "interface_reports": engineering["interface_reports"],
            "manufacturing_profile_status": engineering["manufacturing_profile_status"],
            "manufacturing_reports": engineering["manufacturing_reports"],
            "engineering_warnings": engineering["warnings"],
        }

    def bind_references(self, spec: DesignSpec) -> tuple[DesignSpec, dict[str, Any]]:
        """Bind unmeasured typed references, then prove they replay exactly."""
        working = spec.model_copy(deep=True)
        first = self.diagnostics(working)
        reports = {item["reference_id"]: item for item in first["reference_resolutions"]}
        for feature in working.features:
            for field in ("face", "face_selector", "selector"):
                reference = getattr(feature, field, None)
                if isinstance(reference, str) or reference is None:
                    continue
                report = reports.get(reference.id)
                if report is None:
                    raise CadBuildError(f"Typed reference '{reference.id}' was not exercised by its feature")
                reference.expected_count = report["count"]
                reference.expected_signatures = list(report["signatures"])
        validate_spec(working)
        second = self.diagnostics(working)
        if second.get("requirement_coverage") is not None:
            working.requirement_graph = type(working.requirement_graph).model_validate(
                second["requirement_coverage"]
            ) if working.requirement_graph is not None else None
        return working, second

    def diagnostics(self, spec: DesignSpec) -> dict[str, Any]:
        result, build_report = self.build_with_report(spec)
        solid = result.val()
        box = solid.BoundingBox()
        solids = result.solids().vals()
        center = solid.Center()
        requirement_coverage = verify_requirement_graph(spec, build_report, len(solids), result)
        return {
            "valid": True,
            "body_count": len(solids),
            "bounds": [round(box.xlen, 6), round(box.ylen, 6), round(box.zlen, 6)],
            "volume": round(sum(item.Volume() for item in solids), 6),
            "surface_area": round(sum(item.Area() for item in solids), 6),
            "center_of_mass": [round(center.x, 6), round(center.y, 6), round(center.z, 6)],
            "reference_resolutions": build_report["reference_resolutions"],
            "sketch_solve_reports": build_report["sketch_solve_reports"],
            "feature_reports": build_report["feature_reports"],
            "relationship_reports": build_report["relationship_reports"],
            "interface_reports": build_report["interface_reports"],
            "manufacturing_profile_status": build_report["manufacturing_profile_status"],
            "manufacturing_reports": build_report["manufacturing_reports"],
            "engineering_warnings": build_report["engineering_warnings"],
            "requirement_coverage": requirement_coverage.model_dump(mode="json") if requirement_coverage else None,
            "face_count": len(result.faces().vals()),
            "edge_count": len(result.edges().vals()),
            "feature_count": len(spec.features),
        }

    def export(self, spec: DesignSpec, directory: Path) -> dict[str, str]:
        directory.mkdir(parents=True, exist_ok=True)
        result = self.build(spec)
        # Export the actual solid rather than the Workplane's wrapping Compound.
        # OpenCascade can serialize a compound containing a shelled solid as a
        # standalone Shell, which looks correct in a mesh preview but loses the
        # closed-solid topology when STEP is reopened.
        solid = result.solids().val()
        paths = {"step": directory / "model.step", "stl": directory / "model.stl"}
        self.cq.exporters.export(solid, str(paths["step"]))
        self.cq.exporters.export(solid, str(paths["stl"]), tolerance=0.1, angularTolerance=0.1)
        try:
            reopened = self.cq.importers.importStep(str(paths["step"]))
            if not reopened.solids().vals() or reopened.val().Volume() <= 0:
                raise CadBuildError("STEP reopen validation found no solid")
            original_volume = sum(item.Volume() for item in result.solids().vals())
            reopened_volume = sum(item.Volume() for item in reopened.solids().vals())
            if original_volume and abs(reopened_volume - original_volume) / original_volume > 0.001:
                raise CadBuildError("STEP reopen validation found a volume mismatch")
            import trimesh
            mesh = trimesh.load_mesh(str(paths["stl"]), process=True)
            if getattr(mesh, "is_empty", True) or len(getattr(mesh, "faces", [])) == 0:
                raise CadBuildError("STL reopen validation found no mesh faces")
            if not getattr(mesh, "is_watertight", False):
                raise CadBuildError("STL reopen validation found a non-watertight mesh")
        except CadBuildError:
            raise
        except Exception as exc:
            raise CadBuildError(f"Export reopen validation failed: {exc}") from exc
        return {key: str(path) for key, path in paths.items()}


engine = CadEngine()
