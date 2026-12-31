from __future__ import annotations

from typing import Annotated, Any, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Parameter(BaseModel):
    id: str = ""
    value: float
    label: str
    min: float = 0.1
    max: float = 1000.0
    unit: Literal["mm", "mm2", "mm3", "deg", "count", "ratio"] = "mm"
    quantity_type: Literal["length", "angle", "count", "ratio", "area", "volume"] | None = None
    display_unit: Literal[
        "mm", "cm", "m", "in", "mm2", "cm2", "in2", "mm3", "cm3", "in3",
        "deg", "rad", "count", "ratio", "percent"
    ] | None = None
    tolerance_lower: float | None = Field(default=None, ge=0)
    tolerance_upper: float | None = Field(default=None, ge=0)
    locked: bool = False
    editable: bool = True
    visible: bool = True
    manufacturing_critical: bool = False
    semantic_purpose: str = ""
    provenance: Literal[
        "user_confirmed", "inferred", "reference_supported", "calculated", "imported", "unknown"
    ] = "unknown"

    @model_validator(mode="after")
    def valid_range(self):
        unit_quantities = {
            "mm": "length", "mm2": "area", "mm3": "volume",
            "deg": "angle", "count": "count", "ratio": "ratio",
        }
        inferred = unit_quantities[self.unit]
        if self.quantity_type is None:
            self.quantity_type = inferred
        elif self.quantity_type != inferred:
            raise ValueError(f"{self.label} unit {self.unit} is incompatible with {self.quantity_type}")
        if self.display_unit is None:
            self.display_unit = self.unit
        if self.min > self.max or not self.min <= self.value <= self.max:
            raise ValueError(f"{self.label} must be between {self.min} and {self.max}")
        return self


class Feature(BaseModel):
    """Legacy DesignSpec 1.0 feature. Online planners never produce this shape."""
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    operation: Literal[
        "box", "cylinder", "cone", "wedge", "extrude", "union", "subtract",
        "intersect", "translate", "rotate", "mirror", "hole", "slot",
        "linear_pattern", "circular_pattern", "fillet", "chamfer"
    ]
    inputs: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)


class LiteralExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["literal"] = "literal"
    value: float
    unit: Literal["mm", "mm2", "mm3", "deg", "count", "ratio"] | None = None


class ParameterExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["parameter"] = "parameter"
    parameter: str


class BinaryExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["add", "subtract", "multiply", "divide", "minimum", "maximum"]
    left: "Expression"
    right: "Expression"


Expression = Annotated[Union[LiteralExpr, ParameterExpr, BinaryExpr], Field(discriminator="kind")]
Scalar = float | Expression
Point2 = tuple[Scalar, Scalar]
Point3 = tuple[Scalar, Scalar, Scalar]


class DatumPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["point"] = "point"
    coordinates: Point3 = (0.0, 0.0, 0.0)
    semantic_role: str = "construction point"


class DatumAxis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["axis"] = "axis"
    origin: Point3 = (0.0, 0.0, 0.0)
    direction: Point3 = (0.0, 0.0, 1.0)
    semantic_role: str = "construction axis"


class DatumPlane(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["plane"] = "plane"
    origin: Point3 = (0.0, 0.0, 0.0)
    normal: Point3 = (0.0, 0.0, 1.0)
    x_direction: Point3 = (1.0, 0.0, 0.0)
    semantic_role: str = "construction plane"


class DatumFrame(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["frame"] = "frame"
    origin: Point3 = (0.0, 0.0, 0.0)
    x_direction: Point3 = (1.0, 0.0, 0.0)
    y_direction: Point3 = (0.0, 1.0, 0.0)
    semantic_role: str = "coordinate frame"


DatumEntity = Annotated[
    DatumPoint | DatumAxis | DatumPlane | DatumFrame,
    Field(discriminator="kind"),
]


class PrincipalAxisReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["principal_axis"] = "principal_axis"
    axis: Literal["x", "y", "z"] = "z"


class DatumAxisReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["datum_axis"] = "datum_axis"
    datum_id: str


AxisReference = Annotated[
    PrincipalAxisReference | DatumAxisReference,
    Field(discriminator="kind"),
]


class ExtremeFaceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["extreme_face"] = "extreme_face"
    axis: AxisReference = Field(default_factory=PrincipalAxisReference)
    side: Literal["min", "max"] = "max"
    surface_type: Literal["any", "planar"] = "planar"
    expected_count: int | None = Field(default=1, ge=1, le=100)
    expected_signatures: list[str] = Field(default_factory=list, max_length=100)


class PlanarFaceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["planar_face"] = "planar_face"
    normal: Point3 = (0.0, 0.0, 1.0)
    side: Literal["any", "min", "max"] = "any"
    expected_count: int | None = Field(default=1, ge=1, le=100)
    expected_signatures: list[str] = Field(default_factory=list, max_length=100)


class CylindricalFaceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["cylindrical_face"] = "cylindrical_face"
    axis: AxisReference = Field(default_factory=PrincipalAxisReference)
    radius: Scalar | None = None
    expected_count: int | None = Field(default=1, ge=1, le=100)
    expected_signatures: list[str] = Field(default_factory=list, max_length=100)


FaceReference = Annotated[
    ExtremeFaceReference | PlanarFaceReference | CylindricalFaceReference,
    Field(discriminator="kind"),
]
FaceSelector = str | FaceReference


class AxisParallelEdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["axis_parallel_edges"] = "axis_parallel_edges"
    axis: AxisReference = Field(default_factory=PrincipalAxisReference)
    expected_count: int | None = Field(default=None, ge=1, le=1000)
    expected_signatures: list[str] = Field(default_factory=list, max_length=1000)


class CircularEdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["circular_edges"] = "circular_edges"
    axis: AxisReference = Field(default_factory=PrincipalAxisReference)
    radius: Scalar | None = None
    side: Literal["any", "min", "max"] = "any"
    expected_count: int | None = Field(default=None, ge=1, le=1000)
    expected_signatures: list[str] = Field(default_factory=list, max_length=1000)


EdgeReference = Annotated[
    AxisParallelEdgeReference | CircularEdgeReference,
    Field(discriminator="kind"),
]
EdgeSelector = str | EdgeReference


class RelationshipEntityReference(BaseModel):
    """Stable semantic pointer used by DesignSpec relationship contracts."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["feature", "datum"] = "feature"
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    semantic_role: str = ""


class SemanticRelationshipBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    subject: RelationshipEntityReference
    target: RelationshipEntityReference
    severity: Literal["required", "desired"] = "required"
    provenance: Literal[
        "user_confirmed", "inferred", "reference_supported", "calculated", "unknown"
    ] = "unknown"
    description: str = ""
    implementation_features: list[str] = Field(default_factory=list, max_length=20)
    tolerance: Scalar = 0.001


class AlignedRelationship(SemanticRelationshipBase):
    kind: Literal["aligned"] = "aligned"
    axis: Literal["x", "y", "z"]
    subject_anchor: Literal["min", "center", "max"] = "center"
    target_anchor: Literal["min", "center", "max"] = "center"
    offset: Scalar = 0.0


class FlushRelationship(SemanticRelationshipBase):
    kind: Literal["flush"] = "flush"
    axis: Literal["x", "y", "z"]
    subject_anchor: Literal["min", "max"] = "min"
    target_anchor: Literal["min", "max"] = "max"
    offset: Scalar = 0.0


class OffsetRelationship(SemanticRelationshipBase):
    kind: Literal["offset"] = "offset"
    axis: Literal["x", "y", "z"]
    subject_anchor: Literal["min", "center", "max"] = "center"
    target_anchor: Literal["min", "center", "max"] = "center"
    offset: Scalar


class CoaxialRelationship(SemanticRelationshipBase):
    kind: Literal["coaxial"] = "coaxial"
    axis: Literal["x", "y", "z"] = "z"


class ConcentricRelationship(SemanticRelationshipBase):
    kind: Literal["concentric"] = "concentric"


class SymmetricRelationship(SemanticRelationshipBase):
    kind: Literal["symmetric"] = "symmetric"
    axes: list[Literal["x", "y", "z"]] = Field(min_length=1, max_length=3)


class NestedRelationship(SemanticRelationshipBase):
    kind: Literal["nested"] = "nested"
    clearance: Scalar = 0.0


class ConnectedRelationship(SemanticRelationshipBase):
    kind: Literal["connected"] = "connected"


SemanticRelationship = Annotated[
    AlignedRelationship | FlushRelationship | OffsetRelationship |
    CoaxialRelationship | ConcentricRelationship | SymmetricRelationship |
    NestedRelationship | ConnectedRelationship,
    Field(discriminator="kind"),
]


class MatingInterfaceContract(BaseModel):
    """A measurable contract between this part and an external mating part.

    Forge never invents ISO fit classes from a name alone. Exact nominal sizes,
    tolerances, and acceptable clearance ranges remain explicit expressions.
    """
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal[
        "shaft", "bore", "fastener_hole", "mounting_face", "slot",
        "cable_passage", "seal", "snap", "hinge", "custom",
    ]
    target_feature: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    measurement_parameter: str | None = None
    mating_role: Literal["external", "internal", "planar"]
    fit_requirement: Literal["unspecified", "clearance", "transition", "interference"] = "unspecified"
    counterpart_nominal: Scalar | None = None
    counterpart_tolerance_lower: Scalar = 0.0
    counterpart_tolerance_upper: Scalar = 0.0
    required_clearance_min: Scalar | None = None
    required_clearance_max: Scalar | None = None
    severity: Literal["required", "desired"] = "required"
    provenance: Literal[
        "user_confirmed", "inferred", "reference_supported", "calculated", "unknown"
    ] = "unknown"
    description: str = ""
    requirement_ids: list[str] = Field(default_factory=list, max_length=100)


class ManufacturingRule(BaseModel):
    """A deterministic rule over one named design parameter."""
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal[
        "minimum_parameter", "maximum_parameter", "parameter_range", "critical_tolerance",
        "minimum_wall_thickness", "minimum_hole_diameter", "minimum_feature_size",
        "maximum_hole_depth_ratio", "build_envelope",
    ]
    parameter_id: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    secondary_parameter_id: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    minimum: Scalar | None = None
    maximum: Scalar | None = None
    maximum_x: Scalar | None = None
    maximum_y: Scalar | None = None
    maximum_z: Scalar | None = None
    severity: Literal["required", "advisory"] = "advisory"
    source: Literal["user_confirmed", "machine_profile", "process_profile", "project_policy"]
    description: str
    requirement_ids: list[str] = Field(default_factory=list, max_length=100)


class ManufacturingProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    process: Literal[
        "3d_printing", "cnc_milling", "cnc_turning", "injection_molding",
        "laser_cutting", "unspecified", "custom",
    ] = "unspecified"
    process_name: str = "Unspecified"
    configuration_status: Literal["unconfigured", "configured"] = "unconfigured"
    profile_id: str | None = None
    rules: list[ManufacturingRule] = Field(default_factory=list, max_length=100)
    disclaimer: str = (
        "Advisory geometry checks only; machine, material, process, and safety validation remain the user's responsibility."
    )


class SemanticRequirementNode(BaseModel):
    """One user/brief fact that must remain traceable through planning."""
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal[
        "purpose", "dimension", "geometry", "topology", "relationship",
        "feature", "interface", "constraint", "manufacturing", "assumption",
    ]
    statement: str
    severity: Literal["required", "desired", "advisory"] = "required"
    provenance: Literal[
        "user_confirmed", "inferred", "reference_supported", "calculated", "unknown"
    ] = "unknown"
    source: Literal["brief", "confirmed_dimension", "constraint", "assumption", "requirements"]
    source_id: str = ""
    locked: bool = False
    expected_value: float | None = None
    unit: Literal["mm", "deg", "count"] | None = None


class RequirementEvidence(BaseModel):
    """A replayable pointer showing where one semantic requirement is realized."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal[
        "parameter", "feature", "relationship", "validation_rule",
        "design_field", "assumption", "capability", "interface", "manufacturing_rule",
    ]
    target_id: str
    verification: Literal["exact", "kernel", "target_valid", "declaration", "assumption"]
    detail: str
    source: Literal["deterministic", "planner_mapping", "user_approved"] = "deterministic"


class RequirementCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    status: Literal["verified", "implemented", "declared", "assumed", "missing", "unsupported"]
    evidence: list[RequirementEvidence] = Field(default_factory=list, max_length=50)
    diagnostic: str = ""


class RequirementGraph(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    nodes: list[SemanticRequirementNode] = Field(default_factory=list, max_length=300)
    coverage: list[RequirementCoverage] = Field(default_factory=list, max_length=300)
    status: Literal["seeded", "complete", "incomplete"] = "seeded"
    required_total: int = Field(default=0, ge=0)
    required_covered: int = Field(default=0, ge=0)
    fully_verified: bool = False
    gaps: list[str] = Field(default_factory=list, max_length=300)
    fingerprint: str = ""


class TypedFeature(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    inputs: list[str] = Field(default_factory=list)
    operation_version: Literal["1.0"] = "1.0"


class BoxFeature(TypedFeature):
    operation: Literal["box"]
    width: Scalar
    depth: Scalar
    height: Scalar
    centered: bool = True


class CylinderFeature(TypedFeature):
    operation: Literal["cylinder"]
    radius: Scalar
    height: Scalar
    centered: bool = False


class ConeFeature(TypedFeature):
    operation: Literal["cone"]
    radius1: Scalar
    radius2: Scalar
    height: Scalar


class WedgeFeature(TypedFeature):
    operation: Literal["wedge"]
    width: Scalar
    depth: Scalar
    height: Scalar
    top_height: Scalar = 0


class SphereFeature(TypedFeature):
    operation: Literal["sphere"]
    radius: Scalar


class LineElement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["line"]
    to: Point2


class ArcElement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["arc"]
    through: Point2
    to: Point2


class CircleElement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["circle"]
    center: Point2 = (0.0, 0.0)
    radius: Scalar


class RectangleElement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["rectangle"]
    width: Scalar
    height: Scalar
    center: Point2 = (0.0, 0.0)


class PolygonElement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["polygon"]
    points: list[Point2] = Field(min_length=3, max_length=100)


class SlotElement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["slot"]
    length: Scalar
    width: Scalar
    angle: Scalar = 0


SketchElement = Annotated[LineElement | ArcElement | CircleElement | RectangleElement | PolygonElement | SlotElement, Field(discriminator="kind")]


class SketchFeature(TypedFeature):
    operation: Literal["sketch"]
    plane: Literal["XY", "XZ", "YZ"] = "XY"
    origin: Point3 = (0.0, 0.0, 0.0)
    elements: list[SketchElement] = Field(min_length=1, max_length=100)


class SketchPointNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    position: Point2


class SketchLineNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["line"] = "line"
    start: str
    end: str
    construction: bool = False


class SketchCircleNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["circle"] = "circle"
    center: str
    radius: Scalar
    radius_mode: Literal["fixed", "free"] = "fixed"
    construction: bool = False


class SketchArcNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal["arc"] = "arc"
    center: str
    start: str
    end: str
    clockwise: bool = False
    construction: bool = False


SketchCurveNode = Annotated[
    SketchLineNode | SketchCircleNode | SketchArcNode,
    Field(discriminator="kind"),
]


class SketchProfileLoop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    curve_ids: list[str] = Field(min_length=1, max_length=200)
    role: Literal["outer", "hole", "construction"] = "outer"


class FixPointConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["fix_point"] = "fix_point"
    point: str
    position: Point2 | None = None


class CoincidentConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["coincident"] = "coincident"
    point1: str
    point2: str


class HorizontalConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["horizontal"] = "horizontal"
    line: str


class VerticalConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["vertical"] = "vertical"
    line: str


class ParallelConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["parallel"] = "parallel"
    line1: str
    line2: str


class PerpendicularConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["perpendicular"] = "perpendicular"
    line1: str
    line2: str


class EqualLengthConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["equal_length"] = "equal_length"
    line1: str
    line2: str


class LengthConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["length"] = "length"
    line: str
    value: Scalar


class DistanceConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["distance"] = "distance"
    point1: str
    point2: str
    value: Scalar


class AngleConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["angle"] = "angle"
    line1: str
    line2: str
    value: Scalar


class RadiusConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["radius"] = "radius"
    curve: str
    value: Scalar


class ConcentricConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["concentric"] = "concentric"
    curve1: str
    curve2: str


class EqualRadiusConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["equal_radius"] = "equal_radius"
    curve1: str
    curve2: str


class MidpointConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["midpoint"] = "midpoint"
    point: str
    line: str


class TangentConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["tangent"] = "tangent"
    curve1: str
    curve2: str
    mode: Literal["external", "internal"] = "external"


class SymmetricConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["symmetric"] = "symmetric"
    point1: str
    point2: str
    axis_line: str


SketchConstraint = Annotated[
    FixPointConstraint | CoincidentConstraint | HorizontalConstraint | VerticalConstraint |
    ParallelConstraint | PerpendicularConstraint | EqualLengthConstraint | LengthConstraint |
    DistanceConstraint | AngleConstraint | RadiusConstraint | ConcentricConstraint |
    EqualRadiusConstraint | MidpointConstraint | TangentConstraint | SymmetricConstraint,
    Field(discriminator="kind"),
]


class ConstrainedSketchFeature(TypedFeature):
    operation: Literal["constrained_sketch"]
    plane: Literal["XY", "XZ", "YZ"] = "XY"
    origin: Point3 = (0.0, 0.0, 0.0)
    points: list[SketchPointNode] = Field(min_length=1, max_length=200)
    curves: list[SketchCurveNode] = Field(min_length=1, max_length=200)
    constraints: list[SketchConstraint] = Field(default_factory=list, max_length=300)
    profiles: list[SketchProfileLoop] = Field(min_length=1, max_length=50)
    solve_policy: Literal["fully_constrained", "allow_redundant", "allow_underconstrained"] = "fully_constrained"
    solver_tolerance: float = Field(default=1e-7, gt=0, le=1e-3)


class FaceWorkplaneFeature(TypedFeature):
    """Create a stable local sketch frame on a selected planar face."""
    operation: Literal["face_workplane"]
    face: FaceSelector
    offset: Scalar = 0
    rotation: Scalar = 0


class ExtrudeFeature(TypedFeature):
    operation: Literal["extrude"]
    distance: Scalar
    both: bool = False


class RevolveFeature(TypedFeature):
    operation: Literal["revolve"]
    angle: Scalar = 360
    axis_start: Point2 = (0.0, 0.0)
    axis_end: Point2 = (0.0, 1.0)


class PadFeature(TypedFeature):
    """Add a profile to an existing solid along the profile normal."""
    operation: Literal["pad"]
    distance: Scalar
    direction: Literal["forward", "reverse"] = "forward"
    both: bool = False
    draft_angle: Scalar = 0


class PocketFeature(TypedFeature):
    """Remove a profile from an existing solid with explicit termination."""
    operation: Literal["pocket"]
    termination: Literal["blind", "through_all"] = "blind"
    depth: Scalar | None = None
    direction: Literal["inward", "outward"] = "inward"
    both: bool = False
    draft_angle: Scalar = 0

    @model_validator(mode="after")
    def blind_requires_depth(self):
        if self.termination == "blind" and self.depth is None:
            raise ValueError("A blind pocket requires depth")
        return self


class RevolveAddFeature(TypedFeature):
    operation: Literal["revolve_add"]
    angle: Scalar = 360
    axis_start: Point2 = (0.0, 0.0)
    axis_end: Point2 = (0.0, 1.0)


class RevolveCutFeature(TypedFeature):
    operation: Literal["revolve_cut"]
    angle: Scalar = 360
    axis_start: Point2 = (0.0, 0.0)
    axis_end: Point2 = (0.0, 1.0)


class SweepFeature(TypedFeature):
    operation: Literal["sweep"]
    path: list[Point3] = Field(min_length=2, max_length=100)
    transition: Literal["transformed", "round", "right"] = "transformed"


class LoftFeature(TypedFeature):
    operation: Literal["loft"]
    ruled: bool = False


class ShellFeature(TypedFeature):
    operation: Literal["shell"]
    thickness: Scalar
    face_selector: FaceSelector = ">Z"


class BooleanFeature(TypedFeature):
    operation: Literal["union", "subtract", "intersect"]


class TranslateFeature(TypedFeature):
    operation: Literal["translate"]
    vector: Point3


class RotateFeature(TypedFeature):
    operation: Literal["rotate"]
    axis_start: Point3 = (0.0, 0.0, 0.0)
    axis_end: Point3 = (0.0, 0.0, 1.0)
    angle: Scalar


class MirrorFeature(TypedFeature):
    operation: Literal["mirror"]
    plane: Literal["XY", "XZ", "YZ"] = "YZ"


class AlignFeature(TypedFeature):
    operation: Literal["align"]
    source_anchor: Literal["min", "center", "max"] = "center"
    target_anchor: Literal["min", "center", "max"] = "center"
    axis: Literal["x", "y", "z"]


class HoleFeature(TypedFeature):
    operation: Literal["hole"]
    diameter: Scalar
    positions: list[Point2] = Field(default_factory=lambda: [(0.0, 0.0)], max_length=100)
    face: FaceSelector = ">Z"
    depth: Scalar | None = None
    hole_type: Literal["through", "blind", "countersunk"] = "through"
    countersink_diameter: Scalar | None = None
    countersink_angle: Scalar = 82
    thread: dict[str, str | float] | None = None


class CounterboreHoleFeature(TypedFeature):
    operation: Literal["counterbore_hole"]
    hole_diameter: Scalar
    counterbore_diameter: Scalar
    counterbore_depth: Scalar
    positions: list[Point2] = Field(default_factory=lambda: [(0.0, 0.0)], max_length=100)
    face: FaceSelector
    hole_depth: Scalar | None = None
    thread: dict[str, str | float] | None = None


class SpotfaceFeature(TypedFeature):
    operation: Literal["spotface"]
    diameter: Scalar
    depth: Scalar
    positions: list[Point2] = Field(default_factory=lambda: [(0.0, 0.0)], max_length=100)
    face: FaceSelector
    pilot_diameter: Scalar | None = None
    pilot_depth: Scalar | None = None


class RibFeature(TypedFeature):
    """Add one straight prismatic rib in local face coordinates."""
    operation: Literal["rib"]
    face: FaceSelector
    start: Point2
    end: Point2
    thickness: Scalar
    height: Scalar
    draft_angle: Scalar = 0


class DraftFeature(TypedFeature):
    """Taper one selected planar/cylindrical/conical face about a neutral plane."""
    operation: Literal["draft"]
    face: FaceSelector
    pull_direction: Point3 = (0.0, 0.0, 1.0)
    angle: Scalar
    neutral_plane_origin: Point3 = (0.0, 0.0, 0.0)
    neutral_plane_normal: Point3 = (0.0, 0.0, 1.0)


class SplitFeature(TypedFeature):
    operation: Literal["split"]
    plane_origin: Point3 = (0.0, 0.0, 0.0)
    plane_normal: Point3 = (0.0, 0.0, 1.0)
    keep: Literal["positive", "negative"] = "positive"


class SlotCutFeature(TypedFeature):
    operation: Literal["slot"]
    length: Scalar
    width: Scalar
    angle: Scalar = 0
    face: FaceSelector = ">Z"
    depth: Scalar | None = None


class LinearPatternFeature(TypedFeature):
    operation: Literal["linear_pattern"]
    direction: Point3 = (1.0, 0.0, 0.0)
    spacing: Scalar
    count: int = Field(ge=1, le=100)


class CircularPatternFeature(TypedFeature):
    operation: Literal["circular_pattern"]
    axis_start: Point3 = (0.0, 0.0, 0.0)
    axis_end: Point3 = (0.0, 0.0, 1.0)
    count: int = Field(ge=1, le=100)
    angle: Scalar = 360


class FilletFeature(TypedFeature):
    operation: Literal["fillet"]
    radius: Scalar
    selector: EdgeSelector = "|Z"


class ChamferFeature(TypedFeature):
    operation: Literal["chamfer"]
    length: Scalar
    selector: EdgeSelector = "|Z"


TypedOperation = Annotated[
    BoxFeature | CylinderFeature | ConeFeature | WedgeFeature | SphereFeature | SketchFeature | ConstrainedSketchFeature |
    FaceWorkplaneFeature | ExtrudeFeature | RevolveFeature | PadFeature | PocketFeature |
    RevolveAddFeature | RevolveCutFeature | SweepFeature | LoftFeature | ShellFeature | BooleanFeature |
    TranslateFeature | RotateFeature | MirrorFeature | AlignFeature | HoleFeature | CounterboreHoleFeature |
    SpotfaceFeature | RibFeature | DraftFeature | SplitFeature | SlotCutFeature |
    LinearPatternFeature | CircularPatternFeature | FilletFeature | ChamferFeature,
    Field(discriminator="operation"),
]


class DesignSpec(BaseModel):
    schema_version: Literal["1.0", "2.0", "3.0"] = "1.0"
    revision: int = 1
    name: str = "Untitled design"
    purpose: str = ""
    units: Literal["mm"] = "mm"
    parameters: dict[str, Parameter] = Field(default_factory=dict)
    datums: list[DatumEntity] = Field(default_factory=list, max_length=200)
    features: list[Feature | TypedOperation] = Field(default_factory=list, max_length=100)
    relationships: list[SemanticRelationship] = Field(default_factory=list, max_length=100)
    interfaces: list[MatingInterfaceContract] = Field(default_factory=list, max_length=100)
    manufacturing_profile: ManufacturingProfile | None = None
    requirement_graph: RequirementGraph | None = None
    result_feature: str = ""
    manufacturing_intent: str = "unspecified"
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def version_matches_features(self):
        if self.schema_version in {"2.0", "3.0"} and any(isinstance(feature, Feature) for feature in self.features):
            raise ValueError(f"DesignSpec {self.schema_version} requires typed feature operations")
        return self


class IntentDimension(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    value: float | None = None
    unit: Literal["mm", "deg", "count"] = "mm"
    tolerance_lower: float | None = Field(default=None, ge=0)
    tolerance_upper: float | None = Field(default=None, ge=0)
    purpose: str = ""
    provenance: Literal["user_confirmed", "inferred", "reference_supported", "unknown"] = "unknown"
    requirement_ids: list[str] = Field(default_factory=list, max_length=100)


class IntentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    description: str
    semantic_role: Literal["primary", "additive", "subtractive", "construction"] = "primary"
    primitive_hints: list[Literal["box", "cylinder", "cone", "wedge", "sphere", "sketch", "constrained_sketch", "face_workplane", "extrude", "revolve", "sweep", "loft", "shell"]] = Field(default_factory=list)
    feature_hints: list[Literal["pad", "pocket", "revolve_add", "revolve_cut", "union", "subtract", "intersect", "translate", "rotate", "mirror", "align", "hole", "counterbore_hole", "spotface", "rib", "draft", "split", "slot", "linear_pattern", "circular_pattern", "fillet", "chamfer"]] = Field(default_factory=list)
    requirement_ids: list[str] = Field(default_factory=list, max_length=100)


class IntentRelationship(BaseModel):
    """Compact provider-facing relationship fact, compiled locally into a strict contract."""
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal[
        "aligned", "flush", "offset", "coaxial", "concentric", "symmetric",
        "nested", "connected", "parallel", "perpendicular", "tangent", "patterned", "custom",
    ]
    subject: str
    target: str
    axis: Literal["x", "y", "z", "auto"] = "auto"
    subject_anchor: Literal["min", "center", "max", "auto"] = "auto"
    target_anchor: Literal["min", "center", "max", "auto"] = "auto"
    offset: float | str = 0.0
    clearance: float | str = 0.0
    required: bool = True
    provenance: Literal["user_confirmed", "inferred", "reference_supported", "unknown"] = "unknown"
    description: str = ""
    requirement_ids: list[str] = Field(default_factory=list, max_length=100)


class IntentInterface(BaseModel):
    """Provider-facing mating fact compiled into MatingInterfaceContract locally."""
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    kind: Literal[
        "shaft", "bore", "fastener_hole", "mounting_face", "slot",
        "cable_passage", "seal", "snap", "hinge", "custom",
    ]
    body_id: str
    measurement_parameter: str = ""
    mating_role: Literal["external", "internal", "planar"]
    fit_requirement: Literal["unspecified", "clearance", "transition", "interference"] = "unspecified"
    counterpart_nominal: float | str | None = None
    counterpart_tolerance_lower: float | str = 0.0
    counterpart_tolerance_upper: float | str = 0.0
    required_clearance_min: float | str | None = None
    required_clearance_max: float | str | None = None
    required: bool = True
    provenance: Literal["user_confirmed", "inferred", "reference_supported", "unknown"] = "unknown"
    description: str = ""
    requirement_ids: list[str] = Field(default_factory=list, max_length=100)


class PartIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    purpose: str
    bodies: list[IntentBody] = Field(min_length=1, max_length=12)
    dimensions: list[IntentDimension] = Field(default_factory=list, max_length=100)
    # Strings remain readable for saved 1.4 diagnostics and test fixtures. New
    # provider output is always the structured IntentRelationship form.
    relationships: list[IntentRelationship | str] = Field(default_factory=list, max_length=100)
    interfaces: list[IntentInterface] = Field(default_factory=list, max_length=100)
    coordinate_convention: str = "Z is up; origin is centered on the primary body base"
    manufacturing_intent: str = "3D printing"
    assumptions: list[str] = Field(default_factory=list)
    unresolved_questions: list["ClarificationQuestion"] = Field(default_factory=list)


class FeatureBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body_id: str
    features: list[TypedOperation] = Field(min_length=1, max_length=40)
    result_feature: str
    expected_body_count: int = Field(default=1, ge=1, le=20)
    expected_bounds: tuple[float, float, float] | None = None
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ClarificationQuestion(BaseModel):
    id: str
    question: str
    why: str = "Required to define the geometry"
    suggested_answer: str | None = None


class RequirementDimension(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    value: float
    unit: Literal["mm", "deg", "count"] = "mm"
    tolerance_lower: float | None = Field(default=None, ge=0)
    tolerance_upper: float | None = Field(default=None, ge=0)
    role: Literal["overall", "wall", "feature", "interface", "tolerance"] = "overall"
    provenance: Literal["user_confirmed", "inferred", "reference_supported", "unknown"] = "unknown"


class RequirementSpec(BaseModel):
    """Deterministic requirements state; Gemini extracts facts but never asks questions."""
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"] = "1.0"
    design_intent: str = ""
    geometry_class: Literal["primitive", "prismatic", "rotational", "profile", "swept", "composite", "unknown"] = "unknown"
    topology: Literal["solid", "hollow", "unknown"] = "unknown"
    closure: Literal["open", "closed", "not_applicable", "unknown"] = "unknown"
    dimensions: list[RequirementDimension] = Field(default_factory=list, max_length=100)
    features: list[str] = Field(default_factory=list, max_length=100)
    relationships: list[str] = Field(default_factory=list, max_length=100)
    manufacturing_method: str = "unspecified"
    mating_required: bool = False
    mating_dimensions_confirmed: bool = False
    load_bearing: bool = False
    loads_confirmed: bool = False
    tolerance_critical: bool = False
    tolerances_confirmed: bool = False
    assumptions: list[str] = Field(default_factory=list)
    source_summary: str = ""


class RequirementsResult(BaseModel):
    kind: Literal["requirements"]
    requirements: RequirementSpec


class ClarificationResult(BaseModel):
    kind: Literal["clarification"]
    questions: list[ClarificationQuestion] = Field(min_length=1, max_length=6)


class SpecificationResult(BaseModel):
    kind: Literal["specification"]
    spec: DesignSpec


class RevisionPatch(BaseModel):
    kind: Literal["revision"]
    parameter_updates: dict[str, float] = Field(default_factory=dict)
    replacement_spec: DesignSpec | None = None
    summary: str


class UnsupportedResult(BaseModel):
    kind: Literal["unsupported"]
    reason: str
    suggestion: str


class ChatResult(BaseModel):
    kind: Literal["chat"]
    answer: str


class EngineeringBrief(BaseModel):
    id: str = ""
    purpose: str
    requirements: list[str] = Field(default_factory=list)
    manufacturing_method: str = "3D printing"
    constraints: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unresolved_questions: list[ClarificationQuestion] = Field(default_factory=list)
    reference_ids: list[str] = Field(default_factory=list)
    confirmed_dimensions: list[RequirementDimension] = Field(default_factory=list)


class CapabilityGap(BaseModel):
    """A deterministic reason a request cannot advance as currently stated."""
    model_config = ConfigDict(extra="forbid")
    code: str
    category: Literal["missing_requirement", "missing_capability", "approximation", "scope_boundary", "risk"]
    message: str
    capability: str | None = None
    requirement_id: str | None = None
    suggested_action: str


class CapabilityOperationEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str
    version: str
    capabilities: list[str] = Field(default_factory=list)
    maturity: Literal["experimental", "measured", "promoted"] = "experimental"
    evaluation_cases: int = 0
    pass_rate: float | None = Field(default=None, ge=0, le=1)
    known_limitations: list[str] = Field(default_factory=list)


class CapabilityVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manifest_version: Literal["1.0", "1.1"] = "1.1"
    status: Literal[
        "supported", "supported_with_clarification",
        "supported_with_approximation", "unsupported",
    ]
    summary: str
    required_capabilities: list[str] = Field(default_factory=list)
    required_operations: list[str] = Field(default_factory=list)
    available_operations: list[str] = Field(default_factory=list)
    gaps: list[CapabilityGap] = Field(default_factory=list)
    evidence: list[CapabilityOperationEvidence] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    confidence_basis: Literal["empirical", "rules_only", "unmeasured"] = "unmeasured"
    planning_allowed: bool = False


class CapabilityVerdictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirements: RequirementSpec | None = None
    brief: EngineeringBrief | None = None
    approved_approximations: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def has_input(self):
        if self.requirements is None and self.brief is None:
            raise ValueError("Either requirements or brief is required")
        return self


class BriefResult(BaseModel):
    kind: Literal["brief"]
    brief: EngineeringBrief


class PlanCandidate(BaseModel):
    id: str = ""
    status: Literal["pending", "approved", "cancelled", "failed"] = "pending"
    confidence: float = Field(default=0.75, ge=0, le=1)
    brief: EngineeringBrief
    spec: DesignSpec
    reference_ids: list[str] = Field(default_factory=list)
    validation_notes: list[str] = Field(default_factory=list)


class StrategyScore(BaseModel):
    """Deterministic evidence used to rank one construction strategy."""
    model_config = ConfigDict(extra="forbid")
    total: float = Field(ge=0, le=1)
    preflight: float = Field(ge=0, le=1)
    semantic_preservation: float = Field(ge=0, le=1)
    operation_reliability: float = Field(ge=0, le=1)
    editability: float = Field(ge=0, le=1)
    simplicity: float = Field(ge=0, le=1)
    repair_penalty: float = Field(ge=0, le=1)


class ConstructionStrategy(BaseModel):
    """A bounded, replayable alternative for the same confirmed engineering intent."""
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    description: str
    source: Literal["planner", "deterministic_equivalent", "repair"] = "planner"
    spec: DesignSpec
    transformations: list[str] = Field(default_factory=list)
    preserved_invariants: list[str] = Field(default_factory=list)
    review_required: bool = False


class StrategyEvaluation(BaseModel):
    """Preflight and ranking evidence persisted with a planning run."""
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    description: str
    source: Literal["planner", "deterministic_equivalent", "repair"]
    status: Literal["valid", "invalid"]
    selected: bool = False
    transformations: list[str] = Field(default_factory=list)
    preserved_invariants: list[str] = Field(default_factory=list)
    review_required: bool = False
    score: StrategyScore
    feature_count: int
    operations: list[str] = Field(default_factory=list)
    preflight: dict[str, Any] | None = None
    diagnostic: str | None = None
    repair_history: list[dict[str, Any]] = Field(default_factory=list)


class PlanCreate(BaseModel):
    brief: EngineeringBrief


class PlanRevisionIn(BaseModel):
    feedback: str = Field(min_length=1, max_length=4000)


AIResult = Annotated[
    ChatResult | BriefResult | ClarificationResult | RequirementsResult | SpecificationResult | RevisionPatch | UnsupportedResult,
    Field(discriminator="kind"),
]


class ProjectCreate(BaseModel):
    name: str = "New CAD Project"


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class AnswersIn(BaseModel):
    answers: dict[str, str]


class ParametersPatch(BaseModel):
    values: dict[str, float]


class ProjectOut(BaseModel):
    id: str
    name: str
    status: str
    spec: DesignSpec | None
    requirements: RequirementSpec | None = None
    messages: list[dict]
    pending_questions: list[ClarificationQuestion]
    artifacts: dict[str, str]
    created_at: str
    updated_at: str
