from __future__ import annotations

from copy import deepcopy
import re

from .schemas import ClarificationQuestion, EngineeringBrief, RequirementSpec
from .schemas import RequirementDimension


_DIMENSION_ALIASES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("wall_thickness", ("wall thickness", "wall", "wall gauge"), "wall"),
    ("outer_diameter", ("outer diameter", "outside diameter", "od"), "overall"),
    ("inner_diameter", ("inner diameter", "inside diameter", "id"), "feature"),
    ("outer_radius", ("outer radius", "outside radius"), "overall"),
    ("inner_radius", ("inner radius", "inside radius"), "feature"),
    ("hole_diameter", ("hole diameter", "bore diameter", "bore"), "feature"),
    ("slot_width", ("slot width",), "feature"),
    ("slot_length", ("slot length",), "feature"),
    ("thickness", ("thickness", "plate thickness"), "overall"),
    ("diameter", ("diameter",), "overall"),
    ("radius", ("radius",), "overall"),
    ("length", ("length", "long"), "overall"),
    ("width", ("width", "wide"), "overall"),
    ("depth", ("depth", "deep"), "overall"),
    ("height", ("height", "high", "tall"), "overall"),
    ("angle", ("angle",), "feature"),
    ("clearance", ("clearance", "gap"), "interface"),
    ("tolerance", ("tolerance",), "tolerance"),
)

_UNIT_FACTORS = {
    "mm": 1.0, "millimeter": 1.0, "millimeters": 1.0,
    "millimetre": 1.0, "millimetres": 1.0,
    "cm": 10.0, "centimeter": 10.0, "centimeters": 10.0,
    "centimetre": 10.0, "centimetres": 10.0,
    "m": 1000.0, "meter": 1000.0, "meters": 1000.0,
    "metre": 1000.0, "metres": 1000.0,
    "in": 25.4, "inch": 25.4, "inches": 25.4, '"': 25.4,
}


def _millimetres(value: str, unit: str) -> float:
    return float(value) * _UNIT_FACTORS[unit.lower()]


def explicit_dimensions(message: str) -> list[RequirementDimension]:
    """Extract plainly stated measurements without asking Gemini to reproduce them.

    This parser is deliberately conservative: it only accepts a number adjacent
    to a recognized dimensional label and unit, plus conventional 2D/3D size
    triples. Gemini still interprets the part; this layer preserves user facts.
    """
    text = message.lower().replace("×", "x")
    number = r"(-?\d+(?:\.\d+)?)"
    unit = r"(mm|millimeters?|millimetres?|cm|centimeters?|centimetres?|m|meters?|metres?|in|inches?|inch|\")"
    found: dict[str, RequirementDimension] = {}
    occupied: list[tuple[int, int]] = []
    for dimension_id, aliases, role in _DIMENSION_ALIASES:
        aliases_pattern = "|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True))
        tolerance_patterns = (
            rf"\b(?:{aliases_pattern})\b\s*(?:is|of|=|:|should be|at)?\s*{number}\s*(?:{unit})?\s*(?:±|\+/-)\s*{number}\s*{unit}",
            rf"{number}\s*(?:{unit})?\s*(?:±|\+/-)\s*{number}\s*{unit}\s*(?:{aliases_pattern})\b",
        )
        tolerance_match = next((candidate for pattern in tolerance_patterns for candidate in re.finditer(pattern, text)
                                if not any(candidate.start() < end and start < candidate.end()
                                           for start, end in occupied)), None)
        if tolerance_match is not None and dimension_id != "angle":
            groups = tolerance_match.groups()
            if len(groups) == 3:
                nominal_raw, tolerance_raw, final_unit = groups
                nominal_unit = final_unit
            else:
                nominal_raw, optional_unit, tolerance_raw, final_unit = groups
                nominal_unit = optional_unit or final_unit
            found[dimension_id] = RequirementDimension(
                id=dimension_id, label=dimension_id.replace("_", " ").title(),
                value=_millimetres(nominal_raw, nominal_unit),
                tolerance_lower=_millimetres(tolerance_raw, final_unit),
                tolerance_upper=_millimetres(tolerance_raw, final_unit),
                role=role, provenance="user_confirmed",
            )
            occupied.append(tolerance_match.span())
            continue
        patterns = (
            rf"\b(?:{aliases_pattern})\b\s*(?:is|of|=|:|should be|at)?\s*{number}\s*{unit}",
            rf"{number}\s*{unit}\s*(?:{aliases_pattern})\b",
        )
        for pattern in patterns:
            # Specific aliases are ordered before generic ones. Ignore a later
            # generic match ("radius") when it overlaps a fact already captured
            # as "outer radius"; the precise semantic ID is the useful control.
            match = next((candidate for candidate in re.finditer(pattern, text)
                          if not any(candidate.start() < end and start < candidate.end()
                                     for start, end in occupied)), None)
            if match is None:
                continue
            value_group, unit_group = match.groups()[-2:]
            value = _millimetres(value_group, unit_group)
            if dimension_id == "angle":
                continue
            found[dimension_id] = RequirementDimension(
                id=dimension_id, label=dimension_id.replace("_", " ").title(),
                value=value, role=role, provenance="user_confirmed",
            )
            occupied.append(match.span())
            break

    # Conventional W x D x H or two-axis size notation. This is used only when
    # those named axes were not already stated, so explicit labels always win.
    compound = re.search(
        rf"\b(\d+(?:\.\d+)?)\s*[x*]\s*(\d+(?:\.\d+)?)"
        rf"(?:\s*[x*]\s*(\d+(?:\.\d+)?))?\s*{unit}", text,
    )
    if compound:
        first, second, third, compound_unit = compound.groups()
        labels = (("width", "Width", first), ("depth", "Depth", second))
        if third is not None:
            labels += (("height", "Height", third),)
        for dimension_id, label, raw in labels:
            found.setdefault(dimension_id, RequirementDimension(
                id=dimension_id, label=label, value=_millimetres(raw, compound_unit),
                role="overall", provenance="user_confirmed",
            ))
    return list(found.values())


def parameter_updates_from_text(message: str, spec) -> dict[str, float]:
    """Interpret explicit edits to an approved parameter set without an AI call."""
    text = message.lower().strip()
    if re.search(r"\b(create|design|build|generate|new)\b", text):
        return {}
    revision_cue = bool(re.search(r"\b(set|change|update|adjust|modify|increase|decrease|make it)\b", text))
    stated = {item.id: item.value for item in explicit_dimensions(message)}
    updates: dict[str, float] = {}
    for key, parameter in spec.parameters.items():
        canonical = key.lower().replace(" ", "_")
        label = parameter.label.lower()
        aliases = {canonical.replace("_", " "), label}
        semantic = (parameter.semantic_purpose or "").lower().strip()
        if semantic:
            aliases.add(semantic)
        value = next((stated[item] for item in stated if item == canonical), None)
        alias_pattern = "|".join(re.escape(item) for item in sorted(aliases, key=len, reverse=True) if item)
        if not alias_pattern:
            continue
        relative = re.search(
            rf"\b(increase|decrease)\s+(?:the\s+)?(?:{alias_pattern})\s+by\s+"
            rf"(\d+(?:\.\d+)?)\s*(mm|cm|m|in|inch|inches)?", text,
        )
        if relative:
            delta = float(relative.group(2))
            if parameter.unit == "mm":
                delta *= _UNIT_FACTORS.get((relative.group(3) or "mm").lower(), 1.0)
            value = parameter.value + (delta if relative.group(1) == "increase" else -delta)
        direct = re.search(
            rf"(?:\b(?:set|change|update|adjust|modify)\s+(?:the\s+)?)?\b(?:{alias_pattern})\b"
            rf"\s*(?:to|=|is|at|should be)?\s*(\d+(?:\.\d+)?)\s*"
            rf"(mm|cm|m|in|inch|inches|deg|degrees?)?", text,
        )
        if direct and (revision_cue or len(text.split()) <= 8):
            value = float(direct.group(1))
            unit = (direct.group(2) or parameter.unit).lower()
            if parameter.unit == "mm":
                value *= _UNIT_FACTORS.get(unit, 1.0)
        if value is not None:
            updates[key] = value
    return updates


QUESTION_BANK: dict[str, ClarificationQuestion] = {
    "geometry.intent": ClarificationQuestion(
        id="geometry.intent",
        question="What should the finished part be or do?",
        why="A primary geometric intent is required before feature planning.",
        suggested_answer="Describe the finished shape and its function in one sentence.",
    ),
    "geometry.primary_dimensions": ClarificationQuestion(
        id="geometry.primary_dimensions",
        question="Which dimensions fully define the main form?",
        why="At least one user-confirmed overall dimension is required.",
        suggested_answer="Give the applicable radius/diameter, length, width, height, or profile dimensions in mm.",
    ),
    "topology.material_state": ClarificationQuestion(
        id="topology.material_state",
        question="Should the main form be solid or hollow?",
        why="Solid and hollow parts require different deterministic constructions.",
        suggested_answer="Solid, or hollow with a wall thickness.",
    ),
    "topology.wall_thickness": ClarificationQuestion(
        id="topology.wall_thickness",
        question="What wall thickness should the hollow form use?",
        why="Wall thickness is required to construct the inner boundary.",
        suggested_answer="For example, 1.2 mm.",
    ),
    "topology.closure": ClarificationQuestion(
        id="topology.closure",
        question="Should the hollow form be open or completely closed?",
        why="The opening topology changes the final solid.",
        suggested_answer="Closed, or describe which side/face is open.",
    ),
    "geometry.feature_definition": ClarificationQuestion(
        id="geometry.feature_definition",
        question="Which major forms, openings, or transitions make up this composite part?",
        why="A composite part needs its functional regions and relationships defined.",
        suggested_answer="Describe the main body, attached regions, cuts, holes, and how they connect.",
    ),
    "interface.mating_dimensions": ClarificationQuestion(
        id="interface.mating_dimensions",
        question="What mating or interface dimensions must be preserved?",
        why="The request indicates that this part interfaces with another component.",
        suggested_answer="Give hole spacing, shaft/slot size, offsets, and required clearance.",
    ),
    "engineering.loads": ClarificationQuestion(
        id="engineering.loads",
        question="What load or force must influence the geometry?",
        why="The request identifies this as a load-bearing part.",
        suggested_answer="Give the load and direction, or state that no engineering sizing is required.",
    ),
    "engineering.tolerances": ClarificationQuestion(
        id="engineering.tolerances",
        question="Which dimensions require explicit tolerances or clearances?",
        why="The request identifies tolerance-critical geometry.",
        suggested_answer="List the nominal dimension and tolerance/clearance, or state none.",
    ),
}


def normalize_requirements(spec: RequirementSpec) -> RequirementSpec:
    result = spec.model_copy(deep=True)
    if result.topology == "solid":
        result.closure = "not_applicable"
    seen: dict[str, object] = {}
    for dimension in result.dimensions:
        seen[dimension.id] = dimension
    result.dimensions = list(seen.values())
    return result


def enforce_user_evidence(incoming: RequirementSpec, message: str,
                          current: RequirementSpec | None = None) -> RequirementSpec:
    """Prevent the extractor from silently confirming topology the user never stated."""
    result = incoming.model_copy(deep=True)
    text = message.lower()
    explicit = {item.id: item for item in explicit_dimensions(message)}
    dimensions = {item.id: item for item in result.dimensions}
    # Provider extraction sometimes echoes "outer radius" as both
    # outer_radius and radius (or wall_thickness and thickness). The local
    # parser knows which words were actually present, so remove only the
    # unproven generic alias while preserving a separately stated dimension.
    precise_aliases = {
        "wall_thickness": "thickness",
        "outer_radius": "radius",
        "inner_radius": "radius",
        "outer_diameter": "diameter",
        "inner_diameter": "diameter",
        "hole_diameter": "diameter",
    }
    for precise, generic in precise_aliases.items():
        if precise in explicit and generic not in explicit:
            dimensions.pop(generic, None)
    # A local generic parser sees the final words in phrases such as "lower
    # cylinder radius 8 mm". If the requirements agent has already preserved
    # that same value under a more specific semantic ID, keep the specific
    # control and discard the redundant generic alias.
    for generic in ("radius", "diameter", "height", "length", "width", "depth", "thickness", "angle"):
        generic_fact = explicit.get(generic)
        if generic_fact is None:
            continue
        specific = any(
            item.id != generic and item.id.endswith(f"_{generic}")
            and abs(item.value - generic_fact.value) <= 1e-9
            for item in dimensions.values()
        )
        if specific:
            explicit.pop(generic, None)
            dimensions.pop(generic, None)
    dimensions.update(explicit)
    result.dimensions = list(dimensions.values())
    hollow_evidence = any(term in text for term in ("hollow", "shell", "cavity", "thin-walled", "thin walled"))
    solid_evidence = any(term in text for term in ("solid", "filled", "not hollow"))
    if hollow_evidence:
        result.topology = "hollow"
    elif solid_evidence:
        result.topology = "solid"
    elif not current or current.topology == "unknown":
        result.topology = "unknown"

    # Evidence is evaluated against answers only (not the question text). Match
    # the semantic words independently of word order so "open", "open top",
    # and "the top should be open" all confirm the same requirement slot.
    closed_evidence = bool(re.search(r"\b(closed|sealed|enclosed)\b", text)) or "no opening" in text
    open_evidence = (
        bool(re.search(r"\bopen\b", text))
        or "no lid" in text
        or "without a lid" in text
        or "opening" in text
    )
    if result.topology == "solid":
        result.closure = "not_applicable"
    elif open_evidence:
        result.closure = "open"
    elif closed_evidence:
        result.closure = "closed"
    elif not current or current.closure == "unknown":
        result.closure = "unknown"
    return result


def merge_requirements(current: RequirementSpec | None, incoming: RequirementSpec) -> RequirementSpec:
    if current is None:
        return normalize_requirements(incoming)
    result = current.model_copy(deep=True)
    for field in ("design_intent", "source_summary"):
        value = getattr(incoming, field)
        if value:
            setattr(result, field, value)
    for field in ("geometry_class", "topology", "closure"):
        value = getattr(incoming, field)
        if value not in {"unknown", "unspecified"}:
            setattr(result, field, value)
    if incoming.manufacturing_method != "unspecified":
        result.manufacturing_method = incoming.manufacturing_method
    for field in ("mating_required", "mating_dimensions_confirmed", "load_bearing", "loads_confirmed",
                  "tolerance_critical", "tolerances_confirmed"):
        setattr(result, field, getattr(result, field) or getattr(incoming, field))
    dimensions = {item.id: deepcopy(item) for item in result.dimensions}
    for item in incoming.dimensions:
        existing = dimensions.get(item.id)
        if existing and existing.provenance == "user_confirmed" and item.provenance != "user_confirmed":
            continue
        dimensions[item.id] = deepcopy(item)
    result.dimensions = list(dimensions.values())
    for field in ("features", "relationships", "assumptions"):
        values = [*getattr(result, field), *getattr(incoming, field)]
        setattr(result, field, list(dict.fromkeys(value for value in values if value)))
    return normalize_requirements(result)


def missing_requirement_ids(spec: RequirementSpec) -> list[str]:
    missing: list[str] = []
    if not spec.design_intent.strip():
        missing.append("geometry.intent")
    if not spec.dimensions:
        missing.append("geometry.primary_dimensions")
    if spec.topology == "unknown":
        missing.append("topology.material_state")
    if spec.topology == "hollow":
        if not any(item.role == "wall" for item in spec.dimensions):
            missing.append("topology.wall_thickness")
        if spec.closure == "unknown":
            missing.append("topology.closure")
    if spec.geometry_class == "composite" and not spec.features:
        missing.append("geometry.feature_definition")
    if spec.mating_required and not spec.mating_dimensions_confirmed:
        missing.append("interface.mating_dimensions")
    if spec.load_bearing and not spec.loads_confirmed:
        missing.append("engineering.loads")
    if spec.tolerance_critical and not spec.tolerances_confirmed:
        missing.append("engineering.tolerances")
    return missing


def clarification_questions(spec: RequirementSpec) -> list[ClarificationQuestion]:
    return [QUESTION_BANK[requirement_id].model_copy(deep=True) for requirement_id in missing_requirement_ids(spec)]


def engineering_brief(spec: RequirementSpec, reference_ids: list[str] | None = None) -> EngineeringBrief:
    requirements = [
        f"{item.label}: {item.value:g} {item.unit} ({item.role})" for item in spec.dimensions
    ]
    requirements.extend(spec.features)
    requirements.extend(spec.relationships)
    requirements.extend([
        f"Main topology: {spec.topology}",
        f"Closure: {spec.closure}",
        f"Geometry class: {spec.geometry_class}",
    ])
    return EngineeringBrief(
        purpose=spec.design_intent,
        requirements=list(dict.fromkeys(requirements)),
        manufacturing_method=spec.manufacturing_method,
        constraints=[], assumptions=spec.assumptions,
        unresolved_questions=[], reference_ids=reference_ids or [],
        confirmed_dimensions=[item.model_copy(deep=True) for item in spec.dimensions
                              if item.provenance == "user_confirmed"],
    )
