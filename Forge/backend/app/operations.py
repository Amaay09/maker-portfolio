from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from typing import Any

from pydantic import TypeAdapter

from .schemas import (
    AlignFeature, BinaryExpr, BooleanFeature, BoxFeature, ChamferFeature,
    CircularPatternFeature, ConeFeature, CounterboreHoleFeature, CylinderFeature,
    DraftFeature, Expression, ConstrainedSketchFeature, ExtrudeFeature,
    FaceWorkplaneFeature, FilletFeature, HoleFeature, LinearPatternFeature,
    LoftFeature, MirrorFeature, PadFeature, ParameterExpr, PocketFeature,
    RevolveAddFeature, RevolveCutFeature, RevolveFeature, RibFeature, RotateFeature,
    ShellFeature, SketchFeature, SlotCutFeature, SphereFeature, SplitFeature,
    SpotfaceFeature, SweepFeature, TranslateFeature, TypedOperation, WedgeFeature,
)
from .dimensional import serialized_dimension_contract


@dataclass(frozen=True)
class OperationDefinition:
    name: str
    version: str
    model: type
    description: str
    input_rule: str
    result_behavior: str
    example: dict[str, Any]
    category: str = "general"
    capabilities: tuple[str, ...] = ()
    known_limitations: tuple[str, ...] = ()
    diagnostic_codes: tuple[str, ...] = ()
    deterministic_repairs: tuple[str, ...] = ()
    maturity: str = "experimental"
    accepted_input_kinds: tuple[tuple[str, ...], ...] = ()
    variadic_input_kind: str | None = None
    minimum_inputs: int = 0
    maximum_inputs: int | None = 0
    result_kind: str = "solid"

    @property
    def json_schema(self) -> dict[str, Any]:
        return bounded_expression_schema(self.model.model_json_schema())


def _atom_schema() -> dict[str, Any]:
    return {"oneOf": [
        {"type": "number"},
        {"type": "object", "additionalProperties": False, "required": ["kind", "value"],
         "properties": {"kind": {"const": "literal", "type": "string"}, "value": {"type": "number"}}},
        {"type": "object", "additionalProperties": False, "required": ["kind", "parameter"],
         "properties": {"kind": {"const": "parameter", "type": "string"}, "parameter": {"type": "string"}}},
    ]}


def _binary_schema(depth: int) -> dict[str, Any]:
    operand = _atom_schema() if depth <= 1 else {"oneOf": [*_atom_schema()["oneOf"], _binary_schema(depth - 1)]}
    return {
        "type": "object", "additionalProperties": False,
        "required": ["kind", "left", "right"],
        "properties": {
            "kind": {"enum": ["add", "subtract", "multiply", "divide", "minimum", "maximum"], "type": "string"},
            "left": operand, "right": operand,
        },
    }


def bounded_expression_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Remove recursive JSON-schema refs Gemini rejects, while retaining two levels of safe math."""
    result = deepcopy(schema)
    if "BinaryExpr" in result.get("$defs", {}):
        result["$defs"]["BinaryExpr"] = _binary_schema(2)
    return result


def inline_local_refs(schema: dict[str, Any]) -> dict[str, Any]:
    source = deepcopy(schema)
    definitions = source.get("$defs", {})
    def visit(value):
        if isinstance(value, list): return [visit(item) for item in value]
        if not isinstance(value, dict): return value
        if "$ref" in value:
            name = value["$ref"].split("/")[-1]
            if name not in definitions: raise ValueError(f"Undefined local schema reference: {name}")
            return visit(deepcopy(definitions[name]))
        return {key: visit(item) for key, item in value.items() if key not in {"$defs", "discriminator"}}
    return visit(source)


def gemini_scalar_draft_schema() -> dict[str, Any]:
    # Keep provider schemas shallow. Repeating the full recursive expression
    # union (or a nested token object) for every coordinate quickly crosses
    # Gemini's model-specific schema-complexity limit. The local parser accepts
    # only a prefixed, bounded RPN program and converts it to the same typed
    # expression tree before Pydantic validation.
    return {
        "type": "string",
        "description": (
            "Safe scalar program prefixed with 'rpn:'. Space-separated tokens are "
            "numbers, declared parameter ids, or add/subtract/multiply/divide/minimum/maximum. "
            "Examples: rpn:10; rpn:width; rpn:diameter 2 divide. Maximum 20 tokens."
        ),
    }


def simplify_scalars_for_gemini(schema: Any) -> Any:
    if isinstance(schema, list): return [simplify_scalars_for_gemini(item) for item in schema]
    if not isinstance(schema, dict): return schema
    variants = schema.get("anyOf") or schema.get("oneOf")
    if variants and any(item.get("type") == "number" for item in variants if isinstance(item, dict)):
        rendered = str(variants)
        if "ParameterExpr" in rendered or "'parameter'" in rendered or "BinaryExpr" in rendered:
            return gemini_scalar_draft_schema()
    return {key: simplify_scalars_for_gemini(value) for key, value in schema.items()}


def clean_gemini_schema(schema: Any) -> Any:
    if isinstance(schema, list): return [clean_gemini_schema(item) for item in schema]
    if not isinstance(schema, dict): return schema
    # Gemini's current JSON-Schema subset supports title/description,
    # additionalProperties, item bounds, and numeric bounds. Preserve those
    # constraints so the provider is held to the same outer contract as local
    # Pydantic validation. Only unsupported/SDK-specific metadata is removed.
    cleaned = {key: clean_gemini_schema(value) for key, value in schema.items()
               if key not in {"default", "pattern", "discriminator"}}
    if "const" in cleaned:
        cleaned["enum"] = [cleaned.pop("const")]
    # Gemini applies a schema-complexity budget that multiplies nested item
    # complexity by maxItems. Arrays of rich objects are rejected with a bare
    # INVALID_ARGUMENT around 32+ items even though maxItems itself is part of
    # the documented subset. Forge composes in bounded batches, so a provider
    # ceiling of 20 preserves useful capacity while local models retain their
    # larger limits and validate the assembled result.
    if isinstance(cleaned.get("maxItems"), int):
        cleaned["maxItems"] = min(cleaned["maxItems"], 20)
    return cleaned


def _strip_provider_presentation(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_strip_provider_presentation(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return {
        key: _strip_provider_presentation(value)
        for key, value in schema.items() if key not in {"title", "description"}
    }


MODELS = {
    "box": BoxFeature, "cylinder": CylinderFeature, "cone": ConeFeature,
    "wedge": WedgeFeature, "sphere": SphereFeature, "sketch": SketchFeature,
    "constrained_sketch": ConstrainedSketchFeature,
    "face_workplane": FaceWorkplaneFeature,
    "extrude": ExtrudeFeature, "revolve": RevolveFeature,
    "pad": PadFeature, "pocket": PocketFeature,
    "revolve_add": RevolveAddFeature, "revolve_cut": RevolveCutFeature,
    "sweep": SweepFeature,
    "loft": LoftFeature, "shell": ShellFeature, "union": BooleanFeature,
    "subtract": BooleanFeature, "intersect": BooleanFeature,
    "translate": TranslateFeature, "rotate": RotateFeature, "mirror": MirrorFeature,
    "align": AlignFeature, "hole": HoleFeature,
    "counterbore_hole": CounterboreHoleFeature, "spotface": SpotfaceFeature,
    "rib": RibFeature, "draft": DraftFeature, "split": SplitFeature,
    "slot": SlotCutFeature,
    "linear_pattern": LinearPatternFeature, "circular_pattern": CircularPatternFeature,
    "fillet": FilletFeature, "chamfer": ChamferFeature,
}


DESCRIPTIONS = {
    "box": "Create a rectangular solid from width, depth, and height.",
    "cylinder": "Create a round solid from radius and axial height.",
    "cone": "Create a cone or frustum from two radii and height.",
    "wedge": "Create a tapered prismatic solid.",
    "sphere": "Create a spherical solid.",
    "sketch": "Create a closed or multi-loop planar profile.",
    "constrained_sketch": "Solve an explicitly identified point/curve graph with typed geometric and dimensional constraints into planar profiles.",
    "face_workplane": "Create a local sketch workplane from one deterministically referenced planar face.",
    "extrude": "Extrude one sketch into a solid.",
    "revolve": "Revolve one sketch around a planar axis.",
    "pad": "Add a profile to an existing solid with optional symmetric extent and draft.",
    "pocket": "Remove a profile from an existing solid to a blind depth or through all material.",
    "revolve_add": "Revolve a profile and fuse the result with an existing solid.",
    "revolve_cut": "Revolve a profile and remove the result from an existing solid.",
    "sweep": "Sweep one profile along a 3D polyline path.",
    "loft": "Loft through two or more sketch profiles.",
    "shell": "Hollow a solid by removing selected faces.",
    "union": "Fuse two or more solids.",
    "subtract": "Cut the second and later solids from the first.",
    "intersect": "Keep the common volume of two or more solids.",
    "translate": "Move one body by a vector.",
    "rotate": "Rotate one body around an axis.",
    "mirror": "Mirror one body across a principal plane.",
    "align": "Align one body anchor to another input body.",
    "hole": "Cut through, blind, or countersunk round holes in a solid.",
    "counterbore_hole": "Cut a cylindrical hole with a larger flat-bottom counterbore.",
    "spotface": "Machine a shallow flat circular seating face, optionally around a pilot hole.",
    "rib": "Add a straight prismatic rib on a selected planar face.",
    "draft": "Taper a selected planar, cylindrical, or conical face about a neutral plane.",
    "split": "Split a solid by a plane and retain one explicitly selected side.",
    "slot": "Cut a straight rounded slot into a selected face.",
    "linear_pattern": "Repeat a feature body along a direction.",
    "circular_pattern": "Repeat a feature body around an axis.",
    "fillet": "Round selected edges of a solid.",
    "chamfer": "Bevel selected edges of a solid.",
}


CATEGORIES = {
    "box": "primitive", "cylinder": "primitive", "cone": "primitive",
    "wedge": "primitive", "sphere": "primitive", "sketch": "sketch",
    "constrained_sketch": "sketch",
    "face_workplane": "reference_feature",
    "extrude": "profile_feature", "revolve": "profile_feature",
    "pad": "profile_feature", "pocket": "cut_feature",
    "revolve_add": "profile_feature", "revolve_cut": "cut_feature",
    "sweep": "path_feature", "loft": "transition_feature", "shell": "modify_feature",
    "union": "boolean", "subtract": "boolean", "intersect": "boolean",
    "translate": "transform", "rotate": "transform", "mirror": "transform",
    "align": "transform", "hole": "cut_feature",
    "counterbore_hole": "cut_feature", "spotface": "cut_feature",
    "rib": "add_feature", "draft": "modify_feature", "split": "modify_feature",
    "slot": "cut_feature",
    "linear_pattern": "pattern", "circular_pattern": "pattern",
    "fillet": "edge_feature", "chamfer": "edge_feature",
}


CAPABILITIES = {
    "box": ("solid.primitive", "solid.primitive.box"),
    "cylinder": ("solid.primitive", "solid.primitive.cylinder", "construction.rotational"),
    "cone": ("solid.primitive", "solid.primitive.cone", "construction.rotational"),
    "wedge": ("solid.primitive", "solid.primitive.wedge", "construction.prismatic"),
    "sphere": ("solid.primitive", "solid.primitive.sphere", "construction.rotational"),
    "sketch": ("sketch.profile", "construction.profile"),
    "constrained_sketch": ("sketch.profile", "sketch.constraint_graph", "construction.profile"),
    "face_workplane": ("reference.face_workplane", "construction.profile"),
    "extrude": ("feature.extrude", "construction.prismatic"),
    "revolve": ("feature.revolve", "construction.rotational"),
    "pad": ("feature.pad", "construction.prismatic", "reference.face_workplane"),
    "pocket": ("feature.pocket", "boolean.subtract", "reference.face_workplane"),
    "revolve_add": ("feature.revolve_add", "construction.rotational"),
    "revolve_cut": ("feature.revolve_cut", "boolean.subtract", "construction.rotational"),
    "sweep": ("feature.sweep", "construction.swept"),
    "loft": ("feature.loft", "construction.lofted"),
    "shell": ("feature.shell", "construction.hollow"),
    "union": ("boolean.combine", "boolean.union"),
    "subtract": ("boolean.combine", "boolean.subtract", "construction.hollow"),
    "intersect": ("boolean.combine", "boolean.intersect"),
    "translate": ("transform.position",), "rotate": ("transform.rotate",),
    "mirror": ("transform.mirror",), "align": ("transform.align",),
    "hole": ("feature.hole", "feature.thread_metadata"),
    "counterbore_hole": ("feature.counterbore", "feature.hole"),
    "spotface": ("feature.spotface",),
    "rib": ("feature.rib", "construction.prismatic"),
    "draft": ("feature.draft",),
    "split": ("feature.split",),
    "slot": ("feature.slot",), "linear_pattern": ("pattern.linear",),
    "circular_pattern": ("pattern.circular",), "fillet": ("feature.fillet",),
    "chamfer": ("feature.chamfer",),
}


KNOWN_LIMITATIONS = {
    "sketch": ("Constraint solving and degrees-of-freedom reporting are not available in operation 1.0.",),
    "constrained_sketch": (
        "Spline and ellipse constraints are not yet represented.",
        "Tangent line/arc solving uses bounded analytic residuals and requires review near degeneracy.",
    ),
    "sweep": ("Only polyline paths are supported; guide curves and helical paths are unavailable.",),
    "loft": ("Guide curves and explicit section correspondence are unavailable.",),
    "shell": ("Kernel shelling can fail at tight curvature or when wall thickness collapses a face.",),
    "hole": ("Thread data is metadata-only; true helical thread solids are unavailable.",),
    "pad": ("A tapered pad cannot contain nested profile loops in CadQuery 2.5.",),
    "pocket": ("A tapered pocket cannot contain nested profile loops in CadQuery 2.5.",),
    "revolve_add": ("The profile and axis must not intersect in a way that creates self-intersecting material.",),
    "revolve_cut": ("The revolved tool must intersect the base solid.",),
    "rib": ("Operation 1.0 supports straight ribs on planar faces; curved and network ribs are not represented.",),
    "draft": ("Draft depends on OpenCascade face propagation and may fail on tangential or degenerate topology.",),
    "split": ("Operation 1.0 retains one side of a plane and does not return two named result bodies.",),
    "fillet": ("String edge selectors are topology-sensitive in DesignSpec 2.0.",),
    "chamfer": ("String edge selectors are topology-sensitive in DesignSpec 2.0.",),
}


DIAGNOSTIC_CODES = {
    "sketch": ("sketch.open_profile", "sketch.invalid_region"),
    "constrained_sketch": (
        "sketch.under_constrained", "sketch.over_constrained", "sketch.inconsistent",
        "sketch.open_profile", "sketch.self_intersection",
    ),
    "shell": ("kernel.shell_failure", "geometry.wall_collapse"),
    "face_workplane": ("reference.missing", "reference.ambiguous", "workplane.non_planar"),
    "pad": ("profile.invalid", "boolean.disconnected", "kernel.extrude_failure"),
    "pocket": ("profile.invalid", "boolean.no_intersection", "boolean.empty_result"),
    "revolve_add": ("profile.invalid", "boolean.disconnected", "kernel.revolve_failure"),
    "revolve_cut": ("profile.invalid", "boolean.no_intersection", "kernel.revolve_failure"),
    "counterbore_hole": ("geometry.invalid_diameter_order", "boolean.empty_result"),
    "spotface": ("geometry.invalid_diameter_order", "boolean.no_intersection"),
    "rib": ("geometry.zero_length_path", "boolean.disconnected", "kernel.extrude_failure"),
    "draft": ("kernel.draft_failure", "reference.ambiguous"),
    "split": ("geometry.empty_side", "kernel.split_failure"),
    "union": ("boolean.disconnected", "boolean.empty_result"),
    "subtract": ("boolean.no_intersection", "boolean.empty_result"),
    "intersect": ("boolean.empty_result",),
    "sweep": ("kernel.sweep_failure", "path.invalid"),
    "loft": ("kernel.loft_failure", "profile.incompatible"),
    "fillet": ("kernel.fillet_failure", "reference.ambiguous"),
    "chamfer": ("kernel.chamfer_failure", "reference.ambiguous"),
}


DETERMINISTIC_REPAIRS = {
    "shell": ("shell.explicit_inner_subtraction",),
    "pad": ("pad.flip_profile_normal",),
    "pocket": ("pocket.flip_profile_normal",),
    "union": ("restore_missing_dependencies",),
    "subtract": ("restore_missing_dependencies",),
    "intersect": ("restore_missing_dependencies",),
}


REFERENCE_CONTRACTS = {
    "face_workplane": {"face": "typed planar face reference (DesignSpec 3.0)"},
    "shell": {"face_selector": "typed face reference (DesignSpec 3.0)"},
    "hole": {"face": "typed face reference (DesignSpec 3.0)"},
    "counterbore_hole": {"face": "typed planar face reference (DesignSpec 3.0)"},
    "spotface": {"face": "typed planar face reference (DesignSpec 3.0)"},
    "rib": {"face": "typed planar face reference (DesignSpec 3.0)"},
    "draft": {"face": "typed face reference (DesignSpec 3.0)"},
    "slot": {"face": "typed face reference (DesignSpec 3.0)"},
    "fillet": {"selector": "typed edge reference (DesignSpec 3.0)"},
    "chamfer": {"selector": "typed edge reference (DesignSpec 3.0)"},
}


SOLVER_CONTRACTS = {
    "constrained_sketch": {
        "solver": "forge-lm-1.0",
        "constraints": [
            "fix_point", "coincident", "horizontal", "vertical", "parallel",
            "perpendicular", "equal_length", "length", "distance", "angle",
            "radius", "concentric", "equal_radius", "midpoint", "tangent", "symmetric",
        ],
        "diagnostics": [
            "fully_constrained", "under_constrained", "over_constrained", "inconsistent",
            "degrees_of_freedom", "redundant_constraints", "conflicting_constraints",
        ],
        "limits": {"points": 200, "curves": 200, "constraints": 300, "profiles": 50},
    },
}


RESULT_KINDS = {
    "sketch": "profile", "constrained_sketch": "profile",
    "face_workplane": "workplane",
}


def _io_contract(name: str) -> tuple[tuple[tuple[str, ...], ...], str | None, int, int | None]:
    if name in {"box", "cylinder", "cone", "wedge", "sphere"}:
        return (), None, 0, 0
    if name in {"sketch", "constrained_sketch"}:
        return (("workplane",),), None, 0, 1
    if name == "face_workplane":
        return (("solid",),), None, 1, 1
    if name in {"extrude", "revolve", "sweep"}:
        return (("profile",),), None, 1, 1
    if name in {"pad", "pocket", "revolve_add", "revolve_cut"}:
        return (("solid",), ("profile",)), None, 2, 2
    if name == "loft":
        return (), "profile", 2, None
    if name in {"union", "subtract", "intersect"}:
        return (), "solid", 2, None
    if name == "align":
        return (("solid",), ("solid",)), None, 2, 2
    return (("solid",),), None, 1, 1


def _input_rule(name: str) -> str:
    fixed, variadic, minimum, maximum = _io_contract(name)
    if minimum == maximum == 0:
        return "no inputs"
    if minimum == 0 and maximum == 1:
        return "zero inputs for a principal plane, or one earlier workplane feature"
    if variadic:
        return f"{minimum} or more earlier {variadic} feature ids"
    if minimum == maximum == 1:
        return f"exactly one earlier {fixed[0][0]} feature id"
    return "exactly " + str(minimum) + " earlier feature ids: " + ", then ".join(kinds[0] for kinds in fixed)


def _example(name: str) -> dict[str, Any]:
    examples = {
        "box": {"id": "body", "operation": "box", "width": {"kind": "parameter", "parameter": "width"}, "depth": 20, "height": 5, "centered": True},
        "cylinder": {"id": "body", "operation": "cylinder", "radius": {"kind": "divide", "left": {"kind": "parameter", "parameter": "diameter"}, "right": {"kind": "literal", "value": 2}}, "height": {"kind": "parameter", "parameter": "length"}},
        "hole": {"id": "mount_holes", "operation": "hole", "inputs": ["body"], "diameter": 4, "positions": [[-10, 0], [10, 0]], "hole_type": "through"},
        "constrained_sketch": {
            "id": "profile", "operation": "constrained_sketch", "plane": "XY",
            "points": [
                {"id": "p0", "position": [0, 0]}, {"id": "p1", "position": [20, 0]},
                {"id": "p2", "position": [20, 10]}, {"id": "p3", "position": [0, 10]},
            ],
            "curves": [
                {"id": "bottom", "kind": "line", "start": "p0", "end": "p1"},
                {"id": "right", "kind": "line", "start": "p1", "end": "p2"},
                {"id": "top", "kind": "line", "start": "p2", "end": "p3"},
                {"id": "left", "kind": "line", "start": "p3", "end": "p0"},
            ],
            "constraints": [
                {"id": "origin", "kind": "fix_point", "point": "p0", "position": [0, 0]},
                {"id": "bottom_horizontal", "kind": "horizontal", "line": "bottom"},
                {"id": "width", "kind": "length", "line": "bottom", "value": 20},
                {"id": "right_vertical", "kind": "vertical", "line": "right"},
                {"id": "height", "kind": "length", "line": "right", "value": 10},
                {"id": "top_horizontal", "kind": "horizontal", "line": "top"},
                {"id": "left_vertical", "kind": "vertical", "line": "left"},
            ],
            "profiles": [{"id": "outer", "curve_ids": ["bottom", "right", "top", "left"]}],
        },
        "face_workplane": {"id": "top_plane", "operation": "face_workplane", "inputs": ["body"], "face": {"id": "top_face", "kind": "extreme_face", "axis": {"kind": "principal_axis", "axis": "z"}, "side": "max", "surface_type": "planar", "expected_count": 1}},
        "pad": {"id": "boss", "operation": "pad", "inputs": ["body", "boss_profile"], "distance": 5, "direction": "forward"},
        "pocket": {"id": "recess", "operation": "pocket", "inputs": ["body", "recess_profile"], "termination": "blind", "depth": 2},
        "revolve_cut": {"id": "groove", "operation": "revolve_cut", "inputs": ["shaft", "groove_profile"], "angle": 360, "axis_start": [0, 0], "axis_end": [0, 1]},
        "counterbore_hole": {"id": "mount", "operation": "counterbore_hole", "inputs": ["body"], "hole_diameter": 4, "counterbore_diameter": 8, "counterbore_depth": 2, "face": {"id": "mount_face", "kind": "extreme_face", "axis": {"kind": "principal_axis", "axis": "z"}, "side": "max", "surface_type": "planar", "expected_count": 1}},
        "rib": {"id": "web", "operation": "rib", "inputs": ["body"], "face": {"id": "rib_face", "kind": "extreme_face", "axis": {"kind": "principal_axis", "axis": "z"}, "side": "max", "surface_type": "planar", "expected_count": 1}, "start": [-8, 0], "end": [8, 0], "thickness": 2, "height": 6},
    }
    return examples.get(name, {"id": f"{name}_feature", "operation": name, "inputs": ["body"]})


REGISTRY = {
    name: OperationDefinition(
        name, "1.0", model, DESCRIPTIONS[name], _input_rule(name),
        "produces one profile graph" if name in {"sketch", "constrained_sketch"} else "produces one result body",
        _example(name), category=CATEGORIES[name], capabilities=CAPABILITIES[name],
        known_limitations=KNOWN_LIMITATIONS.get(name, ()),
        diagnostic_codes=DIAGNOSTIC_CODES.get(name, ()),
        deterministic_repairs=DETERMINISTIC_REPAIRS.get(name, ()),
        accepted_input_kinds=_io_contract(name)[0],
        variadic_input_kind=_io_contract(name)[1],
        minimum_inputs=_io_contract(name)[2], maximum_inputs=_io_contract(name)[3],
        result_kind=RESULT_KINDS.get(name, "solid"),
    )
    for name, model in MODELS.items()
}


def operation_catalog(names: set[str] | None = None, include_schema: bool = True) -> list[dict[str, Any]]:
    selected = names or set(REGISTRY)
    return [
        {
            "name": definition.name,
            "version": definition.version,
            "description": definition.description,
            "input_rule": definition.input_rule,
            "minimum_inputs": definition.minimum_inputs,
            "maximum_inputs": definition.maximum_inputs,
            "accepted_input_kinds": [list(kinds) for kinds in definition.accepted_input_kinds],
            "variadic_input_kind": definition.variadic_input_kind,
            "result_kind": definition.result_kind,
            "result_behavior": definition.result_behavior,
            "example": definition.example,
            "category": definition.category,
            "capabilities": list(definition.capabilities),
            "known_limitations": list(definition.known_limitations),
            "diagnostic_codes": list(definition.diagnostic_codes),
            "deterministic_repairs": list(definition.deterministic_repairs),
            "maturity": definition.maturity,
            "dimension_contract": serialized_dimension_contract(name),
            "reference_contract": REFERENCE_CONTRACTS.get(name, {}),
            "solver_contract": SOLVER_CONTRACTS.get(name),
            **({"schema": definition.json_schema} if include_schema else {}),
        }
        for name, definition in REGISTRY.items() if name in selected
    ]


def relevant_operations(primitive_hints: set[str], feature_hints: set[str]) -> set[str]:
    selected = primitive_hints | feature_hints
    # Keep provider contracts genuinely narrow. Connective operations are no
    # longer injected wholesale: the decomposer must name the boolean/transform
    # it requires. This prevents a valid feature request from being rejected by
    # Gemini solely because an unrelated union schema made the response contract
    # too complex.
    if selected & {"sketch", "constrained_sketch"} and not selected & {
        "extrude", "revolve", "pad", "pocket", "revolve_add", "revolve_cut", "sweep", "loft",
    }:
        selected.add("extrude")
    if selected & {"pad", "pocket"}:
        selected |= {"face_workplane", "constrained_sketch"}
    if selected & {"revolve_add", "revolve_cut"}:
        selected |= {"constrained_sketch"}
    return selected & set(REGISTRY)


def expression_parameter_refs(value: Any) -> set[str]:
    if isinstance(value, ParameterExpr):
        return {value.parameter}
    if isinstance(value, BinaryExpr):
        return expression_parameter_refs(value.left) | expression_parameter_refs(value.right)
    if isinstance(value, dict):
        if value.get("kind") == "parameter" and isinstance(value.get("parameter"), str):
            return {value["parameter"]}
        return expression_parameter_refs(list(value.values()))
    if isinstance(value, (list, tuple)):
        refs: set[str] = set()
        for item in value:
            refs |= expression_parameter_refs(item)
        return refs
    if hasattr(value, "model_dump"):
        return expression_parameter_refs(list(value.model_dump().values()))
    return set()


def operation_schema(names: set[str]) -> dict[str, Any]:
    """A deliberately narrow schema passed to Gemini for the current batch."""
    schemas = [provider_operation_schema(name) for name in sorted(names)]
    feature_items = schemas[0] if len(schemas) == 1 else {"oneOf": schemas}
    return clean_gemini_schema({
        "type": "object", "additionalProperties": False,
        "required": ["body_id", "features", "result_feature"],
        "properties": {
            "body_id": {"type": "string"},
            # Local FeatureBatch validation still enforces the hard maximum of
            # 40. Omitting maxItems here avoids Gemini multiplying schema
            # complexity by an irrelevant theoretical batch length.
            "features": {"type": "array", "minItems": 1, "items": feature_items},
            "result_feature": {"type": "string"},
        },
    })


def provider_operation_schema(name: str) -> dict[str, Any]:
    """Gemini-compatible exact operation contract.

    Presentation metadata is already included in the prompt catalog. Removing
    duplicate titles/descriptions and making semantic inputs explicitly required
    keeps the response schema below provider complexity limits without relaxing
    the local Pydantic contract.
    """
    definition = REGISTRY[name]
    schema = clean_gemini_schema(simplify_scalars_for_gemini(
        inline_local_refs(definition.json_schema)
    ))
    schema = _strip_provider_presentation(schema)
    properties = schema.get("properties", {})
    properties.pop("operation_version", None)
    required = [item for item in schema.get("required", []) if item != "operation_version"]
    if definition.minimum_inputs == 0 and definition.maximum_inputs == 0:
        properties.pop("inputs", None)
        required = [item for item in required if item != "inputs"]
    elif definition.minimum_inputs > 0 and "inputs" not in required:
        required.append("inputs")
    schema["properties"] = properties
    schema["required"] = required
    return schema


TYPED_OPERATION_ADAPTER = TypeAdapter(TypedOperation)
