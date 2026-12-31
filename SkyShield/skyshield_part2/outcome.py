from __future__ import annotations

import math

import numpy as np

from .risk import context_stress
from .types import ABNORMAL_HAZARDS, ACTION_ORDER, Action, ActionEstimate, DecisionInput, Hazard


# Base pairs are (survival probability, unconditional crash severity).
# Overlapping cells preserve the mentor Week-7 assumptions; absent hazard cells
# are conservative project assumptions and are registered as such.
BASE: dict[Hazard, dict[Action, tuple[float, float]]] = {
    Hazard.NORMAL: {
        Action.CONTINUE: (0.99, 0.02), Action.HOLD: (0.99, 0.03),
        Action.RECOVER: (0.97, 0.06), Action.DESCEND: (0.98, 0.05),
        Action.LAND: (0.98, 0.06), Action.RTL: (0.98, 0.05),
        Action.PARACHUTE: (0.90, 0.25),
    },
    Hazard.MECHANICAL: {
        Action.CONTINUE: (0.35, 0.75), Action.HOLD: (0.35, 0.75),
        Action.RECOVER: (0.55, 0.60), Action.DESCEND: (0.65, 0.50),
        Action.LAND: (0.70, 0.45), Action.RTL: (0.35, 0.75),
        Action.PARACHUTE: (0.80, 0.35),
    },
    Hazard.VERTICAL: {
        Action.CONTINUE: (0.20, 0.90), Action.HOLD: (0.30, 0.80),
        Action.RECOVER: (0.45, 0.65), Action.DESCEND: (0.78, 0.35),
        Action.LAND: (0.78, 0.35), Action.RTL: (0.35, 0.70),
        Action.PARACHUTE: (0.82, 0.40),
    },
    Hazard.CONTROL: {
        Action.CONTINUE: (0.40, 0.70), Action.HOLD: (0.40, 0.70),
        Action.RECOVER: (0.70, 0.40), Action.DESCEND: (0.55, 0.55),
        Action.LAND: (0.50, 0.60), Action.RTL: (0.40, 0.70),
        Action.PARACHUTE: (0.82, 0.38),
    },
    Hazard.SENSOR: {
        Action.CONTINUE: (0.40, 0.70), Action.HOLD: (0.75, 0.30),
        Action.RECOVER: (0.55, 0.55), Action.DESCEND: (0.60, 0.50),
        Action.LAND: (0.70, 0.40), Action.RTL: (0.25, 0.80),
        Action.PARACHUTE: (0.70, 0.50),
    },
    Hazard.ENERGY: {
        Action.CONTINUE: (0.30, 0.75), Action.HOLD: (0.45, 0.60),
        Action.RECOVER: (0.35, 0.70), Action.DESCEND: (0.70, 0.45),
        Action.LAND: (0.78, 0.35), Action.RTL: (0.80, 0.30),
        Action.PARACHUTE: (0.70, 0.50),
    },
    Hazard.UNKNOWN: {
        Action.CONTINUE: (0.30, 0.80), Action.HOLD: (0.55, 0.55),
        Action.RECOVER: (0.55, 0.55), Action.DESCEND: (0.62, 0.48),
        Action.LAND: (0.68, 0.42), Action.RTL: (0.50, 0.58),
        Action.PARACHUTE: (0.78, 0.42),
    },
}

BURDEN = {
    Action.CONTINUE: 0.00, Action.HOLD: 0.10, Action.RECOVER: 0.20,
    Action.DESCEND: 0.35, Action.RTL: 0.40, Action.LAND: 0.50,
    Action.PARACHUTE: 1.00,
}
LATENCY = {
    Action.CONTINUE: 0.00, Action.HOLD: 0.30, Action.RECOVER: 0.25,
    Action.DESCEND: 0.35, Action.RTL: 0.50, Action.LAND: 0.35,
    Action.PARACHUTE: 0.20,
}


def estimate(
    hazard: Hazard,
    action: Action,
    item: DecisionInput,
    multiplier: float = 1.0,
    *,
    use_physical_context: bool = True,
) -> ActionEstimate:
    base_survival, base_severity = BASE[hazard][action]
    stress = context_stress(item) if use_physical_context else 0.0
    # The sensitivity multiplier applies to harm odds, while contextual stress
    # contributes the preregistered exp(1.25 * z) odds factor.  At multiplier
    # 1.0 this is exactly sigmoid(logit(base_survival) - 1.25 * z).
    base_harm_odds = (1.0 - base_survival) / base_survival
    stressed_harm_odds = base_harm_odds * math.exp(1.25 * stress) * multiplier
    survival = 1.0 / (1.0 + stressed_harm_odds)
    severity = float(np.clip(base_severity + 0.25 * stress * multiplier, 0, 1))
    if action is Action.PARACHUTE and 15.0 <= item.altitude_m < 30.0:
        survival = max(0.0, survival - 0.10)
        severity = min(1.0, severity + 0.10)
    if action is Action.RECOVER and 10.0 <= item.altitude_m < 20.0:
        survival = max(0.0, survival - 0.10)
    return ActionEstimate(survival, severity, BURDEN[action], LATENCY[action])


def supported_hazards(item: DecisionInput) -> list[Hazard]:
    if item.predicted_level1 == "normal" and item.uncertainty_status == "confident":
        return [Hazard.NORMAL]
    if item.uncertainty_status == "unknown_anomaly":
        return ABNORMAL_HAZARDS.copy()
    labels = [
        Hazard(label)
        for label in item.conformal_prediction_set
        if label in {hazard.value for hazard in Hazard}
        and label != Hazard.NORMAL.value
    ]
    if len(labels) != 1:
        return labels or ABNORMAL_HAZARDS.copy()
    return labels


def expected_estimate(
    item: DecisionInput,
    action: Action,
    multiplier: float = 1.0,
    *,
    robust_uncertainty: bool = True,
    use_physical_context: bool = True,
) -> ActionEstimate:
    hazards = supported_hazards(item)
    uncertain = item.uncertainty_status != "confident" or len(hazards) != 1
    if uncertain and robust_uncertainty:
        estimates = [
            estimate(
                hazard,
                action,
                item,
                multiplier,
                use_physical_context=use_physical_context,
            )
            for hazard in hazards
        ]
        return ActionEstimate(
            survival_probability=min(value.survival_probability for value in estimates),
            severity=max(value.severity for value in estimates),
            burden=BURDEN[action],
            expected_latency_s=LATENCY[action],
        )
    probabilities = {
        Hazard(key): float(value)
        for key, value in item.level2_probabilities.items()
        if key in {hazard.value for hazard in ABNORMAL_HAZARDS}
    }
    if hazards == [Hazard.NORMAL]:
        probabilities = {Hazard.NORMAL: 1.0}
    elif not probabilities:
        probabilities = {hazards[0]: 1.0}
    elif uncertain:
        # The raw-argmax ablation deliberately ignores the conformal set and
        # evaluates only the most probable known family.
        winner = max(probabilities, key=probabilities.get)
        probabilities = {winner: 1.0}
    total = sum(probabilities.values()) or 1.0
    values = [
        (
            probability / total,
            estimate(
                hazard,
                action,
                item,
                multiplier,
                use_physical_context=use_physical_context,
            ),
        )
        for hazard, probability in probabilities.items()
    ]
    return ActionEstimate(
        survival_probability=sum(weight * value.survival_probability for weight, value in values),
        severity=sum(weight * value.severity for weight, value in values),
        burden=BURDEN[action],
        expected_latency_s=LATENCY[action],
    )


def registry_records() -> list[dict[str, object]]:
    mentor_hazards = {Hazard.NORMAL, Hazard.MECHANICAL, Hazard.VERTICAL, Hazard.CONTROL}
    records = []
    for hazard in Hazard:
        for action in ACTION_ORDER:
            survival, severity = BASE[hazard][action]
            records.append({
                "hazard": hazard.value,
                "action": action.value,
                "base_survival_probability": survival,
                "base_severity": severity,
                "provenance_category": (
                    "mentor_roadmap_assumption"
                    if hazard in mentor_hazards
                    else "conservative_project_assumption"
                ),
                "frozen_before_policy_evaluation": True,
            })
    return records
