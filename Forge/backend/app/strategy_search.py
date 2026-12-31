from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

from .operations import REGISTRY
from .repair import replace_shell_with_boolean
from .schemas import (
    BooleanFeature, ConstructionStrategy, DesignSpec, ExtrudeFeature, LiteralExpr,
    PadFeature, RevolveAddFeature, RevolveCutFeature, RevolveFeature,
    StrategyEvaluation, StrategyScore,
)


_OPERATION_RELIABILITY = {
    # Conservative priors. Geometry evaluation evidence can promote these later;
    # an LLM confidence value is never used as kernel reliability.
    "shell": 0.66,
    "loft": 0.72,
    "sweep": 0.76,
    "draft": 0.68,
    "fillet": 0.78,
    "chamfer": 0.82,
    "pad": 0.88,
    "pocket": 0.86,
    "revolve_add": 0.86,
    "revolve_cut": 0.86,
    "union": 0.92,
    "subtract": 0.92,
    "intersect": 0.88,
}


def _spec_fingerprint(spec: DesignSpec) -> str:
    payload = spec.model_dump(mode="json")
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _confirmed_ledger(spec: DesignSpec) -> dict[str, tuple[Any, ...]]:
    return {
        key: (
            parameter.value, parameter.unit, parameter.provenance,
            parameter.locked, parameter.tolerance_lower, parameter.tolerance_upper,
        )
        for key, parameter in spec.parameters.items()
        if parameter.provenance == "user_confirmed" or parameter.locked
    }


def confirmed_intent_preserved(reference: DesignSpec, candidate: DesignSpec) -> bool:
    """A strategy may change construction, never confirmed dimensional evidence."""
    reference_graph = reference.requirement_graph
    candidate_graph = candidate.requirement_graph
    graph_preserved = (
        reference_graph is None and candidate_graph is None
    ) or (
        reference_graph is not None and candidate_graph is not None
        and reference_graph.fingerprint == candidate_graph.fingerprint
        and reference_graph.nodes == candidate_graph.nodes
    )
    return (
        _confirmed_ledger(reference) == _confirmed_ledger(candidate)
        and reference.name == candidate.name
        and reference.purpose == candidate.purpose
        and reference.units == candidate.units
        and reference.manufacturing_intent == candidate.manufacturing_intent
        and reference.relationships == candidate.relationships
        and reference.interfaces == candidate.interfaces
        and reference.manufacturing_profile == candidate.manufacturing_profile
        and graph_preserved
    )


def _literal_zero(value: Any) -> bool:
    if isinstance(value, (int, float)):
        return abs(float(value)) <= 1e-12
    return isinstance(value, LiteralExpr) and abs(value.value) <= 1e-12


def _unique_id(spec: DesignSpec, base: str) -> str:
    used = {feature.id for feature in spec.features}
    if base not in used:
        return base
    index = 2
    while f"{base}_{index}" in used:
        index += 1
    return f"{base}_{index}"


def _replace_combined_feature(spec: DesignSpec, feature_id: str) -> tuple[DesignSpec, str] | None:
    index = next((i for i, item in enumerate(spec.features) if item.id == feature_id), -1)
    if index < 0:
        return None
    feature = spec.features[index]
    repaired = spec.model_copy(deep=True)
    feature = repaired.features[index]

    if isinstance(feature, PadFeature):
        if feature.direction != "forward" or not _literal_zero(feature.draft_angle) or len(feature.inputs) != 2:
            return None
        tool_id = _unique_id(repaired, f"{feature.id}_extruded_tool")
        tool = ExtrudeFeature(
            id=tool_id, operation="extrude", inputs=[feature.inputs[1]],
            distance=deepcopy(feature.distance), both=feature.both,
        )
        result = BooleanFeature(
            id=feature.id, operation="union", inputs=[feature.inputs[0], tool_id],
        )
        repaired.features[index:index + 1] = [tool, result]
        return repaired, f"Expanded pad '{feature.id}' into an extruded tool and explicit union"

    if isinstance(feature, (RevolveAddFeature, RevolveCutFeature)) and len(feature.inputs) == 2:
        tool_id = _unique_id(repaired, f"{feature.id}_revolved_tool")
        tool = RevolveFeature(
            id=tool_id, operation="revolve", inputs=[feature.inputs[1]],
            angle=deepcopy(feature.angle), axis_start=deepcopy(feature.axis_start),
            axis_end=deepcopy(feature.axis_end),
        )
        boolean = "union" if isinstance(feature, RevolveAddFeature) else "subtract"
        result = BooleanFeature(
            id=feature.id, operation=boolean, inputs=[feature.inputs[0], tool_id],
        )
        repaired.features[index:index + 1] = [tool, result]
        return repaired, (
            f"Expanded {feature.operation} '{feature.id}' into a revolved tool and explicit {boolean}"
        )
    return None


def generate_strategies(spec: DesignSpec, maximum: int = 4) -> list[ConstructionStrategy]:
    """Generate only semantics-preserving construction alternatives.

    This is deliberately bounded. A missing safe rewrite is evidence that Forge
    has one strategy, not permission to invent a superficially different model.
    """
    strategies = [ConstructionStrategy(
        id="planner-primary", name="Planner construction",
        description="The typed feature graph produced from semantic decomposition.",
        source="planner", spec=spec.model_copy(deep=True),
        preserved_invariants=["Confirmed parameter ledger", "Declared purpose", "Result topology intent"],
    )]
    seen = {_spec_fingerprint(spec)}
    transformations: list[tuple[str, str]] = []

    for feature in list(spec.features):
        alternate: tuple[DesignSpec, str] | None = None
        if feature.operation == "shell":
            result = replace_shell_with_boolean(spec, feature.id)
            if result:
                alternate = result[0], result[1]["outcome"]
        elif feature.operation in {"pad", "revolve_add", "revolve_cut"}:
            alternate = _replace_combined_feature(spec, feature.id)
        if not alternate:
            continue
        candidate, description = alternate
        if not confirmed_intent_preserved(spec, candidate):
            continue
        fingerprint = _spec_fingerprint(candidate)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        transformations.append((feature.id, description))
        strategies.append(ConstructionStrategy(
            id=f"equivalent-{len(strategies)}",
            name=f"Explicit construction alternative {len(strategies)}",
            description=description,
            source="deterministic_equivalent", spec=candidate,
            transformations=[description],
            preserved_invariants=[
                "All confirmed parameter values and tolerances",
                "Feature result identity for downstream references",
                "Additive/subtractive semantic role",
            ],
        ))
        if len(strategies) >= maximum:
            return strategies

    if len(transformations) > 1 and len(strategies) < maximum:
        combined = spec.model_copy(deep=True)
        applied: list[str] = []
        # Replay by stable feature id because every rewrite preserves that id.
        for feature_id, _ in transformations:
            current = next((item for item in combined.features if item.id == feature_id), None)
            if not current:
                continue
            if current.operation == "shell":
                result = replace_shell_with_boolean(combined, current.id)
                rewritten = (result[0], result[1]["outcome"]) if result else None
            else:
                rewritten = _replace_combined_feature(combined, current.id)
            if rewritten:
                combined, detail = rewritten
                applied.append(detail)
        fingerprint = _spec_fingerprint(combined)
        if applied and fingerprint not in seen and confirmed_intent_preserved(spec, combined):
            strategies.append(ConstructionStrategy(
                id="equivalent-combined", name="Explicit boolean construction",
                description="Expands all safely equivalent combined features into explicit tool solids and booleans.",
                source="deterministic_equivalent", spec=combined,
                transformations=applied,
                preserved_invariants=[
                    "All confirmed parameter values and tolerances",
                    "Declared purpose and units", "Final result identity and operation semantics",
                ],
            ))
    return strategies[:maximum]


def _count_parameter_references(value: Any) -> tuple[int, int]:
    if isinstance(value, dict):
        own = 1 if value.get("kind") == "parameter" else 0
        counts = [_count_parameter_references(item) for item in value.values()]
        return own + sum(item[0] for item in counts), 1 + sum(item[1] for item in counts)
    if isinstance(value, list):
        counts = [_count_parameter_references(item) for item in value]
        return sum(item[0] for item in counts), sum(item[1] for item in counts)
    return 0, 1


def evaluate_strategy(
    strategy: ConstructionStrategy, reference: DesignSpec,
    preflight: dict[str, Any] | None, diagnostic: str | None = None,
    repair_history: list[dict[str, Any]] | None = None,
) -> StrategyEvaluation:
    operations = [feature.operation for feature in strategy.spec.features]
    reliability = sum(_OPERATION_RELIABILITY.get(name, 0.9) for name in operations) / max(1, len(operations))
    dumped = strategy.spec.model_dump(mode="json")
    parameter_refs, nodes = _count_parameter_references(dumped.get("features", []))
    editability = min(1.0, 0.7 + (parameter_refs / max(1, nodes)) * 3.0)
    simplicity = 1.0 / (1.0 + max(0, len(operations) - 1) / 25.0)
    semantic = 1.0 if confirmed_intent_preserved(reference, strategy.spec) else 0.0
    kernel_valid = preflight is not None and bool(preflight.get("valid", True))
    valid = kernel_valid and semantic == 1.0
    repairs = repair_history or []
    repair_penalty = min(1.0, len(repairs) * 0.08)
    total = (
        (0.45 if valid else 0.0)
        + 0.25 * semantic
        + 0.15 * reliability
        + 0.10 * editability
        + 0.05 * simplicity
        - repair_penalty
    )
    total = max(0.0, min(1.0, total))
    return StrategyEvaluation(
        id=strategy.id, name=strategy.name, description=strategy.description,
        source=strategy.source, status="valid" if valid else "invalid",
        transformations=strategy.transformations,
        preserved_invariants=strategy.preserved_invariants,
        review_required=strategy.review_required,
        score=StrategyScore(
            total=round(total, 6), preflight=1.0 if valid else 0.0,
            semantic_preservation=semantic, operation_reliability=round(reliability, 6),
            editability=round(editability, 6), simplicity=round(simplicity, 6),
            repair_penalty=round(repair_penalty, 6),
        ),
        feature_count=len(operations), operations=operations,
        preflight=preflight,
        diagnostic=("Confirmed engineering evidence changed; candidate rejected" if kernel_valid and not semantic else diagnostic),
        repair_history=repairs,
    )


def select_strategy(evaluations: list[StrategyEvaluation]) -> StrategyEvaluation | None:
    valid = [item for item in evaluations if item.status == "valid"]
    if not valid:
        return None
    selected = max(
        valid,
        key=lambda item: (item.score.total, item.score.semantic_preservation,
                          item.score.operation_reliability, -item.feature_count, item.id == "planner-primary"),
    )
    selected.selected = True
    return selected


def strategy_catalog() -> dict[str, Any]:
    return {
        "version": "1.0",
        "maximum_candidates": 4,
        "weights": {
            "kernel_preflight": 0.45, "semantic_preservation": 0.25,
            "operation_reliability": 0.15, "editability": 0.10, "simplicity": 0.05,
        },
        "safe_equivalences": [
            "shell -> explicit outer-minus-inner boolean",
            "pad -> extruded tool + union (zero draft, forward direction)",
            "revolve_add/revolve_cut -> revolved tool + union/subtract",
        ],
        "selection_rule": "Highest score among candidates that pass real OpenCascade preflight and preserve the confirmed ledger.",
        "operation_contract_version": sorted({definition.version for definition in REGISTRY.values()}),
    }
