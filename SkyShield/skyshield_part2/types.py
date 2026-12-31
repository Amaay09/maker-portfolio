from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Action(str, Enum):
    CONTINUE = "continue_normal_flight"
    HOLD = "hold_position"
    RECOVER = "stabilize_and_recover"
    DESCEND = "controlled_descent"
    LAND = "land_immediately"
    RTL = "return_to_home"
    PARACHUTE = "terminate_and_deploy_parachute"


class Hazard(str, Enum):
    NORMAL = "normal"
    MECHANICAL = "mechanical_electrical"
    VERTICAL = "unsafe_vertical_motion"
    CONTROL = "control_instability"
    SENSOR = "state_estimation_sensor"
    ENERGY = "energy"
    UNKNOWN = "unknown_anomaly"


ACTION_ORDER = [
    Action.CONTINUE,
    Action.HOLD,
    Action.RECOVER,
    Action.DESCEND,
    Action.LAND,
    Action.RTL,
    Action.PARACHUTE,
]

ABNORMAL_HAZARDS = [
    Hazard.MECHANICAL,
    Hazard.VERTICAL,
    Hazard.CONTROL,
    Hazard.SENSOR,
    Hazard.ENERGY,
    Hazard.UNKNOWN,
]


@dataclass(frozen=True)
class DecisionInput:
    scenario_id: str
    timestamp_s: float
    p_abnormal: float
    level2_probabilities: dict[str, float]
    conformal_prediction_set: list[str]
    uncertainty_status: str
    altitude_m: float
    vertical_velocity_m_s: float
    attitude_magnitude_rad: float
    gyro_magnitude_rad_s: float
    battery_fraction: float
    position_valid: bool = True
    altitude_valid: bool = True
    home_valid: bool = True
    distance_home_m: float = 0.0
    predicted_return_energy_fraction: float = 0.0
    battery_valid: bool = True
    control_authority: bool = True
    communications_link: bool = True
    in_air: bool = True
    parachute_available: bool = True
    data_quality_flags: list[str] = field(default_factory=list)
    current_action: str | None = None
    current_action_acknowledged: bool = False
    model_id: str = "unknown"
    preprocessing_version: str = "unknown"
    predicted_level1: str = "normal"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ActionEstimate:
    survival_probability: float
    severity: float
    burden: float
    expected_latency_s: float
    safe_resolution_lower: float | None = None
    safe_resolution_median: float | None = None
    safe_resolution_upper: float | None = None
    consequence_model_version: str = "legacy_point_assumptions_v1"


@dataclass
class DecisionOutput:
    scenario_id: str
    policy_id: str
    policy_version: str
    selected_action: str
    feasible_actions: list[str]
    rejected_actions: dict[str, list[str]]
    hazard_probabilities: dict[str, float]
    conformal_prediction_set: list[str]
    risk_components: dict[str, float]
    scalar_risk: float
    action_estimates: dict[str, dict[str, float]]
    uncertainty_treatment: str
    fallback_action: str | None
    decision_timestamp_s: float
    inference_latency_ms: float
    decision_latency_ms: float
    model_id: str
    preprocessing_version: str
    command_sent_timestamp_s: float | None = None
    command_ack_timestamp_s: float | None = None
    mode_change_timestamp_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
