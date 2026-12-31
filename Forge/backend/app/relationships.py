from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any

from .dimensional import (
    DimensionalValidationError, evaluate_expression_value, infer_expression_dimension,
)
from .schemas import (
    AlignFeature, AlignedRelationship, BinaryExpr, CoaxialRelationship,
    ConcentricRelationship, ConnectedRelationship, DesignSpec, FlushRelationship,
    IntentRelationship, LiteralExpr, NestedRelationship, OffsetRelationship,
    Parameter, ParameterExpr, PartIntent, RelationshipEntityReference,
    SemanticRelationship, SymmetricRelationship, TranslateFeature,
)


RELATIONSHIP_LANGUAGE_VERSION = "1.0"


class RelationshipCapabilityError(ValueError):
    """Precise, structured boundary between semantic intent and CAD support."""

    def __init__(self, code: str, relationship_id: str, message: str, suggested_action: str):
        super().__init__(f"{code}: relationship '{relationship_id}' cannot be compiled: {message} {suggested_action}")
        self.code = code
        self.relationship_id = relationship_id
        self.message = message
        self.suggested_action = suggested_action

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "relationship_id": self.relationship_id,
            "message": self.message,
            "suggested_action": self.suggested_action,
        }


class RelationshipVerificationError(ValueError):
    pass


@dataclass
class RelationshipCompilation:
    features: list[Any]
    body_results: dict[str, str]
    relationships: list[SemanticRelationship]
    diagnostics: list[dict[str, Any]]


_RELATIONSHIP_CAPABILITIES: dict[str, dict[str, Any]] = {
    "aligned": {
        "status": "exact", "compiler": "bounding-anchor alignment",
        "requirements": ["principal axis", "subject and target anchors"],
    },
    "flush": {
        "status": "exact", "compiler": "bounding-face alignment",
        "requirements": ["principal axis", "min/max face anchors"],
    },
    "offset": {
        "status": "exact", "compiler": "anchor alignment plus typed offset",
        "requirements": ["principal axis", "anchors", "length expression"],
    },
    "coaxial": {
        "status": "exact", "compiler": "two perpendicular center alignments",
        "requirements": ["shared principal axis", "axial geometry"],
        "limitations": ["Does not rotate a non-parallel source axis"],
    },
    "concentric": {
        "status": "exact", "compiler": "three-axis center alignment",
        "requirements": ["finite solid bounds"],
    },
    "symmetric": {
        "status": "exact", "compiler": "center alignment on declared axes",
        "requirements": ["one or more principal axes"],
    },
    "nested": {
        "status": "validated", "compiler": "axis-aligned envelope containment proof",
        "requirements": ["subject and container solids", "non-negative clearance"],
        "limitations": ["Envelope containment does not prove containment inside a curved cavity"],
    },
    "connected": {
        "status": "validated", "compiler": "OpenCascade minimum-distance proof",
        "requirements": ["two solid results", "distance tolerance"],
    },
    "parallel": {
        "status": "unsupported", "reason": "arbitrary topology directions are not yet represented as relationship entities",
        "suggested_action": "Provide principal-axis alignment, or wait for topology-direction relationships.",
    },
    "perpendicular": {
        "status": "unsupported", "reason": "arbitrary topology directions are not yet represented as relationship entities",
        "suggested_action": "Provide an explicit principal-axis rotation, or wait for topology-direction relationships.",
    },
    "tangent": {
        "status": "unsupported", "reason": "stable tangent contact requires typed surface references and a contact solver",
        "suggested_action": "Provide an explicit center/offset construction, or wait for surface-contact relationships.",
    },
    "patterned": {
        "status": "unsupported", "reason": "pattern intent must currently be expressed by a typed linear_pattern or circular_pattern feature",
        "suggested_action": "Specify the pattern axis/direction, count, and spacing/angle as a feature.",
    },
    "custom": {
        "status": "unsupported", "reason": "the relationship could not be mapped to a promoted deterministic contract",
        "suggested_action": "Describe it using alignment, flush, offset, coaxial, concentric, symmetric, nested, or connected terms.",
    },
}


def relationship_catalog() -> dict[str, Any]:
    return {
        "version": RELATIONSHIP_LANGUAGE_VERSION,
        "relationships": [
            {"kind": kind, **contract} for kind, contract in _RELATIONSHIP_CAPABILITIES.items()
        ],
        "policy": (
            "Only exact or independently validated relationships enter DesignSpec. "
            "Unsupported relationships stop before kernel construction with a named capability error."
        ),
    }


def _safe_id(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"r_{cleaned}" if cleaned else fallback
    return cleaned


def _body_mentions(text: str, body_ids: list[str]) -> list[str]:
    lowered = text.lower()
    found = []
    for body_id in body_ids:
        aliases = {body_id.lower(), body_id.lower().replace("_", " ")}
        position = min((lowered.find(alias) for alias in aliases if alias in lowered), default=-1)
        if position >= 0:
            found.append((position, body_id))
    return [body_id for _, body_id in sorted(found)]


def _legacy_relationships(text: str, body_ids: list[str], index: int) -> list[IntentRelationship]:
    lowered = text.lower()
    mentions = _body_mentions(text, body_ids)
    base_id = f"legacy_relation_{index + 1}"
    top = re.search(
        r"bottom\s+face\s+of\s+([a-z][a-z0-9_-]*)\s+is\s+(?:on|flush\s+with)\s+"
        r"(?:the\s+)?top\s+face\s+of\s+([a-z][a-z0-9_-]*)",
        lowered,
    )
    if top:
        subject, target = top.groups()
        result = [IntentRelationship(
            id=f"{base_id}_flush", kind="flush", subject=subject, target=target,
            axis="z", subject_anchor="min", target_anchor="max", description=text,
        )]
        if "center" in lowered:
            for axis in ("x", "y"):
                result.append(IntentRelationship(
                    id=f"{base_id}_center_{axis}", kind="aligned", subject=subject,
                    target=target, axis=axis, subject_anchor="center", target_anchor="center",
                    description=f"Centered relationship derived from: {text}",
                ))
        return result
    if len(mentions) >= 2:
        subject, target = mentions[:2]
        if "coaxial" in lowered or "same axis" in lowered:
            return [IntentRelationship(id=base_id, kind="coaxial", subject=subject, target=target,
                                       axis="z", description=text)]
        if "concentric" in lowered or "same center" in lowered:
            return [IntentRelationship(id=base_id, kind="concentric", subject=subject, target=target,
                                       description=text)]
        if any(term in lowered for term in ("connected", "attached", "touching", "fused")):
            return [IntentRelationship(id=base_id, kind="connected", subject=subject, target=target,
                                       description=text)]
    return [IntentRelationship(
        id=base_id, kind="custom", subject=mentions[0] if mentions else "unknown_subject",
        target=mentions[1] if len(mentions) > 1 else "unknown_target", description=text,
    )]


def normalize_intent_relationships(intent: PartIntent) -> PartIntent:
    """Upgrade old prose relationships into structured drafts when unambiguous."""
    result = intent.model_copy(deep=True)
    body_ids = [body.id for body in result.bodies]
    normalized: list[IntentRelationship] = []
    for index, relationship in enumerate(result.relationships):
        if isinstance(relationship, IntentRelationship):
            item = relationship.model_copy(deep=True)
            item.id = _safe_id(item.id, f"relationship_{index + 1}")
            normalized.append(item)
        else:
            normalized.extend(_legacy_relationships(relationship, body_ids, index))
    seen: set[str] = set()
    for index, item in enumerate(normalized):
        original = item.id
        suffix = 2
        while item.id in seen:
            item.id = f"{original}_{suffix}"
            suffix += 1
        seen.add(item.id)
    result.relationships = normalized
    return result


def _expression(value: float | str) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = value.strip()
    if not text.startswith("rpn:"):
        try:
            return float(text)
        except ValueError:
            return ParameterExpr(parameter=text)
    tokens = text[4:].strip().split()
    if not 1 <= len(tokens) <= 20:
        raise DimensionalValidationError("Relationship expression must contain 1..20 RPN tokens")
    stack: list[Any] = []
    operators = {"add", "subtract", "multiply", "divide", "minimum", "maximum"}
    for token in tokens:
        if token in operators:
            if len(stack) < 2:
                raise DimensionalValidationError(f"Invalid relationship RPN expression: {value}")
            right, left = stack.pop(), stack.pop()
            stack.append(BinaryExpr(kind=token, left=left, right=right))
        else:
            try:
                stack.append(LiteralExpr(value=float(token)))
            except ValueError:
                stack.append(ParameterExpr(parameter=token))
    if len(stack) != 1:
        raise DimensionalValidationError(f"Invalid relationship RPN expression: {value}")
    return stack[0]


def parse_semantic_scalar(value: float | str) -> Any:
    """Compile a provider-facing numeric/RPN draft into Forge's safe expression tree."""
    return _expression(value)


def _relationship_error(item: IntentRelationship, code: str, message: str, action: str) -> RelationshipCapabilityError:
    return RelationshipCapabilityError(code, item.id, message, action)


def _axis(item: IntentRelationship, bodies: dict[str, Any]) -> str:
    if item.axis != "auto":
        return item.axis
    if item.kind == "coaxial":
        axial = {"cylinder", "cone", "revolve"}
        subject = bodies[item.subject]
        target = bodies[item.target]
        if axial.intersection(subject.primitive_hints) and axial.intersection(target.primitive_hints):
            return "z"
    raise _relationship_error(
        item, "relationship.axis_required",
        f"'{item.kind}' needs a principal X, Y, or Z axis that was not stated or safely inferable.",
        "Specify the intended principal axis.",
    )


def _unique_feature_id(features: list[Any], base: str) -> str:
    used = {feature.id for feature in features}
    candidate = _safe_id(base, "relationship_transform")
    suffix = 2
    while candidate in used:
        candidate = f"{_safe_id(base, 'relationship_transform')}_{suffix}"
        suffix += 1
    return candidate


def compile_intent_relationships(
    intent: PartIntent, features: list[Any], body_results: dict[str, str],
    parameters: dict[str, Parameter],
) -> RelationshipCompilation:
    """Compile semantic body relations without giving the model transform authority."""
    normalized = normalize_intent_relationships(intent)
    compiled_features = [feature.model_copy(deep=True) for feature in features]
    results = dict(body_results)
    bodies = {body.id: body for body in normalized.bodies}
    compiled: list[SemanticRelationship] = []
    diagnostics: list[dict[str, Any]] = []

    def ref(feature_id: str, role: str) -> RelationshipEntityReference:
        return RelationshipEntityReference(id=feature_id, semantic_role=role)

    def align(item: IntentRelationship, axis: str, subject_anchor: str, target_anchor: str,
              offset: Any = 0.0) -> tuple[str, list[str]]:
        align_id = _unique_feature_id(compiled_features, f"rel_{item.id}_align_{axis}")
        compiled_features.append(AlignFeature(
            id=align_id, operation="align", inputs=[results[item.subject], results[item.target]],
            axis=axis, source_anchor=subject_anchor, target_anchor=target_anchor,
        ))
        implementation = [align_id]
        results[item.subject] = align_id
        if abs(evaluate_expression_value(offset, parameters)) > 1e-12:
            move_id = _unique_feature_id(compiled_features, f"rel_{item.id}_offset_{axis}")
            vector = [0.0, 0.0, 0.0]
            vector[{"x": 0, "y": 1, "z": 2}[axis]] = offset
            compiled_features.append(TranslateFeature(
                id=move_id, operation="translate", inputs=[results[item.subject]], vector=tuple(vector),
            ))
            results[item.subject] = move_id
            implementation.append(move_id)
        return results[item.subject], implementation

    for item in normalized.relationships:
        if item.subject not in bodies or item.target not in bodies:
            missing = item.subject if item.subject not in bodies else item.target
            raise _relationship_error(
                item, "relationship.unknown_body", f"body '{missing}' does not exist in the semantic decomposition.",
                "Revise the relationship to reference one of: " + ", ".join(sorted(bodies)),
            )
        if item.subject == item.target:
            raise _relationship_error(
                item, "relationship.self_reference", "subject and target are the same body.",
                "Choose two different semantic bodies.",
            )
        contract = _RELATIONSHIP_CAPABILITIES[item.kind]
        if contract["status"] == "unsupported":
            raise _relationship_error(
                item, f"relationship.unsupported.{item.kind}", contract["reason"], contract["suggested_action"],
            )
        if item.subject not in results or item.target not in results:
            raise _relationship_error(
                item, "relationship.missing_geometry", "one semantic body has no compiled geometry result.",
                "Repair the named body feature batch before compiling relationships.",
            )

        severity = "required" if item.required else "desired"
        provenance = item.provenance
        description = item.description or f"{item.subject} {item.kind} {item.target}"
        tolerance = LiteralExpr(value=0.001, unit="mm")
        subject_feature = results[item.subject]
        target_feature = results[item.target]
        implementation: list[str] = []

        if item.kind in {"aligned", "flush", "offset"}:
            axis = _axis(item, bodies)
            offset = _expression(item.offset)
            infer_expression_dimension(offset, parameters, "length")
            if item.kind == "flush":
                subject_anchor = "min" if item.subject_anchor == "auto" else item.subject_anchor
                target_anchor = "max" if item.target_anchor == "auto" else item.target_anchor
                if subject_anchor == "center" or target_anchor == "center":
                    raise _relationship_error(
                        item, "relationship.flush_requires_faces", "flush alignment requires min/max face anchors.",
                        "Use aligned for center anchors, or choose min/max faces.",
                    )
            else:
                subject_anchor = "center" if item.subject_anchor == "auto" else item.subject_anchor
                target_anchor = "center" if item.target_anchor == "auto" else item.target_anchor
            subject_feature, implementation = align(
                item, axis, subject_anchor, target_anchor, offset,
            )
            common = dict(
                id=item.id, subject=ref(subject_feature, item.subject),
                target=ref(target_feature, item.target), severity=severity,
                provenance=provenance, description=description,
                implementation_features=implementation, tolerance=tolerance,
                axis=axis, subject_anchor=subject_anchor, target_anchor=target_anchor, offset=offset,
            )
            if item.kind == "aligned":
                compiled.append(AlignedRelationship(**common))
            elif item.kind == "flush":
                compiled.append(FlushRelationship(**common))
            else:
                compiled.append(OffsetRelationship(**common))

        elif item.kind == "coaxial":
            axis = _axis(item, bodies)
            axial = {"cylinder", "cone", "revolve"}
            if not (axial.intersection(bodies[item.subject].primitive_hints)
                    and axial.intersection(bodies[item.target].primitive_hints)):
                raise _relationship_error(
                    item, "relationship.coaxial_requires_axial_geometry",
                    "both bodies must expose promoted axial geometry; box-center alignment is not proof of coaxiality.",
                    "Use aligned for non-axial bodies or decompose each axial region explicitly.",
                )
            for perpendicular in tuple(item for item in ("x", "y", "z") if item != axis):
                subject_feature, created = align(item, perpendicular, "center", "center")
                implementation.extend(created)
            compiled.append(CoaxialRelationship(
                id=item.id, subject=ref(subject_feature, item.subject), target=ref(target_feature, item.target),
                axis=axis, severity=severity, provenance=provenance, description=description,
                implementation_features=implementation, tolerance=tolerance,
            ))

        elif item.kind == "concentric":
            for axis in ("x", "y", "z"):
                subject_feature, created = align(item, axis, "center", "center")
                implementation.extend(created)
            compiled.append(ConcentricRelationship(
                id=item.id, subject=ref(subject_feature, item.subject), target=ref(target_feature, item.target),
                severity=severity, provenance=provenance, description=description,
                implementation_features=implementation, tolerance=tolerance,
            ))

        elif item.kind == "symmetric":
            axes = [item.axis] if item.axis != "auto" else ["x", "y", "z"]
            for axis in axes:
                subject_feature, created = align(item, axis, "center", "center")
                implementation.extend(created)
            compiled.append(SymmetricRelationship(
                id=item.id, subject=ref(subject_feature, item.subject), target=ref(target_feature, item.target),
                axes=axes, severity=severity, provenance=provenance, description=description,
                implementation_features=implementation, tolerance=tolerance,
            ))

        elif item.kind == "nested":
            clearance = _expression(item.clearance)
            infer_expression_dimension(clearance, parameters, "length")
            if evaluate_expression_value(clearance, parameters) < 0:
                raise _relationship_error(
                    item, "relationship.negative_clearance", "clearance cannot be negative.",
                    "Provide a zero or positive envelope clearance.",
                )
            compiled.append(NestedRelationship(
                id=item.id, subject=ref(subject_feature, item.subject), target=ref(target_feature, item.target),
                clearance=clearance, severity=severity, provenance=provenance, description=description,
                tolerance=tolerance,
            ))

        elif item.kind == "connected":
            compiled.append(ConnectedRelationship(
                id=item.id, subject=ref(subject_feature, item.subject), target=ref(target_feature, item.target),
                severity=severity, provenance=provenance, description=description, tolerance=tolerance,
            ))

        diagnostics.append({
            "relationship_id": item.id, "kind": item.kind, "status": contract["status"],
            "subject_body": item.subject, "target_body": item.target,
            "implementation_features": implementation,
        })

    return RelationshipCompilation(compiled_features, results, compiled, diagnostics)


def validate_relationship_contracts(spec: DesignSpec, result_kinds: dict[str, str]) -> None:
    ids: set[str] = set()
    datum_ids = {datum.id for datum in spec.datums}
    feature_ids = set(result_kinds)
    for relationship in spec.relationships:
        if relationship.id in ids:
            raise RelationshipVerificationError(f"Duplicate semantic relationship id: {relationship.id}")
        ids.add(relationship.id)
        if relationship.subject.id == relationship.target.id:
            raise RelationshipVerificationError(
                f"Relationship {relationship.id} cannot reference the same subject and target"
            )
        for label, reference in (("subject", relationship.subject), ("target", relationship.target)):
            available = feature_ids if reference.kind == "feature" else datum_ids
            if reference.id not in available:
                raise RelationshipVerificationError(
                    f"Relationship {relationship.id} {label} references unavailable {reference.kind} {reference.id}"
                )
            if reference.kind == "datum":
                raise RelationshipVerificationError(
                    f"relationship.unsupported.datum_entity: relationship {relationship.id} {label} "
                    "uses a datum entity, but relationship verifier 1.0 currently measures solid results only"
                )
            if reference.kind == "feature" and result_kinds.get(reference.id) != "solid":
                raise RelationshipVerificationError(
                    f"Relationship {relationship.id} {label} must reference a solid feature result"
                )
        for implementation_id in relationship.implementation_features:
            if implementation_id not in feature_ids:
                raise RelationshipVerificationError(
                    f"Relationship {relationship.id} names unavailable implementation feature {implementation_id}"
                )
        for field in ("tolerance", "offset", "clearance"):
            value = getattr(relationship, field, None)
            if value is None:
                continue
            infer_expression_dimension(value, spec.parameters, "length")
            if field in {"tolerance", "clearance"} and evaluate_expression_value(value, spec.parameters) < 0:
                raise RelationshipVerificationError(
                    f"Relationship {relationship.id} {field} cannot be negative"
                )


def _bounds(shape: Any) -> dict[str, float]:
    box = shape.BoundingBox()
    return {
        "xmin": box.xmin, "xmax": box.xmax, "ymin": box.ymin,
        "ymax": box.ymax, "zmin": box.zmin, "zmax": box.zmax,
        "xcenter": (box.xmin + box.xmax) / 2,
        "ycenter": (box.ymin + box.ymax) / 2,
        "zcenter": (box.zmin + box.zmax) / 2,
    }


def _anchor(bounds: dict[str, float], axis: str, anchor: str) -> float:
    return bounds[f"{axis}{'center' if anchor == 'center' else anchor}"]


def verify_semantic_relationships(spec: DesignSpec, objects: dict[str, Any]) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    for relationship in spec.relationships:
        if relationship.subject.kind != "feature" or relationship.target.kind != "feature":
            raise RelationshipVerificationError(
                f"Relationship {relationship.id} uses datum geometry, which verifier {RELATIONSHIP_LANGUAGE_VERSION} cannot measure"
            )
        subject = objects[relationship.subject.id].val()
        target = objects[relationship.target.id].val()
        subject_bounds, target_bounds = _bounds(subject), _bounds(target)
        tolerance = evaluate_expression_value(relationship.tolerance, spec.parameters)
        measured = 0.0
        expected = 0.0
        metric = "residual"

        if isinstance(relationship, (AlignedRelationship, FlushRelationship, OffsetRelationship)):
            expected = evaluate_expression_value(relationship.offset, spec.parameters)
            measured = (
                _anchor(subject_bounds, relationship.axis, relationship.subject_anchor)
                - _anchor(target_bounds, relationship.axis, relationship.target_anchor)
            )
            residual = abs(measured - expected)
        elif isinstance(relationship, CoaxialRelationship):
            perpendicular = tuple(item for item in ("x", "y", "z") if item != relationship.axis)
            deltas = [subject_bounds[f"{axis}center"] - target_bounds[f"{axis}center"]
                      for axis in perpendicular]
            measured = math.sqrt(sum(value * value for value in deltas))
            residual = measured
            metric = "axis_center_distance"
        elif isinstance(relationship, ConcentricRelationship):
            deltas = [subject_bounds[f"{axis}center"] - target_bounds[f"{axis}center"]
                      for axis in ("x", "y", "z")]
            measured = math.sqrt(sum(value * value for value in deltas))
            residual = measured
            metric = "center_distance"
        elif isinstance(relationship, SymmetricRelationship):
            deltas = [abs(subject_bounds[f"{axis}center"] - target_bounds[f"{axis}center"])
                      for axis in relationship.axes]
            measured = max(deltas, default=0.0)
            residual = measured
            metric = "maximum_center_offset"
        elif isinstance(relationship, NestedRelationship):
            clearance = evaluate_expression_value(relationship.clearance, spec.parameters)
            slacks = []
            for axis in ("x", "y", "z"):
                slacks.extend([
                    subject_bounds[f"{axis}min"] - (target_bounds[f"{axis}min"] + clearance),
                    (target_bounds[f"{axis}max"] - clearance) - subject_bounds[f"{axis}max"],
                ])
            measured = min(slacks)
            expected = 0.0
            residual = max(0.0, -measured)
            metric = "minimum_envelope_slack"
        elif isinstance(relationship, ConnectedRelationship):
            measured = float(subject.distance(target))
            residual = measured
            metric = "minimum_shape_distance"
        else:
            raise RelationshipVerificationError(
                f"Relationship {relationship.id} has no deterministic verifier"
            )

        valid = residual <= tolerance
        report = {
            "relationship_id": relationship.id, "kind": relationship.kind,
            "status": "valid" if valid else "invalid", "severity": relationship.severity,
            "metric": metric, "measured": round(measured, 9), "expected": round(expected, 9),
            "residual": round(residual, 9), "tolerance": round(tolerance, 9),
            "subject": relationship.subject.id, "target": relationship.target.id,
            "implementation_features": list(relationship.implementation_features),
        }
        reports.append(report)
        if not valid and relationship.severity == "required":
            raise RelationshipVerificationError(
                f"relationship.unsatisfied.{relationship.kind}: relationship '{relationship.id}' "
                f"has residual {residual:g} mm, exceeding tolerance {tolerance:g} mm"
            )
    return reports
