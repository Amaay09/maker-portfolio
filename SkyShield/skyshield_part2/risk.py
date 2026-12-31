from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .types import DecisionInput


@dataclass(frozen=True)
class RiskResult:
    components: dict[str, float]
    score: float


RISK_WEIGHTS = {
    "p_abnormal": 0.30,
    "descent": 0.20,
    "attitude": 0.15,
    "gyro": 0.10,
    "energy": 0.15,
    "impact_urgency": 0.10,
}


def clip01(value: float) -> float:
    return float(np.clip(value, 0.0, 1.0))


def compute_risk(item: DecisionInput) -> RiskResult:
    downward = max(0.0, -float(item.vertical_velocity_m_s))
    descent = clip01(downward / 12.0)
    attitude = clip01(abs(float(item.attitude_magnitude_rad)) / np.deg2rad(80.0))
    gyro = clip01(abs(float(item.gyro_magnitude_rad_s)) / 5.0)
    energy = (
        clip01((1.0 - float(item.battery_fraction)) / 0.90)
        if item.battery_valid
        else 1.0
    )
    if downward <= 1e-6 or not item.altitude_valid:
        impact_urgency = 0.0 if item.altitude_valid else 1.0
    else:
        time_to_impact = max(0.0, float(item.altitude_m)) / downward
        impact_urgency = clip01(1.0 - time_to_impact / 6.0)
    components = {
        "p_abnormal": clip01(item.p_abnormal),
        "descent": descent,
        "attitude": attitude,
        "gyro": gyro,
        "energy": energy,
        "impact_urgency": impact_urgency,
    }
    score = sum(RISK_WEIGHTS[key] * value for key, value in components.items())
    return RiskResult(components=components, score=clip01(score))


def context_stress(item: DecisionInput) -> float:
    risk = compute_risk(item).components
    return clip01(
        0.35 * risk["descent"]
        + 0.20 * risk["attitude"]
        + 0.15 * risk["gyro"]
        + 0.15 * risk["energy"]
        + 0.15 * risk["impact_urgency"]
    )
