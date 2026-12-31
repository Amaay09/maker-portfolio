# SkyShield

How should a drone respond when the available evidence fits two different faults? The full [research code and evaluation records](https://github.com/Amaay09/skyshield-uav-emergency-response) include the learning pipeline and simulation experiments. Dr. Aishwarya Tomar mentored my research and helped define its scope.

## Run the policy

From the repository root with Python 3.12, run

```sh
python -m pip install -r SkyShield/requirements.txt
python SkyShield/demo.py
```

The two [12 m](case_12m.json) and [32 m](case_32m.json) scenarios use illustrative classifier outputs. The simulated drone descends at 4 m/s with no position fix. Unsafe vertical motion and a mechanical or electrical fault are both plausible. Altitude is the only decision input that changes.

The [feasibility check](skyshield_part2/feasibility.py) rules out a parachute below 15 m in this model. For each remaining response the [outcome model](skyshield_part2/outcome.py) takes the lower of the two survival estimates. The [policy](skyshield_part2/policies.py) keeps candidates within 0.01 of the best estimate, filters on severity within 0.02 of the lowest severity, then considers burden and latency. Eligibility alone does not guarantee selection.

The script recalculates every displayed score, checks the expected choices and verifies the input comparison. [Results](../RESULTS.md#skyshield) are simulations. They give no real-world flight or deployment guidance. This example runs the decision layer only, without training, flight hardware or model weights.

The seven modules are copied from [part2 in the research project](https://github.com/Amaay09/skyshield-uav-emergency-response/tree/main/part2/src/skyshield_part2). Its [license](LICENSE) is retained. Codex helped prepare the replay and illustrative cases.
