"""Reproduce the two illustrated cases in the portfolio using the original decision policy."""
from pathlib import Path
import json
import numpy as np
from skyshield_part2.types import Action, DecisionInput, Hazard
from skyshield_part2.policies import survival_first_policy
from skyshield_part2.outcome import estimate

def run(height):
    case = json.loads(Path(__file__).with_name(f"case_{height}m.json").read_text(encoding="utf-8-sig"))
    state = DecisionInput(**case["inputs"])
    result = survival_first_policy(state)
    assert state.altitude_m == height
    print(f"\n{height} m     descent 4 m/s     position unavailable")
    print(f"{'Response':26s} {'Vertical':>10s} {'Hardware':>10s} {'Lower':>10s}")
    assert set(result.feasible_actions) == set(case["scores"])
    for key in result.feasible_actions:
        scores = [estimate(fault, Action(key), state).survival_probability
                  for fault in (Hazard.VERTICAL, Hazard.MECHANICAL)]
        scores.append(min(scores))
        np.testing.assert_allclose(scores, case["scores"][key], rtol=1e-8)
        np.testing.assert_allclose(scores[-1], result.action_estimates[key]["survival_probability"])
        print(f"{key:26s}" + "".join(f" {value:10.3f}" for value in scores))
    assert result.selected_action == case["decision"]["selected_action"]
    print("Selected", result.selected_action)
    return {k:v for k,v in case["inputs"].items() if k not in ("scenario_id","altitude_m")}

if __name__ == "__main__":
    print("Offline simulation. Illustrative inputs and modeled scores only.")
    low, high = run(12), run(32)
    assert low == high
    print("\nBoth cases match the stored results. Only altitude changes.")

