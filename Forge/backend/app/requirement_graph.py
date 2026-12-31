"""Deterministic requirement-to-geometry traceability for Forge plans.

The language model may propose citations, but it cannot declare a requirement
fulfilled.  This module seeds stable requirement IDs from the approved brief,
resolves citations to actual DesignSpec entities, and upgrades only kernel-backed
evidence after a successful CadQuery preflight.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .schemas import (
    DesignSpec, EngineeringBrief, PartIntent, RequirementCoverage,
    RequirementEvidence, RequirementGraph, SemanticRequirementNode,
)


class RequirementCoverageError(ValueError):
    """A required semantic fact has no replayable implementation evidence."""

    def __init__(self, message: str, gaps: list[str] | None = None):
        super().__init__(message)
        self.gaps = gaps or [message]


def _safe_id(value: str, fallback: str) -> str:
    result = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip()).strip("_").lower()
    if not result or not result[0].isalpha():
        result = f"{fallback}_{result}".rstrip("_")
    return result[:80]


def _fingerprint(nodes: list[SemanticRequirementNode]) -> str:
    payload = [node.model_dump(mode="json") for node in nodes]
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _requirement_kind(statement: str) -> str:
    text = statement.lower()
    if text.startswith(("main topology:", "closure:")):
        return "topology"
    if text.startswith("geometry class:"):
        return "geometry"
    if any(word in text for word in ("coax", "align", "flush", "offset", "concentric", "symmetric", "parallel", "perpendicular", "tangent", "connected")):
        return "relationship"
    if any(word in text for word in ("hole", "slot", "fillet", "chamfer", "rib", "draft", "pocket", "boss", "cut", "thread", "shell", "pattern")):
        return "feature"
    if any(word in text for word in ("mate", "interface", "fit", "clearance")):
        return "interface"
    return "constraint"


def seed_requirement_graph(brief: EngineeringBrief) -> RequirementGraph:
    """Create immutable semantic requirement IDs before any planner call."""
    nodes: list[SemanticRequirementNode] = [SemanticRequirementNode(
        id="req_purpose", kind="purpose", statement=brief.purpose,
        provenance="user_confirmed", source="brief", source_id="purpose", locked=True,
    )]
    dimension_labels = {item.label.strip().lower() for item in brief.confirmed_dimensions}
    for dimension in brief.confirmed_dimensions:
        nodes.append(SemanticRequirementNode(
            id=_safe_id(f"req_dim_{dimension.id}", "req_dim"), kind="dimension",
            statement=f"{dimension.label}: {dimension.value:g} {dimension.unit}",
            provenance=dimension.provenance, source="confirmed_dimension",
            source_id=dimension.id, locked=dimension.provenance == "user_confirmed",
            expected_value=dimension.value, unit=dimension.unit,
        ))
    seen = {node.statement.strip().lower() for node in nodes}
    index = 0
    for statement in brief.requirements:
        normalized = statement.strip().lower()
        if not normalized or normalized in seen:
            continue
        # engineering_brief repeats confirmed dimensions as readable lines; the
        # typed dimension node is the canonical fact and must not be duplicated.
        if any(normalized.startswith(f"{label}:") for label in dimension_labels):
            continue
        index += 1
        kind = _requirement_kind(statement)
        semantic_name = statement.split(":", 1)[0] if ":" in statement else kind
        nodes.append(SemanticRequirementNode(
            id=_safe_id(f"req_{semantic_name}_{index}", f"req_{index}"), kind=kind,
            statement=statement, provenance="user_confirmed", source="requirements",
            source_id=str(index), locked=True,
        ))
        seen.add(normalized)
    for index, statement in enumerate(brief.constraints, start=1):
        nodes.append(SemanticRequirementNode(
            id=_safe_id(f"req_constraint_{index}", "req_constraint"), kind="constraint",
            statement=statement, provenance="user_confirmed", source="constraint",
            source_id=str(index), locked=True,
        ))
    if brief.manufacturing_method and brief.manufacturing_method.lower() not in {"unspecified", "unknown", "n/a", "na"}:
        nodes.append(SemanticRequirementNode(
            id="req_manufacturing", kind="manufacturing",
            statement=f"Manufacturing method: {brief.manufacturing_method}",
            provenance="user_confirmed", source="brief", source_id="manufacturing_method",
            locked=True,
        ))
    for index, statement in enumerate(brief.assumptions, start=1):
        nodes.append(SemanticRequirementNode(
            id=_safe_id(f"req_assumption_{index}", "req_assumption"), kind="assumption",
            statement=statement, severity="desired", provenance="inferred",
            source="assumption", source_id=str(index), locked=False,
        ))
    return RequirementGraph(
        nodes=nodes, coverage=[], status="seeded",
        required_total=sum(node.severity == "required" for node in nodes),
        fingerprint=_fingerprint(nodes),
    )


def normalize_requirement_citations(intent: PartIntent, graph: RequirementGraph) -> PartIntent:
    """Validate planner citations and deterministically link confirmed dimensions."""
    result = intent.model_copy(deep=True)
    valid = {node.id for node in graph.nodes}
    dimension_nodes = {
        node.source_id: node.id for node in graph.nodes if node.kind == "dimension"
    }

    def clean(values: list[str], owner: str) -> list[str]:
        unknown = sorted(set(values) - valid)
        if unknown:
            raise RequirementCoverageError(
                f"{owner} cites unknown requirement IDs: {', '.join(unknown)}"
            )
        return list(dict.fromkeys(values))

    for dimension in result.dimensions:
        dimension.requirement_ids = clean(dimension.requirement_ids, f"Dimension '{dimension.id}'")
        canonical = dimension_nodes.get(dimension.id)
        if canonical and canonical not in dimension.requirement_ids:
            dimension.requirement_ids.append(canonical)
    for body in result.bodies:
        body.requirement_ids = clean(body.requirement_ids, f"Body '{body.id}'")
    for relationship in result.relationships:
        if isinstance(relationship, str):
            continue
        relationship.requirement_ids = clean(
            relationship.requirement_ids, f"Relationship '{relationship.id}'"
        )
    for interface in result.interfaces:
        interface.requirement_ids = clean(
            interface.requirement_ids, f"Interface '{interface.id}'"
        )
    return result


def _coverage_status(evidence: list[RequirementEvidence]) -> str:
    if not evidence:
        return "missing"
    verifications = {item.verification for item in evidence}
    if verifications <= {"exact", "kernel"}:
        return "verified"
    if "target_valid" in verifications:
        return "implemented"
    if "declaration" in verifications:
        return "declared"
    return "assumed"


def compile_requirement_graph(
    graph: RequirementGraph, intent: PartIntent, spec: DesignSpec,
    body_results: dict[str, str], *, reject_gaps: bool = True,
) -> RequirementGraph:
    """Resolve every semantic citation to a concrete DesignSpec entity."""
    result = graph.model_copy(deep=True)
    evidence: dict[str, list[RequirementEvidence]] = {node.id: [] for node in result.nodes}

    def add(requirement_id: str, item: RequirementEvidence) -> None:
        if requirement_id in evidence and item not in evidence[requirement_id]:
            evidence[requirement_id].append(item)

    for node in result.nodes:
        if node.kind == "purpose":
            add(node.id, RequirementEvidence(
                kind="design_field", target_id="purpose", verification="declaration",
                detail="Preserved verbatim in DesignSpec.purpose",
            ))
        elif node.kind == "manufacturing":
            add(node.id, RequirementEvidence(
                kind="design_field", target_id="manufacturing_intent", verification="declaration",
                detail="Preserved in the explicit manufacturing-intent field",
            ))
        elif node.kind == "assumption":
            add(node.id, RequirementEvidence(
                kind="assumption", target_id=node.source_id, verification="assumption",
                detail="Exposed for explicit plan review",
            ))
        elif node.kind == "geometry" and node.statement.lower().startswith("geometry class:"):
            add(node.id, RequirementEvidence(
                kind="capability", target_id="typed_operation_language", verification="declaration",
                detail="Declared against the supported operation registry",
            ))

    for dimension in intent.dimensions:
        if dimension.id not in spec.parameters:
            continue
        for requirement_id in dimension.requirement_ids:
            add(requirement_id, RequirementEvidence(
                kind="parameter", target_id=dimension.id, verification="exact",
                detail=f"Named parameter '{dimension.id}' preserves the approved value",
                source="planner_mapping",
            ))
    for body in intent.bodies:
        target = body_results.get(body.id)
        if not target:
            continue
        for requirement_id in body.requirement_ids:
            add(requirement_id, RequirementEvidence(
                kind="feature", target_id=target, verification="target_valid",
                detail=f"Semantic body '{body.id}' compiles to feature '{target}'",
                source="planner_mapping",
            ))
    for relationship in intent.relationships:
        if isinstance(relationship, str):
            continue
        for requirement_id in relationship.requirement_ids:
            add(requirement_id, RequirementEvidence(
                kind="relationship", target_id=relationship.id, verification="kernel",
                detail=f"Semantic relationship '{relationship.id}' is checked after preflight",
                source="planner_mapping",
            ))
    for interface in spec.interfaces:
        for requirement_id in interface.requirement_ids:
            add(requirement_id, RequirementEvidence(
                kind="interface", target_id=interface.id, verification="kernel",
                detail=f"Mating interface '{interface.id}' is checked using worst-case tolerance bounds after preflight",
                source="planner_mapping",
            ))
    if spec.manufacturing_profile is not None:
        for rule in spec.manufacturing_profile.rules:
            for requirement_id in rule.requirement_ids:
                add(requirement_id, RequirementEvidence(
                    kind="manufacturing_rule", target_id=rule.id, verification="kernel",
                    detail=f"Configured manufacturing rule '{rule.id}' is evaluated after preflight",
                ))

    operations = {feature.operation for feature in spec.features}
    for node in result.nodes:
        text = node.statement.lower()
        if "flat" in text and "end" in text and operations.intersection({"cylinder", "cone", "revolve", "extrude"}):
            add(node.id, RequirementEvidence(
                kind="validation_rule", target_id="planar_extreme_pair:z", verification="kernel",
                detail="OpenCascade must find planar faces at both Z-extreme ends of the final solid",
            ))
        if node.kind == "topology" and text.startswith("main topology:"):
            expected = text.split(":", 1)[1].strip()
            if expected == "solid":
                add(node.id, RequirementEvidence(
                    kind="validation_rule", target_id="final_solid", verification="kernel",
                    detail="Final result must reopen as one valid positive-volume solid",
                ))
            elif expected == "hollow" and operations.intersection({"shell", "subtract", "pocket", "revolve_cut"}):
                target = next(feature.id for feature in reversed(spec.features)
                              if feature.operation in {"shell", "subtract", "pocket", "revolve_cut"})
                add(node.id, RequirementEvidence(
                    kind="feature", target_id=target, verification="target_valid",
                    detail=f"Material-removal operation '{target}' implements the hollow topology",
                ))
        elif node.kind == "topology" and text.startswith("closure:"):
            expected = text.split(":", 1)[1].strip()
            if expected == "not_applicable":
                add(node.id, RequirementEvidence(
                    kind="validation_rule", target_id="closure_not_applicable",
                    verification="exact", detail="Closure is explicitly not applicable to this topology",
                ))
            elif expected in {"open", "closed"}:
                candidates = [feature.id for feature in spec.features
                              if feature.operation in {"shell", "subtract", "pocket", "revolve_cut"}]
                if candidates:
                    add(node.id, RequirementEvidence(
                        kind="feature", target_id=candidates[-1], verification="target_valid",
                        detail=f"Closure '{expected}' is implemented by the reviewed material-removal feature",
                    ))

    coverage: list[RequirementCoverage] = []
    gaps: list[str] = []
    for node in result.nodes:
        items = evidence[node.id]
        status = _coverage_status(items)
        diagnostic = ""
        if status == "missing":
            diagnostic = f"No parameter, feature, relationship, or validation proof implements: {node.statement}"
            if node.severity == "required":
                gaps.append(diagnostic)
        coverage.append(RequirementCoverage(
            requirement_id=node.id, status=status, evidence=items, diagnostic=diagnostic,
        ))
    result.coverage = coverage
    result.required_total = sum(node.severity == "required" for node in result.nodes)
    required_ids = {node.id for node in result.nodes if node.severity == "required"}
    result.required_covered = sum(
        item.requirement_id in required_ids and item.status not in {"missing", "unsupported"}
        for item in coverage
    )
    result.status = "complete" if result.required_covered == result.required_total else "incomplete"
    result.fully_verified = all(
        item.status == "verified" for item in coverage if item.requirement_id in required_ids
    )
    result.gaps = gaps
    result.fingerprint = _fingerprint(result.nodes)
    if gaps and reject_gaps:
        raise RequirementCoverageError(
            f"Requirement coverage stopped before preflight: {len(gaps)} required fact(s) have no implementation evidence.",
            gaps,
        )
    return result


def validate_requirement_graph(spec: DesignSpec) -> None:
    graph = spec.requirement_graph
    if graph is None:
        return  # Historical specifications remain readable and exportable.
    if graph.fingerprint != _fingerprint(graph.nodes):
        raise RequirementCoverageError("Requirement graph fingerprint does not match its immutable nodes")
    node_ids = [node.id for node in graph.nodes]
    if len(node_ids) != len(set(node_ids)):
        raise RequirementCoverageError("Requirement graph contains duplicate node IDs")
    if {item.requirement_id for item in graph.coverage} != set(node_ids):
        raise RequirementCoverageError("Requirement graph coverage does not match its requirement nodes")
    feature_ids = {feature.id for feature in spec.features}
    relationship_ids = {item.id for item in spec.relationships}
    interface_ids = {item.id for item in spec.interfaces}
    manufacturing_rule_ids = {
        item.id for item in (spec.manufacturing_profile.rules if spec.manufacturing_profile else [])
    }
    for item in graph.coverage:
        for proof in item.evidence:
            if proof.kind == "parameter" and proof.target_id not in spec.parameters:
                raise RequirementCoverageError(f"Requirement evidence references unknown parameter '{proof.target_id}'")
            if proof.kind == "feature" and proof.target_id not in feature_ids:
                raise RequirementCoverageError(f"Requirement evidence references unknown feature '{proof.target_id}'")
            if proof.kind == "relationship" and proof.target_id not in relationship_ids:
                raise RequirementCoverageError(f"Requirement evidence references unknown relationship '{proof.target_id}'")
            if proof.kind == "interface" and proof.target_id not in interface_ids:
                raise RequirementCoverageError(f"Requirement evidence references unknown interface '{proof.target_id}'")
            if proof.kind == "manufacturing_rule" and proof.target_id not in manufacturing_rule_ids:
                raise RequirementCoverageError(f"Requirement evidence references unknown manufacturing rule '{proof.target_id}'")
    if graph.status == "incomplete" or graph.required_covered != graph.required_total:
        raise RequirementCoverageError(
            f"Requirement coverage is incomplete ({graph.required_covered}/{graph.required_total} required facts linked)",
            graph.gaps,
        )


def _planar_extreme_pair(result: Any, axis: str, tolerance: float = 1e-6) -> bool:
    if result is None:
        return False
    solid = result.val()
    box = solid.BoundingBox()
    extremes = {
        "x": (box.xmin, box.xmax), "y": (box.ymin, box.ymax), "z": (box.zmin, box.zmax),
    }[axis]
    planar_centers = [
        getattr(face.Center(), axis) for face in result.faces().vals()
        if face.geomType().upper() == "PLANE"
    ]
    return all(any(abs(center - extreme) <= tolerance for center in planar_centers)
               for extreme in extremes)


def verify_requirement_graph(
    spec: DesignSpec, build_report: dict[str, Any], body_count: int, result: Any | None = None,
) -> RequirementGraph | None:
    """Upgrade only evidence confirmed by the actual CadQuery/OpenCascade build."""
    if spec.requirement_graph is None:
        return None
    graph = spec.requirement_graph.model_copy(deep=True)
    valid_features = {item["feature_id"] for item in build_report.get("feature_reports", [])
                      if item.get("status") == "valid"}
    valid_relationships = {item["relationship_id"] for item in build_report.get("relationship_reports", [])
                           if item.get("status") == "valid"}
    valid_interfaces = {item["interface_id"] for item in build_report.get("interface_reports", [])
                        if item.get("status") == "valid"}
    valid_manufacturing_rules = {item["rule_id"] for item in build_report.get("manufacturing_reports", [])
                                 if item.get("status") == "valid"}
    required_ids = {node.id for node in graph.nodes if node.severity == "required"}
    for item in graph.coverage:
        verified = []
        for proof in item.evidence:
            if proof.kind == "parameter" and proof.target_id in spec.parameters:
                verified.append(True)
            elif proof.kind == "feature":
                verified.append(proof.target_id in valid_features)
            elif proof.kind == "relationship":
                verified.append(proof.target_id in valid_relationships)
            elif proof.kind == "interface":
                verified.append(proof.target_id in valid_interfaces)
            elif proof.kind == "manufacturing_rule":
                verified.append(proof.target_id in valid_manufacturing_rules)
            elif proof.kind == "validation_rule" and proof.target_id == "final_solid":
                verified.append(body_count == 1)
            elif proof.kind == "validation_rule" and proof.target_id == "closure_not_applicable":
                verified.append(True)
            elif proof.kind == "validation_rule" and proof.target_id.startswith("planar_extreme_pair:"):
                verified.append(_planar_extreme_pair(result, proof.target_id.rsplit(":", 1)[1]))
        if verified and all(verified) and all(
            proof.verification in {"exact", "kernel"} for proof in item.evidence
        ):
            item.status = "verified"
        elif any(proof.kind in {"feature", "relationship", "interface", "manufacturing_rule"} for proof in item.evidence) and verified and all(verified):
            item.status = "implemented"
    graph.required_covered = sum(
        item.requirement_id in required_ids and item.status not in {"missing", "unsupported"}
        for item in graph.coverage
    )
    graph.status = "complete" if graph.required_covered == graph.required_total else "incomplete"
    graph.fully_verified = all(
        item.status == "verified" for item in graph.coverage if item.requirement_id in required_ids
    )
    return graph
