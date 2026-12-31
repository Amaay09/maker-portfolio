from __future__ import annotations

from .types import ACTION_ORDER, Action, DecisionInput


def feasibility(item: DecisionInput) -> tuple[list[Action], dict[str, list[str]]]:
    rejected: dict[str, list[str]] = {}
    hard_emergency = (
        max(0.0, -item.vertical_velocity_m_s) >= 3.0
        or abs(item.attitude_magnitude_rad) >= 1.05
        or abs(item.gyro_magnitude_rad_s) >= 2.5
        or (item.battery_valid and item.battery_fraction <= 0.15)
    )

    def reject(action: Action, reason: str) -> None:
        rejected.setdefault(action.value, []).append(reason)

    if hard_emergency:
        reject(Action.CONTINUE, "hard_observable_physical_emergency")
    if not item.position_valid:
        reject(Action.HOLD, "position_invalid")
    if not item.control_authority:
        reject(Action.HOLD, "control_authority_unavailable")
    if not item.control_authority:
        reject(Action.RECOVER, "control_authority_unavailable")
    if item.altitude_m < 10.0:
        reject(Action.RECOVER, "altitude_below_10m")
    if abs(item.attitude_magnitude_rad) > 1.0471975511965976:
        reject(Action.RECOVER, "attitude_above_60deg")
    if abs(item.gyro_magnitude_rad_s) > 5.0:
        reject(Action.RECOVER, "gyro_above_5rad_s")
    if not item.altitude_valid:
        reject(Action.DESCEND, "altitude_invalid")
    if not item.control_authority:
        reject(Action.DESCEND, "control_authority_unavailable")
        reject(Action.LAND, "control_authority_unavailable")
    if not item.position_valid:
        reject(Action.RTL, "position_invalid")
    if not item.home_valid:
        reject(Action.RTL, "home_invalid")
    if not item.battery_valid:
        reject(Action.RTL, "battery_invalid")
    elif item.battery_fraction < 1.30 * item.predicted_return_energy_fraction:
        reject(Action.RTL, "insufficient_return_energy_margin")
    if not item.in_air:
        reject(Action.PARACHUTE, "vehicle_not_airborne")
    if not item.parachute_available:
        reject(Action.PARACHUTE, "parachute_unavailable")
    if item.altitude_m < 15.0:
        reject(Action.PARACHUTE, "altitude_below_15m")

    feasible = [action for action in ACTION_ORDER if action.value not in rejected]
    return feasible, rejected


def deterministic_fallback(
    item: DecisionInput,
    feasible: list[Action],
    excluded: set[Action] | None = None,
) -> Action | None:
    excluded = excluded or set()
    for action in (
        Action.LAND,
        Action.DESCEND,
        Action.PARACHUTE,
        Action.HOLD,
    ):
        if action in feasible and action not in excluded:
            return action
    return None
