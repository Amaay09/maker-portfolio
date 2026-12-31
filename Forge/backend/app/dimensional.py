from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .schemas import (
    BinaryExpr, CircularEdgeReference, CylindricalFaceReference, DatumAxis,
    DatumFrame, DatumPlane, DatumPoint, LiteralExpr, Parameter, ParameterExpr,
    ConstrainedSketchFeature, PlanarFaceReference, SketchFeature,
)


class DimensionalValidationError(ValueError):
    pass


@dataclass(frozen=True)
class Dimension:
    length: int = 0
    angle: int = 0
    count: int = 0

    def __mul__(self, other: "Dimension") -> "Dimension":
        return Dimension(self.length + other.length, self.angle + other.angle, self.count + other.count)

    def __truediv__(self, other: "Dimension") -> "Dimension":
        return Dimension(self.length - other.length, self.angle - other.angle, self.count - other.count)

    @property
    def label(self) -> str:
        known = {
            Dimension(): "ratio",
            Dimension(length=1): "length",
            Dimension(length=2): "area",
            Dimension(length=3): "volume",
            Dimension(angle=1): "angle",
            Dimension(count=1): "count",
        }
        if self in known:
            return known[self]
        terms = []
        for name, power in (("length", self.length), ("angle", self.angle), ("count", self.count)):
            if power:
                terms.append(f"{name}^{power}")
        return " * ".join(terms) or "ratio"


DIMENSIONS = {
    "ratio": Dimension(), "length": Dimension(length=1),
    "area": Dimension(length=2), "volume": Dimension(length=3),
    "angle": Dimension(angle=1), "count": Dimension(count=1),
}

UNIT_DIMENSIONS = {
    "ratio": DIMENSIONS["ratio"], "mm": DIMENSIONS["length"],
    "mm2": DIMENSIONS["area"], "mm3": DIMENSIONS["volume"],
    "deg": DIMENSIONS["angle"], "count": DIMENSIONS["count"],
}


def evaluate_expression_value(value: Any, parameters: dict[str, Parameter]) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, LiteralExpr):
        return float(value.value)
    if isinstance(value, ParameterExpr):
        if value.parameter not in parameters:
            raise DimensionalValidationError(f"Unknown parameter {value.parameter}")
        return float(parameters[value.parameter].value)
    if isinstance(value, BinaryExpr):
        left = evaluate_expression_value(value.left, parameters)
        right = evaluate_expression_value(value.right, parameters)
        if value.kind == "add": return left + right
        if value.kind == "subtract": return left - right
        if value.kind == "multiply": return left * right
        if value.kind == "divide":
            if abs(right) <= 1e-15:
                raise DimensionalValidationError("Division by zero in dimensional expression")
            return left / right
        if value.kind == "minimum": return min(left, right)
        if value.kind == "maximum": return max(left, right)
    raise DimensionalValidationError(f"Cannot evaluate {type(value).__name__} as a scalar")


# Fields not listed here are categorical, identifiers, booleans, or counts.
OPERATION_DIMENSION_CONTRACTS: dict[str, dict[str, str]] = {
    "box": {"width": "length", "depth": "length", "height": "length"},
    "cylinder": {"radius": "length", "height": "length"},
    "cone": {"radius1": "length", "radius2": "length", "height": "length"},
    "wedge": {"width": "length", "depth": "length", "height": "length", "top_height": "length"},
    "sphere": {"radius": "length"},
    "sketch": {"origin": "length", "elements": "typed_sketch_geometry"},
    "constrained_sketch": {
        "origin": "length", "points": "typed_constraint_geometry",
        "curves": "typed_constraint_geometry", "constraints": "typed_constraint_geometry",
    },
    "face_workplane": {"offset": "length", "rotation": "angle"},
    "extrude": {"distance": "length"},
    "revolve": {"angle": "angle", "axis_start": "length", "axis_end": "length"},
    "pad": {"distance": "length", "draft_angle": "angle"},
    "pocket": {"depth": "length", "draft_angle": "angle"},
    "revolve_add": {"angle": "angle", "axis_start": "length", "axis_end": "length"},
    "revolve_cut": {"angle": "angle", "axis_start": "length", "axis_end": "length"},
    "sweep": {"path": "length"},
    "loft": {},
    "shell": {"thickness": "length"},
    "union": {}, "subtract": {}, "intersect": {},
    "translate": {"vector": "length"},
    "rotate": {"axis_start": "length", "axis_end": "length", "angle": "angle"},
    "mirror": {}, "align": {},
    "hole": {
        "diameter": "length", "positions": "length", "depth": "length",
        "countersink_diameter": "length", "countersink_angle": "angle",
    },
    "counterbore_hole": {
        "hole_diameter": "length", "counterbore_diameter": "length",
        "counterbore_depth": "length", "positions": "length", "hole_depth": "length",
    },
    "spotface": {
        "diameter": "length", "depth": "length", "positions": "length",
        "pilot_diameter": "length", "pilot_depth": "length",
    },
    "rib": {
        "start": "length", "end": "length", "thickness": "length",
        "height": "length", "draft_angle": "angle",
    },
    "draft": {
        "pull_direction": "ratio", "angle": "angle",
        "neutral_plane_origin": "length", "neutral_plane_normal": "ratio",
    },
    "split": {"plane_origin": "length", "plane_normal": "ratio"},
    "slot": {"length": "length", "width": "length", "angle": "angle", "depth": "length"},
    "linear_pattern": {"direction": "ratio", "spacing": "length"},
    "circular_pattern": {"axis_start": "length", "axis_end": "length", "angle": "angle"},
    "fillet": {"radius": "length"}, "chamfer": {"length": "length"},
}


SKETCH_ELEMENT_CONTRACTS: dict[str, dict[str, str]] = {
    "line": {"to": "length"},
    "arc": {"through": "length", "to": "length"},
    "circle": {"center": "length", "radius": "length"},
    "rectangle": {"width": "length", "height": "length", "center": "length"},
    "polygon": {"points": "length"},
    "slot": {"length": "length", "width": "length", "angle": "angle"},
}


def _parameter_dimension(parameter: Parameter) -> Dimension:
    quantity = parameter.quantity_type
    if quantity is None:
        raise DimensionalValidationError(f"Parameter {parameter.id or parameter.label} has no quantity type")
    return DIMENSIONS[quantity]


def _infer(value: Any, parameters: dict[str, Parameter], expected: Dimension | None,
           *, top_level: bool) -> tuple[Dimension, bool]:
    """Return (dimension, contextual_literal).

    Unannotated numbers are dimensionless inside math (`diameter / 2`) but
    inherit a typed operation field at the outermost level (`radius = 5`).
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (expected if top_level and expected is not None else DIMENSIONS["ratio"], True)
    if isinstance(value, LiteralExpr):
        if value.unit is not None:
            return UNIT_DIMENSIONS[value.unit], False
        return (expected if top_level and expected is not None else DIMENSIONS["ratio"], True)
    if isinstance(value, ParameterExpr):
        if value.parameter not in parameters:
            raise DimensionalValidationError(f"Unknown parameter {value.parameter}")
        return _parameter_dimension(parameters[value.parameter]), False
    if isinstance(value, BinaryExpr):
        left, left_contextual = _infer(value.left, parameters, None, top_level=False)
        right, right_contextual = _infer(value.right, parameters, None, top_level=False)
        if value.kind in {"add", "subtract", "minimum", "maximum"}:
            # A bare constant in additive math inherits the other operand. This
            # permits a bounded offset such as length + 1 while the operation
            # field still supplies the outer unit contract.
            if left_contextual and left == DIMENSIONS["ratio"] and not right_contextual:
                left = right
            if right_contextual and right == DIMENSIONS["ratio"] and not left_contextual:
                right = left
            if left != right:
                raise DimensionalValidationError(
                    f"{value.kind} requires matching dimensions, got {left.label} and {right.label}"
                )
            result = left
        elif value.kind == "multiply":
            result = left * right
        elif value.kind == "divide":
            result = left / right
        else:
            raise DimensionalValidationError(f"Unsupported dimensional expression {value.kind}")
        return result, left_contextual and right_contextual
    raise DimensionalValidationError(f"Expected a scalar expression, got {type(value).__name__}")


def infer_expression_dimension(value: Any, parameters: dict[str, Parameter],
                               expected: str | None = None) -> Dimension:
    expected_dimension = DIMENSIONS[expected] if expected else None
    actual, contextual = _infer(value, parameters, expected_dimension, top_level=True)
    if contextual and expected_dimension is not None and actual == DIMENSIONS["ratio"]:
        actual = expected_dimension
    if expected_dimension is not None and actual != expected_dimension:
        raise DimensionalValidationError(
            f"expected {expected_dimension.label}, got {actual.label}"
        )
    return actual


def _validate_nested(value: Any, expected: str, parameters: dict[str, Parameter], path: str) -> None:
    if value is None:
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_nested(item, expected, parameters, f"{path}[{index}]")
        return
    try:
        infer_expression_dimension(value, parameters, expected)
    except DimensionalValidationError as exc:
        raise DimensionalValidationError(f"{path}: {exc}") from exc


def validate_feature_dimensions(feature: Any, parameters: dict[str, Parameter]) -> None:
    contract = OPERATION_DIMENSION_CONTRACTS.get(feature.operation)
    if contract is None:
        raise DimensionalValidationError(f"No dimensional contract exists for operation {feature.operation}")
    for field, expected in contract.items():
        value = getattr(feature, field, None)
        if expected == "typed_sketch_geometry":
            if not isinstance(feature, SketchFeature):
                raise DimensionalValidationError(f"Feature {feature.id} is not a typed sketch")
            for index, element in enumerate(feature.elements):
                element_contract = SKETCH_ELEMENT_CONTRACTS[element.kind]
                for element_field, element_expected in element_contract.items():
                    _validate_nested(
                        getattr(element, element_field), element_expected, parameters,
                        f"feature {feature.id}.elements[{index}].{element_field}",
                    )
            continue
        if expected == "typed_constraint_geometry":
            if not isinstance(feature, ConstrainedSketchFeature):
                raise DimensionalValidationError(f"Feature {feature.id} is not a constrained sketch")
            if field == "points":
                for point in feature.points:
                    _validate_nested(point.position, "length", parameters, f"feature {feature.id}.points.{point.id}.position")
            elif field == "curves":
                for curve in feature.curves:
                    if curve.kind == "circle":
                        _validate_nested(curve.radius, "length", parameters, f"feature {feature.id}.curves.{curve.id}.radius")
            elif field == "constraints":
                for constraint in feature.constraints:
                    if constraint.kind == "fix_point" and constraint.position is not None:
                        _validate_nested(constraint.position, "length", parameters, f"feature {feature.id}.constraints.{constraint.id}.position")
                    elif constraint.kind in {"length", "distance", "radius"}:
                        _validate_nested(constraint.value, "length", parameters, f"feature {feature.id}.constraints.{constraint.id}.value")
                    elif constraint.kind == "angle":
                        _validate_nested(constraint.value, "angle", parameters, f"feature {feature.id}.constraints.{constraint.id}.value")
            continue
        _validate_nested(value, expected, parameters, f"feature {feature.id}.{field}")
    for selector_field in ("face", "face_selector", "selector"):
        reference = getattr(feature, selector_field, None)
        if isinstance(reference, PlanarFaceReference):
            _validate_nested(reference.normal, "ratio", parameters, f"reference {reference.id}.normal")
        if isinstance(reference, (CylindricalFaceReference, CircularEdgeReference)) and reference.radius is not None:
            _validate_nested(reference.radius, "length", parameters, f"reference {reference.id}.radius")


def validate_datum_dimensions(datum: Any, parameters: dict[str, Parameter]) -> None:
    if isinstance(datum, DatumPoint):
        _validate_nested(datum.coordinates, "length", parameters, f"datum {datum.id}.coordinates")
    elif isinstance(datum, DatumAxis):
        _validate_nested(datum.origin, "length", parameters, f"datum {datum.id}.origin")
        _validate_nested(datum.direction, "ratio", parameters, f"datum {datum.id}.direction")
    elif isinstance(datum, DatumPlane):
        _validate_nested(datum.origin, "length", parameters, f"datum {datum.id}.origin")
        _validate_nested(datum.normal, "ratio", parameters, f"datum {datum.id}.normal")
        _validate_nested(datum.x_direction, "ratio", parameters, f"datum {datum.id}.x_direction")
    elif isinstance(datum, DatumFrame):
        _validate_nested(datum.origin, "length", parameters, f"datum {datum.id}.origin")
        _validate_nested(datum.x_direction, "ratio", parameters, f"datum {datum.id}.x_direction")
        _validate_nested(datum.y_direction, "ratio", parameters, f"datum {datum.id}.y_direction")
    else:
        raise DimensionalValidationError(f"Unsupported datum type {type(datum).__name__}")


def serialized_dimension_contract(operation: str) -> dict[str, Any]:
    contract = dict(OPERATION_DIMENSION_CONTRACTS[operation])
    if operation == "sketch":
        return {**contract, "sketch_elements": SKETCH_ELEMENT_CONTRACTS}
    if operation == "constrained_sketch":
        return {
            **contract,
            "constraint_values": {"length": "length", "distance": "length", "radius": "length", "angle": "angle"},
        }
    return contract
