from .operations import REGISTRY, expression_parameter_refs
import math
import re

from .schemas import (
    ConstrainedSketchFeature, CylindricalFaceReference, DatumAxis, DatumAxisReference,
    DatumFrame, DatumPlane, DesignSpec, Feature, SketchFeature,
)
from .dimensional import (
    DimensionalValidationError, evaluate_expression_value, validate_datum_dimensions,
    validate_feature_dimensions,
)
from .sketch_solver import SketchSolveError, solve_constrained_sketch
from .relationships import RelationshipVerificationError, validate_relationship_contracts
from .requirement_graph import RequirementCoverageError, validate_requirement_graph
from .engineering_constraints import EngineeringConstraintError, validate_engineering_contracts


class SpecValidationError(ValueError):
    pass


def validate_spec(spec: DesignSpec) -> None:
    if not spec.features:
        raise SpecValidationError("The design has no geometry features")
    ids: set[str] = set()
    datum_ids: set[str] = set()
    for datum in spec.datums:
        if datum.id in datum_ids:
            raise SpecValidationError(f"Duplicate datum id: {datum.id}")
        datum_ids.add(datum.id)
        if spec.schema_version == "3.0":
            try:
                validate_datum_dimensions(datum, spec.parameters)
                vectors = []
                if isinstance(datum, DatumAxis): vectors = [("direction", datum.direction)]
                elif isinstance(datum, DatumPlane): vectors = [("normal", datum.normal), ("x_direction", datum.x_direction)]
                elif isinstance(datum, DatumFrame): vectors = [("x_direction", datum.x_direction), ("y_direction", datum.y_direction)]
                resolved_vectors = {}
                for label, vector in vectors:
                    resolved = tuple(evaluate_expression_value(item, spec.parameters) for item in vector)
                    if math.sqrt(sum(value * value for value in resolved)) <= 1e-12:
                        raise DimensionalValidationError(f"datum {datum.id}.{label} cannot be a zero vector")
                    resolved_vectors[label] = resolved
                if isinstance(datum, DatumPlane):
                    normal, x_direction = resolved_vectors["normal"], resolved_vectors["x_direction"]
                    cross = (
                        normal[1] * x_direction[2] - normal[2] * x_direction[1],
                        normal[2] * x_direction[0] - normal[0] * x_direction[2],
                        normal[0] * x_direction[1] - normal[1] * x_direction[0],
                    )
                    if math.sqrt(sum(value * value for value in cross)) <= 1e-12:
                        raise DimensionalValidationError(f"datum {datum.id} normal and x_direction cannot be parallel")
                if isinstance(datum, DatumFrame):
                    x_direction, y_direction = resolved_vectors["x_direction"], resolved_vectors["y_direction"]
                    cross = (
                        x_direction[1] * y_direction[2] - x_direction[2] * y_direction[1],
                        x_direction[2] * y_direction[0] - x_direction[0] * y_direction[2],
                        x_direction[0] * y_direction[1] - x_direction[1] * y_direction[0],
                    )
                    if math.sqrt(sum(value * value for value in cross)) <= 1e-12:
                        raise DimensionalValidationError(f"datum {datum.id} frame axes cannot be parallel")
            except DimensionalValidationError as exc:
                raise SpecValidationError(f"Dimensional error in datum {datum.id}: {exc}") from exc
    reference_ids: set[str] = set()
    dependencies: dict[str, list[str]] = {}
    result_kinds: dict[str, str] = {}
    for feature in spec.features:
        if feature.id in ids:
            raise SpecValidationError(f"Duplicate feature id: {feature.id}")
        for source in feature.inputs:
            if source not in ids:
                raise SpecValidationError(f"Feature {feature.id} references unavailable input {source}")
        ids.add(feature.id)
        dependencies[feature.id] = list(feature.inputs)
        if spec.schema_version in {"2.0", "3.0"}:
            if feature.operation not in REGISTRY:
                raise SpecValidationError(f"Feature {feature.id} uses unsupported operation {feature.operation}")
            definition = REGISTRY[feature.operation]
            count = len(feature.inputs)
            if count < definition.minimum_inputs or (
                definition.maximum_inputs is not None and count > definition.maximum_inputs
            ):
                maximum = "unbounded" if definition.maximum_inputs is None else str(definition.maximum_inputs)
                raise SpecValidationError(
                    f"Feature {feature.id} ({feature.operation}) requires {definition.minimum_inputs}..{maximum} input(s); got {count}"
                )
            for index, source in enumerate(feature.inputs):
                actual_kind = result_kinds[source]
                if definition.variadic_input_kind is not None:
                    accepted = (definition.variadic_input_kind,)
                elif index < len(definition.accepted_input_kinds):
                    accepted = definition.accepted_input_kinds[index]
                else:
                    accepted = ()
                if actual_kind not in accepted:
                    raise SpecValidationError(
                        f"Feature {feature.id} ({feature.operation}) input {index + 1} expects "
                        f"{', '.join(accepted) or 'no input'}, but {source} produces {actual_kind}"
                    )
            result_kinds[feature.id] = definition.result_kind
            unknown = expression_parameter_refs(feature) - set(spec.parameters)
            if unknown:
                raise SpecValidationError(f"Feature {feature.id} references unknown parameters: {', '.join(sorted(unknown))}")
            if isinstance(feature, SketchFeature):
                lines = [item for item in feature.elements if item.kind in {"line", "arc"}]
                if lines and not any(item.kind in {"rectangle", "circle", "polygon", "slot"} for item in feature.elements):
                    # Free line/arc paths must end where they started. Their implicit
                    # start is the sketch origin (0, 0).
                    end = lines[-1].to
                    if any(abs(float(value)) > 1e-9 for value in end if isinstance(value, (int, float))):
                        raise SpecValidationError(f"Sketch {feature.id} has an open line/arc profile")
            if isinstance(feature, ConstrainedSketchFeature):
                try:
                    solve_constrained_sketch(feature, spec.parameters)
                except SketchSolveError as exc:
                    raise SpecValidationError(f"{exc.code}: {exc}") from exc
            positive_fields = {
                "box": ("width", "depth", "height"), "cylinder": ("radius", "height"),
                "cone": ("radius1", "radius2", "height"), "wedge": ("width", "depth", "height"),
                "sphere": ("radius",), "extrude": ("distance",), "pad": ("distance",),
                "shell": ("thickness",),
                "counterbore_hole": ("hole_diameter", "counterbore_diameter", "counterbore_depth"),
                "spotface": ("diameter", "depth"), "rib": ("thickness", "height"),
                "hole": ("diameter",), "slot": ("length", "width"),
                "linear_pattern": ("spacing",), "fillet": ("radius",), "chamfer": ("length",),
            }.get(feature.operation, ())
            for field in positive_fields:
                value = getattr(feature, field)
                if isinstance(value, (int, float)) and (not math.isfinite(value) or value <= 0):
                    raise SpecValidationError(f"Feature {feature.id} requires positive {field}")

            def scalar(field: str) -> float | None:
                value = getattr(feature, field, None)
                return None if value is None else evaluate_expression_value(value, spec.parameters)

            if feature.operation in {"face_workplane", "counterbore_hole", "spotface", "rib"}:
                if isinstance(getattr(feature, "face", None), CylindricalFaceReference):
                    raise SpecValidationError(
                        f"Feature {feature.id} ({feature.operation}) requires a planar face reference"
                    )
            if feature.operation in {"pad", "pocket", "rib"}:
                angle = scalar("draft_angle") or 0.0
                if not math.isfinite(angle) or abs(angle) >= 89:
                    raise SpecValidationError(f"Feature {feature.id} draft_angle must be between -89 and 89 degrees")
            if feature.operation == "wedge":
                top_height, height = scalar("top_height"), scalar("height")
                if top_height is None or height is None or not 0 <= top_height <= height:
                    raise SpecValidationError(
                        f"Feature {feature.id} top_height must be between zero and height"
                    )
            if feature.operation == "pocket" and feature.termination == "blind":
                depth = scalar("depth")
                if depth is None or not math.isfinite(depth) or depth <= 0:
                    raise SpecValidationError(f"Feature {feature.id} requires a positive blind depth")
            if feature.operation in {"revolve", "revolve_add", "revolve_cut"}:
                angle = scalar("angle")
                if angle is None or not 0 < angle <= 360:
                    raise SpecValidationError(f"Feature {feature.id} revolve angle must be in (0, 360]")
                start = tuple(evaluate_expression_value(value, spec.parameters) for value in feature.axis_start)
                end = tuple(evaluate_expression_value(value, spec.parameters) for value in feature.axis_end)
                if math.dist(start, end) <= 1e-12:
                    raise SpecValidationError(f"Feature {feature.id} revolve axis cannot have zero length")
            if feature.operation == "counterbore_hole":
                hole, bore = scalar("hole_diameter"), scalar("counterbore_diameter")
                if hole is None or bore is None or bore <= hole:
                    raise SpecValidationError(
                        f"Feature {feature.id} counterbore_diameter must exceed hole_diameter"
                    )
            if feature.operation == "spotface":
                pilot, diameter = scalar("pilot_diameter"), scalar("diameter")
                if pilot is not None and (pilot <= 0 or diameter is None or diameter <= pilot):
                    raise SpecValidationError(
                        f"Feature {feature.id} spotface diameter must exceed its positive pilot_diameter"
                    )
            if feature.operation == "rib":
                start = tuple(evaluate_expression_value(value, spec.parameters) for value in feature.start)
                end = tuple(evaluate_expression_value(value, spec.parameters) for value in feature.end)
                if math.dist(start, end) <= 1e-12:
                    raise SpecValidationError(f"Feature {feature.id} rib path cannot have zero length")
            if feature.operation in {"draft", "split"}:
                vector_fields = ["plane_normal"] if feature.operation == "split" else ["pull_direction", "neutral_plane_normal"]
                for field in vector_fields:
                    vector = tuple(evaluate_expression_value(value, spec.parameters) for value in getattr(feature, field))
                    if math.sqrt(sum(value * value for value in vector)) <= 1e-12:
                        raise SpecValidationError(f"Feature {feature.id} {field} cannot be a zero vector")
            if feature.operation == "draft":
                angle = scalar("angle")
                if angle is None or not math.isfinite(angle) or abs(angle) <= 1e-9 or abs(angle) >= 89:
                    raise SpecValidationError(f"Feature {feature.id} draft angle must be nonzero and between -89 and 89 degrees")
            for selector_field in ("face", "face_selector", "selector"):
                selector = getattr(feature, selector_field, None)
                if isinstance(selector, str):
                    if spec.schema_version == "3.0":
                        raise SpecValidationError(
                            f"Feature {feature.id} must use a typed {selector_field} reference in DesignSpec 3.0"
                        )
                    if not re.fullmatch(r"[A-Za-z0-9_<>|#+%.,()\[\]\-\s]+", selector):
                        raise SpecValidationError(f"Feature {feature.id} has an unsafe {selector_field}")
                elif selector is not None:
                    if selector.id in reference_ids:
                        raise SpecValidationError(f"Duplicate topology reference id: {selector.id}")
                    reference_ids.add(selector.id)
                    axis = getattr(selector, "axis", None)
                    if isinstance(axis, DatumAxisReference):
                        datum = next((item for item in spec.datums if item.id == axis.datum_id), None)
                        if datum is None:
                            raise SpecValidationError(
                                f"Reference {selector.id} uses unknown datum axis {axis.datum_id}"
                            )
                        if not isinstance(datum, DatumAxis):
                            raise SpecValidationError(
                                f"Reference {selector.id} requires datum {axis.datum_id} to be an axis"
                            )
                    if selector.expected_count is not None and selector.expected_signatures:
                        if len(selector.expected_signatures) != selector.expected_count:
                            raise SpecValidationError(
                                f"Reference {selector.id} signature count does not match expected_count"
                            )
            if feature.operation == "linear_pattern":
                direction = getattr(feature, "direction", ())
                if all(isinstance(value, (int, float)) for value in direction) and not any(abs(value) > 1e-12 for value in direction):
                    raise SpecValidationError(f"Feature {feature.id} has a zero pattern direction")
            if spec.schema_version == "3.0":
                try:
                    validate_feature_dimensions(feature, spec.parameters)
                except DimensionalValidationError as exc:
                    raise SpecValidationError(f"Dimensional error in feature {feature.id}: {exc}") from exc
    try:
        validate_relationship_contracts(spec, result_kinds)
    except (RelationshipVerificationError, DimensionalValidationError) as exc:
        raise SpecValidationError(f"Semantic relationship error: {exc}") from exc
    try:
        validate_engineering_contracts(spec)
    except EngineeringConstraintError as exc:
        raise SpecValidationError(f"Engineering constraint error: {exc}") from exc
    if spec.result_feature not in ids:
        raise SpecValidationError("result_feature must name an existing feature")
    used: set[str] = set()
    pending = [spec.result_feature]
    while pending:
        current = pending.pop()
        if current in used:
            continue
        used.add(current)
        pending.extend(dependencies.get(current, []))
    unused = ids - used
    if unused:
        raise SpecValidationError(
            "The final result does not use feature(s): " + ", ".join(sorted(unused))
        )
    for key, parameter in spec.parameters.items():
        if parameter.unit != "deg" and parameter.value <= 0:
            raise SpecValidationError(f"Parameter {key} must be positive")
        if spec.schema_version in {"2.0", "3.0"} and parameter.id and parameter.id != key:
            raise SpecValidationError(f"Parameter dictionary key {key} does not match id {parameter.id}")
        if spec.schema_version == "3.0":
            if parameter.quantity_type is None:
                raise SpecValidationError(f"Parameter {key} must declare a quantity type")
            if parameter.provenance == "user_confirmed" and not parameter.locked:
                raise SpecValidationError(f"User-confirmed parameter {key} must be locked in DesignSpec 3.0")
    try:
        validate_requirement_graph(spec)
    except RequirementCoverageError as exc:
        raise SpecValidationError(f"Requirement coverage error: {exc}") from exc
