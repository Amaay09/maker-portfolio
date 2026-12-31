from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from time import perf_counter
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from .capabilities import evaluate_capability
from .schemas import RequirementDimension, RequirementSpec


SUITE_VERSION = "capability-verdict-1.0"


class EvaluationExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal[
        "supported", "supported_with_clarification",
        "supported_with_approximation", "unsupported",
    ]
    required_capabilities: list[str] = Field(default_factory=list)
    gap_codes: list[str] = Field(default_factory=list)


class EvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    category: str
    prompt: str
    requirements: RequirementSpec
    expectation: EvaluationExpectation


class EvaluationFailure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    category: str
    prompt: str
    errors: list[str]
    actual_status: str


class EvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suite_version: str = SUITE_VERSION
    started_at: str
    duration_ms: int
    total: int
    passed: int
    failed: int
    pass_rate: float = Field(ge=0, le=1)
    status_counts: dict[str, int]
    category_results: dict[str, dict[str, int | float]]
    failures: list[EvaluationFailure]


VARIANTS = [
    "Design", "Create", "Build", "Model", "Generate",
    "Make", "Produce", "Construct", "Prepare", "Draft",
    "I need", "Please design", "Can you create", "Develop", "Form",
    "Define", "Lay out", "Compose", "Help me model", "Plan",
]


def _dimensions(*items: tuple[str, str, float, str]) -> list[RequirementDimension]:
    return [
        RequirementDimension(
            id=dimension_id, label=label, value=value, role=role,
            provenance="user_confirmed",
        )
        for dimension_id, label, value, role in items
    ]


def _case_requirements(
    prompt: str, geometry_class: str, topology: str, closure: str,
    dimensions: list[RequirementDimension], features: list[str] | None = None,
) -> RequirementSpec:
    return RequirementSpec(
        design_intent=prompt, geometry_class=geometry_class,
        topology=topology, closure=closure, dimensions=dimensions,
        features=features or [], source_summary=prompt,
    )


def _scenario(
    slug: str, category: str, noun_phrases: list[str],
    requirements: Callable[[str], RequirementSpec], expectation: EvaluationExpectation,
) -> list[EvaluationCase]:
    if len(noun_phrases) != 20:
        raise ValueError(f"Scenario {slug} requires exactly 20 paraphrases")
    return [
        EvaluationCase(
            id=f"{slug}-{index:02d}", category=category,
            prompt=f"{VARIANTS[index - 1]} {phrase}",
            requirements=requirements(f"{VARIANTS[index - 1]} {phrase}"),
            expectation=expectation,
        )
        for index, phrase in enumerate(noun_phrases, start=1)
    ]


def capability_corpus() -> list[EvaluationCase]:
    """A versioned 200-prompt cohort for deterministic support-boundary behavior.

    Object words are welcome in an evaluation corpus; runtime capability is
    still decided from typed geometry class, topology, features, and semantic
    capability phrases rather than an object-template router.
    """
    cases: list[EvaluationCase] = []
    solid_dims = _dimensions(("diameter", "Diameter", 4, "overall"), ("length", "Length", 10, "overall"))
    hollow_dims = _dimensions(
        ("outer_radius", "Outer radius", 5, "overall"),
        ("height", "Height", 10, "overall"),
        ("wall_thickness", "Wall thickness", 1, "wall"),
    )
    plate_dims = _dimensions(
        ("width", "Width", 80, "overall"), ("depth", "Depth", 50, "overall"),
        ("thickness", "Thickness", 5, "overall"), ("hole_diameter", "Hole diameter", 4, "feature"),
    )

    cases += _scenario("solid-rotational", "supported.primitive", [
        "a cylindrical solid 10 mm long and 4 mm in diameter",
        "one solid cylinder with diameter 4 mm and axial length 10 mm",
        "a round shaft using a 4 mm diameter and 10 mm length",
        "a cylindrical pin, 10 mm high with a 2 mm radius",
        "a rotational solid whose diameter is 4 mm and length is 10 mm",
        "a filled cylindrical body measuring 4 mm across and 10 mm long",
        "a simple solid cylinder along Z, radius 2 mm, height 10 mm",
        "a 10 mm axial cylinder with a 4 mm outside diameter",
        "a round solid form with 2 mm radius and 10 mm extent",
        "a cylindrical spacer blank without a bore, 4 by 10 mm",
        "a solid pin from circular geometry, diameter 4 mm, length 10 mm",
        "a cylinder that is 10 mm tall and 4 mm wide across its circle",
        "a rotational primitive with 2 mm radius and 10 mm height",
        "a filled round bar segment, OD 4 mm and length 10 mm",
        "a plain cylindrical body with no openings, 4 mm diameter, 10 mm long",
        "a Z-axis cylinder sized to radius 2 mm and height 10 mm",
        "a solid circular-section shaft with the confirmed 4 and 10 mm sizes",
        "a basic cylindrical volume, 10 mm length by 4 mm diameter",
        "a round pin with no hollow region, 2 mm radius and 10 mm length",
        "one cylindrical material body bounded by a 4 mm diameter and 10 mm length",
    ], lambda prompt: _case_requirements(prompt, "rotational", "solid", "not_applicable", solid_dims),
       EvaluationExpectation(status="supported", required_capabilities=["construction.rotational"]))

    cases += _scenario("hollow-rotational", "supported.hollow", [
        "an open hollow cylinder with 5 mm outer radius, 10 mm height, and 1 mm walls",
        "a cylindrical cup open at the top with uniform 1 mm wall thickness",
        "a thin-walled round tube with a closed base and exposed upper opening",
        "a hollow rotational form whose top face is removed",
        "a cylindrical vessel with an open end and 1 mm walls",
        "an open-top circular shell using the confirmed radius, height, and wall",
        "a round cavity inside a cylinder while preserving a 1 mm bottom and side wall",
        "a hollow cylinder, uncapped on top, sized by outer radius and height",
        "a cylindrical container without a lid and with uniform wall thickness",
        "an open circular cup from a shelled rotational solid",
        "a thin cylindrical housing open along positive Z",
        "a hollow round form with one opening and a retained bottom",
        "a cylindrical shell that is open on its upper face",
        "an open-ended cup-like cylinder with 1 mm material walls",
        "a round enclosure body with an exposed top opening",
        "a hollow cylinder with no top cap and a 1 mm base",
        "a circular container generated by subtracting an inner cavity",
        "a rotational hollow body open at the top",
        "a uniform-wall cylindrical vessel without a cover",
        "a cup-shaped cylinder defined by 5 mm outer radius and 10 mm depth",
    ], lambda prompt: _case_requirements(prompt, "rotational", "hollow", "open", hollow_dims),
       EvaluationExpectation(status="supported", required_capabilities=["construction.rotational", "construction.hollow"]))

    cases += _scenario("prismatic-holes", "supported.composite", [
        "a rectangular solid with four through holes",
        "an extruded plate containing circular bores",
        "a prismatic base cut by mounting holes",
        "a rectangular profile extruded and pierced with four holes",
        "a flat solid with a repeated through-hole feature",
        "a plate-like prism and circular cut openings",
        "an extruded rectangle with corner bores",
        "a prismatic mounting surface with four circular holes",
        "a rectangular material body with through cuts",
        "a flat extrusion followed by a hole operation",
        "a closed rectangular profile, padded and drilled",
        "a plate from prismatic construction with round openings",
        "a rectangular slab containing four through bores",
        "a planar rectangle extruded to thickness and cut with holes",
        "a prismatic plate with a symmetric hole layout",
        "a solid rectangular mounting form with circular cuts",
        "a rectangular extrusion whose major features are through holes",
        "a plate body and four bore features through its thickness",
        "a prismatic mounting part with repeated holes",
        "a flat rectangular solid with four fully penetrating circular openings",
    ], lambda prompt: _case_requirements(prompt, "prismatic", "solid", "not_applicable", plate_dims, ["four through holes"]),
       EvaluationExpectation(status="supported", required_capabilities=["construction.prismatic", "feature.hole"]))

    path_dims = _dimensions(("profile_diameter", "Profile diameter", 4, "overall"), ("path_length", "Path length", 50, "overall"))
    cases += _scenario("swept-path", "supported.swept", [
        f"a profile swept along a path variant {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "swept", "solid", "not_applicable", path_dims, ["sweep circular profile along a polyline path"]),
       EvaluationExpectation(status="supported", required_capabilities=["construction.swept"]))

    loft_dims = _dimensions(("height", "Height", 30, "overall"), ("lower_width", "Lower width", 20, "overall"), ("upper_width", "Upper width", 10, "feature"))
    cases += _scenario("loft-transition", "supported.loft", [
        f"a loft transition between closed profiles using section arrangement {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "composite", "solid", "not_applicable", loft_dims, ["loft transition between profiles"]),
       EvaluationExpectation(status="supported", required_capabilities=["boolean.combine", "construction.lofted"]))

    cases += _scenario("missing-closure", "clarification.topology", [
        f"a hollow cylindrical form with the opening state unspecified case {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "rotational", "hollow", "unknown", hollow_dims),
       EvaluationExpectation(status="supported_with_clarification", gap_codes=["requirement.topology.closure"]))

    thread_dims = _dimensions(("diameter", "Diameter", 12, "overall"), ("length", "Length", 20, "overall"))
    cases += _scenario("thread-approximation", "approximation.thread", [
        f"a cylindrical part with a true threaded hole variant {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "rotational", "solid", "not_applicable", thread_dims, ["threaded hole"]),
       EvaluationExpectation(status="supported_with_approximation", gap_codes=["approximation.nominal_thread_metadata"]))

    assembly_dims = _dimensions(("width", "Width", 50, "overall"))
    cases += _scenario("assembly-boundary", "unsupported.assembly", [
        f"an assembly with component mate constraints and BOM configuration {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "composite", "solid", "not_applicable", assembly_dims, ["assembly mate constraint"]),
       EvaluationExpectation(status="unsupported", gap_codes=["scope.scope.assemblies"]))

    cases += _scenario("organic-boundary", "unsupported.organic", [
        f"an organic sculpted character surface variation {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "composite", "solid", "not_applicable", assembly_dims, ["organic sculpted surface"]),
       EvaluationExpectation(status="unsupported", gap_codes=["scope.surface.organic"]))

    cases += _scenario("helical-boundary", "unsupported.helix", [
        f"a compression spring made with a helical sweep coil arrangement {index}" for index in range(1, 21)
    ], lambda prompt: _case_requirements(prompt, "swept", "solid", "not_applicable", path_dims, ["helical sweep coil"]),
       EvaluationExpectation(status="unsupported", gap_codes=["scope.feature.helical_sweep"]))

    if len(cases) != 200 or len({case.id for case in cases}) != 200:
        raise RuntimeError("Capability corpus must contain exactly 200 uniquely identified cases")
    return cases


def run_capability_evaluation() -> EvaluationReport:
    started = datetime.now(timezone.utc).isoformat()
    start = perf_counter()
    failures: list[EvaluationFailure] = []
    status_counts: Counter[str] = Counter()
    category_totals: Counter[str] = Counter()
    category_passes: Counter[str] = Counter()
    cases = capability_corpus()

    for case in cases:
        verdict = evaluate_capability(requirements=case.requirements)
        status_counts[verdict.status] += 1
        category_totals[case.category] += 1
        errors: list[str] = []
        if verdict.status != case.expectation.status:
            errors.append(f"Expected status {case.expectation.status}, got {verdict.status}")
        missing_capabilities = set(case.expectation.required_capabilities) - set(verdict.required_capabilities)
        if missing_capabilities:
            errors.append(f"Missing required capability evidence: {sorted(missing_capabilities)}")
        actual_gaps = {gap.code for gap in verdict.gaps}
        missing_gaps = set(case.expectation.gap_codes) - actual_gaps
        if missing_gaps:
            errors.append(f"Missing expected gap codes: {sorted(missing_gaps)}")
        if verdict.planning_allowed != (case.expectation.status == "supported"):
            errors.append("Planning-allowed flag disagrees with expected status")
        if errors:
            failures.append(EvaluationFailure(
                case_id=case.id, category=case.category, prompt=case.prompt,
                errors=errors, actual_status=verdict.status,
            ))
        else:
            category_passes[case.category] += 1

    category_results = {
        category: {
            "total": total, "passed": category_passes[category],
            "failed": total - category_passes[category],
            "pass_rate": category_passes[category] / total,
        }
        for category, total in sorted(category_totals.items())
    }
    passed = len(cases) - len(failures)
    return EvaluationReport(
        started_at=started, duration_ms=round((perf_counter() - start) * 1000),
        total=len(cases), passed=passed, failed=len(failures),
        pass_rate=passed / len(cases), status_counts=dict(status_counts),
        category_results=category_results, failures=failures,
    )

