from __future__ import annotations

from collections import defaultdict
import re
from typing import Iterable

from .operations import REGISTRY, operation_catalog
from .requirements import missing_requirement_ids
from .relationships import relationship_catalog
from .schemas import (
    CapabilityGap, CapabilityOperationEvidence, CapabilityVerdict,
    EngineeringBrief, RequirementSpec,
)


MANIFEST_VERSION = "1.1"


GEOMETRY_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "primitive": ("solid.primitive",),
    "prismatic": ("construction.prismatic",),
    "rotational": ("construction.rotational",),
    "profile": ("construction.profile",),
    "swept": ("construction.swept",),
    "composite": ("boolean.combine",),
}


# These are geometry semantics, never object-name templates. They identify the
# operation language a request needs; they do not prescribe a feature history.
FEATURE_CAPABILITY_PATTERNS: tuple[tuple[re.Pattern[str], str, str | None], ...] = (
    (re.compile(r"\bconstrained\s+sketch|fully\s+constrained\s+profile|degrees?\s+of\s+freedom\b"), "sketch.constraint_graph", "constrained_sketch"),
    (re.compile(r"\bpad(?:ded|ding)?\b|\badditive\s+extrusion\b|\bboss(?:es)?\b"), "feature.pad", "pad"),
    (re.compile(r"\bpocket(?:ed|ing)?\b|\bblind\s+recess\b|\bthrough[- ]all\s+cut\b"), "feature.pocket", "pocket"),
    (re.compile(r"\brevolve[- ]add\b|\brevolved\s+boss\b"), "feature.revolve_add", "revolve_add"),
    (re.compile(r"\brevolve[- ]cut\b|\brevolved\s+(?:cut|groove)\b|\bannular\s+groove\b"), "feature.revolve_cut", "revolve_cut"),
    (re.compile(r"\bcounterbores?|counterbored\s+holes?\b"), "feature.counterbore", "counterbore_hole"),
    (re.compile(r"\bspotfaces?|spotfacing\b"), "feature.spotface", "spotface"),
    (re.compile(r"\bribs?|gussets?|webs?\b"), "feature.rib", "rib"),
    (re.compile(r"\bdraft\s+angle|drafted\s+faces?|mold\s+taper\b"), "feature.draft", "draft"),
    (re.compile(r"\bsplit\s+(?:the\s+)?(?:body|solid)|bisect(?:ed|ion)?\b"), "feature.split", "split"),
    (re.compile(r"\b(?:through|blind|countersunk?)\s+holes?\b|\bholes?\b|\bbores?\b"), "feature.hole", "hole"),
    (re.compile(r"\bslots?|keyways?\b"), "feature.slot", "slot"),
    (re.compile(r"\bfillets?|rounded\s+edges?\b"), "feature.fillet", "fillet"),
    (re.compile(r"\bchamfers?|bevel(?:ed|s)?\b"), "feature.chamfer", "chamfer"),
    (re.compile(r"\blinear\s+(?:pattern|array)|rectangular\s+(?:pattern|array)\b"), "pattern.linear", "linear_pattern"),
    (re.compile(r"\bcircular\s+(?:pattern|array)|radial\s+(?:pattern|array)\b"), "pattern.circular", "circular_pattern"),
    (re.compile(r"\bmirror(?:ed|ing)?\b|\bsymmetric\s+copy\b"), "transform.mirror", "mirror"),
    (re.compile(r"\bsweep|along\s+(?:a\s+)?path\b"), "construction.swept", "sweep"),
    (re.compile(r"\bloft|transition\s+between\s+profiles\b"), "construction.lofted", "loft"),
    (re.compile(r"\brevolve|revolved\b"), "feature.revolve", "revolve"),
    (re.compile(r"\bextrude|extruded\b"), "feature.extrude", "extrude"),
    (re.compile(r"\bshell(?:ed)?\b|\bhollow\b|\bcavity\b"), "construction.hollow", "shell"),
    (re.compile(r"\bsubtract|cut\s+(?:away|out)|difference\b"), "boolean.subtract", "subtract"),
    (re.compile(r"\bunion|fuse|join\s+(?:the\s+)?solids?\b"), "boolean.union", "union"),
    (re.compile(r"\bintersect(?:ion)?\b"), "boolean.intersect", "intersect"),
    (re.compile(r"\bcylind(?:er|rical)|round\s+shaft\b"), "solid.primitive.cylinder", "cylinder"),
    (re.compile(r"\bspher(?:e|ical)|\bball\s+form\b"), "solid.primitive.sphere", "sphere"),
    (re.compile(r"\bcone|conical|frustum\b"), "solid.primitive.cone", "cone"),
    (re.compile(r"\bwedge|tapered\s+prism\b"), "solid.primitive.wedge", "wedge"),
    (re.compile(r"\brectangular\s+(?:solid|prism)|cuboid\b"), "solid.primitive.box", "box"),
)


SCOPE_BOUNDARIES: tuple[tuple[re.Pattern[str], str, str, str], ...] = (
    (re.compile(r"\bassembly|assemblies|bill\s+of\s+materials|\bbom\b|mate\s+constraint"),
     "scope.assemblies", "Assemblies and component mates are not supported by the current single-part compiler.",
     "Design one component at a time, or wait for the assembly graph capability."),
    (re.compile(r"\bfea\b|finite\s+element|stress\s+analysis|load\s+simulation|certif(?:y|ied)"),
     "analysis.structural", "Forge cannot certify structural adequacy or run validated engineering simulation.",
     "Use Forge for the geometry, then verify it in an appropriate engineering analysis workflow."),
    (re.compile(r"\borganic|sculpt(?:ed|ing)?|character|class[- ]?a\s+surface|subdivision\s+surface"),
     "surface.organic", "Organic sculpting and Class-A surfacing are outside the deterministic mechanical language.",
     "Reframe the request as bounded mechanical profiles and surfaces, or use a sculpting/surfacing tool."),
    (re.compile(r"\bsheet\s*metal|unfold|flat\s+pattern|bend\s+allowance"),
     "manufacturing.sheet_metal", "Sheet-metal bends and unfold/refold are not implemented.",
     "Model a finished solid approximation, or wait for the sheet-metal operation family."),
    (re.compile(r"\bengineering\s+drawing|manufacturing\s+drawing|gd&t|title\s+block"),
     "documentation.drawing", "Associative engineering drawings and GD&T are not implemented.",
     "Export the validated solid and create the controlled drawing in a drawing-capable CAD system."),
    (re.compile(r"\bspring|coil|helical\s+sweep|helix\b"),
     "feature.helical_sweep", "Helical paths and spring/coil solids are not implemented.",
     "Use a non-helical nominal envelope, or wait for the helical sweep operation."),
    (re.compile(r"\bgear\s+teeth|involute\s+gear|worm\s+gear"),
     "feature.gear_profile", "Validated involute and gear-standard profile generation is not implemented.",
     "Provide a reviewed gear profile as a sketch/reference, or wait for the gear feature family."),
)


THREAD_PATTERN = re.compile(r"\bthread(?:ed|s|ing)?\b|\b(?:m\d+(?:\.\d+)?)\s*(?:x\s*\d+(?:\.\d+)?)?\b")
THREAD_APPROXIMATION_ID = "nominal_thread_metadata"


def _available_capabilities() -> set[str]:
    return {capability for definition in REGISTRY.values() for capability in definition.capabilities}


def _providers_by_capability() -> dict[str, list[str]]:
    result: dict[str, list[str]] = defaultdict(list)
    for name, definition in REGISTRY.items():
        for capability in definition.capabilities:
            result[capability].append(name)
    return {key: sorted(value) for key, value in sorted(result.items())}


def capability_manifest(verdict_evaluation: dict | None = None,
                        geometry_evaluation: dict | None = None) -> dict:
    """Return the executable support boundary generated from operation contracts.

    Evaluation evidence is intentionally marked unmeasured until the evaluation
    runner lands. The API must never manufacture confidence from model output.
    """
    operations = operation_catalog(include_schema=False)
    operation_results = (geometry_evaluation or {}).get("operation_results", {})
    for operation in operations:
        evidence = operation_results.get(operation["name"])
        operation["geometry_evaluation"] = evidence or {
            "status": "unmeasured", "total": 0, "passed": 0,
            "failed": 0, "pass_rate": None,
        }
    measured = geometry_evaluation is not None
    return {
        "manifest_version": MANIFEST_VERSION,
        "cad_language": {"name": "DesignSpec", "current_version": "3.0", "readable_versions": ["1.0", "2.0", "3.0"]},
        "scope": {
            "supported": "Parametric, hard-surface, single-part mechanical solids composed from promoted operation contracts.",
            "boundaries": [
                {"capability": capability, "reason": reason, "suggested_action": action}
                for _, capability, reason, action in SCOPE_BOUNDARIES
            ],
        },
        "capability_index": _providers_by_capability(),
        "relationship_language": relationship_catalog(),
        "operations": operations,
        "evaluation": {
            "status": "measured" if measured else "unmeasured",
            "cases": geometry_evaluation.get("cases", 0) if measured else 0,
            "confidence_policy": (
                "Pass rates describe only the declared deterministic golden corpus; they are not a claim of universal prompt or geometry success."
                if measured else
                "No numerical geometry confidence is published until a versioned evaluation cohort exists."
            ),
            "operation_geometry": geometry_evaluation or {"status": "unmeasured", "cases": 0},
            "verdict_classifier": verdict_evaluation or {"status": "not_run", "cases": 0},
        },
        "invariants": [
            "No model-generated code execution",
            "Confirmed facts cannot change silently",
            "Every accepted plan passes deterministic validation and disposable preflight",
            "Exports remain disabled until approval",
            "Unknown or ambiguous capabilities stop with a structured gap",
        ],
    }


def _text_for_requirements(requirements: RequirementSpec) -> str:
    return ". ".join([
        requirements.design_intent,
        *requirements.features,
        *requirements.relationships,
        requirements.source_summary,
    ]).lower()


def _text_for_brief(brief: EngineeringBrief) -> str:
    return ". ".join([
        brief.purpose, *brief.requirements, *brief.constraints, *brief.assumptions,
    ]).lower()


def _append_unique(target: list[str], values: Iterable[str]) -> None:
    for value in values:
        if value not in target:
            target.append(value)


_NEGATION = re.compile(
    r"\b(?:no|without|exclude(?:s|d|ing)?|omit(?:s|ted|ting)?|do\s+not|does\s+not|don't|doesn't|not\s+requiring)\b"
)


def _positive_search(pattern: re.Pattern[str], text: str) -> bool:
    """Match requested capabilities without treating explicit exclusions as features."""
    for match in pattern.finditer(text):
        prefix = text[:match.start()]
        boundary = max(
            prefix.rfind("."), prefix.rfind(","), prefix.rfind(";"), prefix.rfind(":"),
            prefix.rfind(" but "), prefix.rfind(" however "),
        )
        clause = prefix[boundary + 1:]
        if not _NEGATION.search(clause):
            return True
    return False


def _operation_evidence(required_capabilities: list[str], required_operations: list[str]) -> list[CapabilityOperationEvidence]:
    selected = set(required_operations)
    for name, definition in REGISTRY.items():
        if set(definition.capabilities) & set(required_capabilities):
            selected.add(name)
    return [
        CapabilityOperationEvidence(
            operation=name, version=REGISTRY[name].version,
            capabilities=list(REGISTRY[name].capabilities), maturity="experimental",
            evaluation_cases=0, pass_rate=None,
            known_limitations=list(REGISTRY[name].known_limitations),
        )
        for name in sorted(selected) if name in REGISTRY
    ]


def evaluate_capability(
    requirements: RequirementSpec | None = None,
    brief: EngineeringBrief | None = None,
    approved_approximations: Iterable[str] = (),
) -> CapabilityVerdict:
    """Evaluate feasibility without asking an AI to rate its own confidence."""
    if requirements is None and brief is None:
        raise ValueError("Either requirements or brief is required")

    text = _text_for_requirements(requirements) if requirements else _text_for_brief(brief)  # type: ignore[arg-type]
    required_capabilities: list[str] = []
    required_operations: list[str] = []
    gaps: list[CapabilityGap] = []

    if requirements is not None:
        for requirement_id in missing_requirement_ids(requirements):
            gaps.append(CapabilityGap(
                code=f"requirement.{requirement_id}", category="missing_requirement",
                requirement_id=requirement_id,
                message=f"The deterministic requirement slot '{requirement_id}' is unresolved.",
                suggested_action="Answer the targeted clarification before feature planning.",
            ))
        if requirements.geometry_class == "unknown":
            gaps.append(CapabilityGap(
                code="requirement.geometry_class", category="missing_requirement",
                requirement_id="geometry.class",
                message="The construction class is still unknown.",
                suggested_action="Describe whether the main geometry is primitive, prismatic, rotational, profile-based, swept, or composite.",
            ))
        else:
            _append_unique(required_capabilities, GEOMETRY_CAPABILITIES[requirements.geometry_class])
        if requirements.topology == "hollow":
            _append_unique(required_capabilities, ("construction.hollow",))

    for pattern, capability, operation in FEATURE_CAPABILITY_PATTERNS:
        if _positive_search(pattern, text):
            _append_unique(required_capabilities, (capability,))
            if operation:
                _append_unique(required_operations, (operation,))

    for pattern, capability, message, action in SCOPE_BOUNDARIES:
        if _positive_search(pattern, text):
            gaps.append(CapabilityGap(
                code=f"scope.{capability}", category="scope_boundary", capability=capability,
                message=message, suggested_action=action,
            ))
            _append_unique(required_capabilities, (capability,))

    approved = set(approved_approximations)
    if _positive_search(THREAD_PATTERN, text):
        if THREAD_APPROXIMATION_ID in approved:
            _append_unique(required_capabilities, ("feature.thread_metadata",))
            _append_unique(required_operations, ("hole",))
        else:
            gaps.append(CapabilityGap(
                code="approximation.nominal_thread_metadata", category="approximation",
                capability="feature.thread_geometry",
                message="True helical thread solids are unavailable; Forge can preserve thread standard metadata and generate nominal shaft/hole geometry only.",
                suggested_action=f"Explicitly approve approximation '{THREAD_APPROXIMATION_ID}', or remove the thread requirement.",
            ))
            _append_unique(required_capabilities, ("feature.thread_geometry",))

    available_capabilities = _available_capabilities()
    unavailable = sorted(set(required_capabilities) - available_capabilities)
    already_reported = {gap.capability for gap in gaps}
    for capability in unavailable:
        if capability in already_reported:
            continue
        gaps.append(CapabilityGap(
            code=f"capability.missing.{capability}", category="missing_capability", capability=capability,
            message=f"The current deterministic CAD language does not provide '{capability}'.",
            suggested_action="Simplify the unsupported geometric requirement or add and promote the required operation contract.",
        ))

    scope_or_missing = any(gap.category in {"scope_boundary", "missing_capability"} for gap in gaps)
    clarification = any(gap.category == "missing_requirement" for gap in gaps)
    approximation = any(gap.category == "approximation" for gap in gaps)
    if scope_or_missing:
        status = "unsupported"
        summary = "The request crosses a precise current capability boundary."
    elif clarification:
        status = "supported_with_clarification"
        summary = "The operation language appears applicable, but deterministic requirements are still missing."
    elif approximation:
        status = "supported_with_approximation"
        summary = "The request is constructible only after an explicit approximation is approved."
    else:
        status = "supported"
        summary = "The required geometry maps to currently implemented operation contracts."

    evidence = _operation_evidence(required_capabilities, required_operations)
    return CapabilityVerdict(
        status=status, summary=summary,
        required_capabilities=sorted(set(required_capabilities)),
        required_operations=sorted(set(required_operations)),
        available_operations=sorted(REGISTRY), gaps=gaps, evidence=evidence,
        confidence=None, confidence_basis="unmeasured",
        planning_allowed=status == "supported",
    )
