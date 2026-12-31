from __future__ import annotations

import time
from dataclasses import asdict

from .consequence import IntervalConsequenceModel, interval_expected_estimate
from .feasibility import deterministic_fallback, feasibility
from .outcome import BURDEN, LATENCY, estimate, expected_estimate
from .risk import compute_risk
from .types import ABNORMAL_HAZARDS, Action, DecisionInput, DecisionOutput, Hazard


POLICY_VERSION = "2.0.0"


def _predicted_hazard(item: DecisionInput) -> Hazard:
    if item.uncertainty_status == "unknown_anomaly":
        return Hazard.UNKNOWN
    if not item.level2_probabilities:
        return Hazard.UNKNOWN
    label = max(item.level2_probabilities, key=item.level2_probabilities.get)
    try:
        return Hazard(label)
    except ValueError:
        return Hazard.UNKNOWN


def _output(
    policy_id: str,
    item: DecisionInput,
    action: Action | None,
    feasible: list[Action],
    rejected: dict[str, list[str]],
    estimates: dict[Action, object] | None,
    started: float,
    uncertainty_treatment: str,
) -> DecisionOutput:
    risk = compute_risk(item)
    fallback = deterministic_fallback(item, feasible)
    selected = action or fallback
    if selected is None:
        selected_value = "no_feasible_action"
    else:
        selected_value = selected.value
    serialized = {
        key.value: asdict(value)
        for key, value in (estimates or {}).items()
    }
    return DecisionOutput(
        scenario_id=item.scenario_id,
        policy_id=policy_id,
        policy_version=POLICY_VERSION,
        selected_action=selected_value,
        feasible_actions=[candidate.value for candidate in feasible],
        rejected_actions=rejected,
        hazard_probabilities=item.level2_probabilities,
        conformal_prediction_set=item.conformal_prediction_set,
        risk_components=risk.components,
        scalar_risk=risk.score,
        action_estimates=serialized,
        uncertainty_treatment=uncertainty_treatment,
        fallback_action=fallback.value if fallback else None,
        decision_timestamp_s=item.timestamp_s,
        inference_latency_ms=0.0,
        decision_latency_ms=(time.perf_counter() - started) * 1000,
        model_id=item.model_id,
        preprocessing_version=item.preprocessing_version,
    )


def do_nothing(item: DecisionInput) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    action = Action.CONTINUE
    return _output("do_nothing", item, action, feasible, rejected, None, started, "none")


def always_parachute(item: DecisionInput) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    if item.predicted_level1 == "abnormal" and Action.PARACHUTE in feasible:
        action = Action.PARACHUTE
    elif item.predicted_level1 == "abnormal":
        action = deterministic_fallback(item, feasible)
    else:
        action = Action.CONTINUE if Action.CONTINUE in feasible else deterministic_fallback(item, feasible)
    return _output("always_parachute", item, action, feasible, rejected, None, started, "threshold")


def mentor_rule(item: DecisionInput) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    hazard = _predicted_hazard(item)
    preferred = {
        Hazard.NORMAL: Action.CONTINUE,
        Hazard.MECHANICAL: Action.LAND,
        Hazard.VERTICAL: Action.PARACHUTE,
        Hazard.CONTROL: Action.RECOVER,
        Hazard.SENSOR: Action.HOLD,
        Hazard.ENERGY: Action.RTL,
        Hazard.UNKNOWN: Action.HOLD,
    }[hazard]
    if item.predicted_level1 != "abnormal":
        preferred = Action.CONTINUE
    action = preferred if preferred in feasible else deterministic_fallback(item, feasible)
    return _output("mentor_rule", item, action, feasible, rejected, None, started, "argmax")


def castano_xu_behavior_tree(item: DecisionInput) -> DecisionOutput:
    """Reproduce the predecessor's mitigation priority in a multirotor adapter.

    Castano and Xu prioritize restoring control, then reaching a landing
    alternative, then minimizing impact. Their fixed-wing primitives are not
    copied semantically where PX4 multirotor has no equivalent; the mapping is
    frozen and reported as an adapted reproduction.
    """
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    hazard = _predicted_hazard(item)
    if item.predicted_level1 != "abnormal":
        candidates = [Action.CONTINUE, Action.HOLD]
    elif hazard in {Hazard.CONTROL, Hazard.MECHANICAL, Hazard.VERTICAL}:
        candidates = [Action.RECOVER, Action.LAND, Action.DESCEND, Action.PARACHUTE]
    elif hazard is Hazard.ENERGY:
        candidates = [Action.RTL, Action.LAND, Action.DESCEND, Action.PARACHUTE]
    elif hazard is Hazard.SENSOR:
        candidates = [Action.HOLD, Action.LAND, Action.DESCEND, Action.PARACHUTE]
    else:
        candidates = [Action.HOLD, Action.LAND, Action.DESCEND, Action.PARACHUTE]
    action = next((candidate for candidate in candidates if candidate in feasible), None)
    action = action or deterministic_fallback(item, feasible)
    return _output(
        "castano_xu_bt_adapted",
        item,
        action,
        feasible,
        rejected,
        None,
        started,
        "argmax_hazard_priority_tree",
    )


def confidence_only(item: DecisionInput) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    if item.p_abnormal >= 0.85:
        preferred = Action.PARACHUTE
    elif item.predicted_level1 == "abnormal":
        preferred = Action.RECOVER
    else:
        preferred = Action.CONTINUE
    action = preferred if preferred in feasible else deterministic_fallback(item, feasible)
    return _output("confidence_only", item, action, feasible, rejected, None, started, "probability_bands")


def scalar_risk_policy(item: DecisionInput) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    score = compute_risk(item).score
    hazard = _predicted_hazard(item)
    if score < 0.25:
        candidates = [Action.CONTINUE, Action.HOLD]
    elif score < 0.45:
        candidates = [Action.RECOVER, Action.HOLD]
    elif score < 0.65:
        candidates = (
            [Action.LAND, Action.DESCEND]
            if hazard in {Hazard.MECHANICAL, Hazard.ENERGY}
            else [Action.DESCEND, Action.LAND]
        )
    elif score < 0.80:
        candidates = (
            [Action.RTL, Action.LAND]
            if hazard is Hazard.ENERGY
            else [Action.LAND, Action.DESCEND]
        )
    else:
        candidates = [Action.PARACHUTE, Action.LAND, Action.DESCEND]
    action = next((candidate for candidate in candidates if candidate in feasible), None)
    action = action or deterministic_fallback(item, feasible)
    return _output("corrected_scalar_risk", item, action, feasible, rejected, None, started, "argmax_plus_context")


def survival_first_policy(
    item: DecisionInput,
    *,
    survival_margin: float = 0.01,
    severity_margin: float = 0.02,
    multiplier: float = 1.0,
    use_feasibility: bool = True,
    robust_uncertainty: bool = True,
    use_physical_context: bool = True,
    consequence_model: IntervalConsequenceModel | None = None,
) -> DecisionOutput:
    started = time.perf_counter()
    if use_feasibility:
        feasible, rejected = feasibility(item)
    else:
        feasible, rejected = list(Action), {}
    if consequence_model is not None:
        estimates = {
            action: interval_expected_estimate(item, action, consequence_model)
            for action in feasible
        }
    else:
        estimates = {
            action: expected_estimate(
                item,
                action,
                multiplier,
                robust_uncertainty=robust_uncertainty,
                use_physical_context=use_physical_context,
            )
            for action in feasible
        }
    if not estimates:
        action = None
    else:
        best_survival = max(value.survival_probability for value in estimates.values())
        candidates = [
            action for action, value in estimates.items()
            if value.survival_probability >= best_survival - survival_margin
        ]
        best_severity = min(estimates[action].severity for action in candidates)
        candidates = [
            action for action in candidates
            if estimates[action].severity <= best_severity + severity_margin
        ]
        action = min(
            candidates,
            key=lambda candidate: (
                estimates[candidate].burden,
                estimates[candidate].expected_latency_s,
                candidate.value,
            ),
        )
    return _output(
        "survival_first",
        item,
        action,
        feasible,
        rejected,
        estimates,
        started,
        (
            "interval_lower_bound"
            if consequence_model is not None
            else "conformal_worst_case" if robust_uncertainty else "argmax"
        ),
    )


def weighted_loss_policy(item: DecisionInput) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    estimates = {action: expected_estimate(item, action) for action in feasible}
    if estimates:
        action = min(
            estimates,
            key=lambda candidate: (
                100 * (1 - estimates[candidate].survival_probability)
                + 10 * estimates[candidate].severity
                + 2 * BURDEN[candidate]
                + LATENCY[candidate]
            ),
        )
    else:
        action = None
    return _output("weighted_expected_loss", item, action, feasible, rejected, estimates, started, "conformal_worst_case")


def oracle_policy(item: DecisionInput, true_hazard: Hazard) -> DecisionOutput:
    started = time.perf_counter()
    feasible, rejected = feasibility(item)
    estimates = {
        action: estimate(true_hazard, action, item)
        for action in feasible
    }
    if estimates:
        action = max(
            estimates,
            key=lambda candidate: (
                estimates[candidate].survival_probability,
                -estimates[candidate].severity,
                -estimates[candidate].burden,
            ),
        )
    else:
        action = None
    return _output("oracle_upper_bound", item, action, feasible, rejected, estimates, started, "true_hazard_oracle")


EXECUTABLE_POLICIES = {
    "do_nothing": do_nothing,
    "always_parachute": always_parachute,
    "mentor_rule": mentor_rule,
    "castano_xu_bt_adapted": castano_xu_behavior_tree,
    "confidence_only": confidence_only,
    "corrected_scalar_risk": scalar_risk_policy,
    "survival_first": survival_first_policy,
    "weighted_expected_loss": weighted_loss_policy,
}
