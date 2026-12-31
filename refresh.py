"""Capture the outputs used in the self-contained preview. Run from the repo root."""
import json, subprocess, sys
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path.insert(0,str(root/"SkyShield"))
from skyshield_part2.types import DecisionInput
from skyshield_part2.policies import survival_first_policy

base = json.loads((root/"SkyShield/case_12m.json").read_text(encoding="utf-8-sig"))["inputs"]
cases = []
for height in range(10, 41):
    case = DecisionInput(**dict(base, altitude_m=height, scenario_id="illustration_%dm"%height))
    result = survival_first_policy(case)
    scores = {k:round(v["survival_probability"],4) for k,v in result.action_estimates.items()}
    cases.append([height, result.selected_action, scores])
plates = json.loads(subprocess.check_output([sys.executable,"-B","Forge/backend/demo.py","--json"],cwd=root))
data = {"flights":cases,"plates":plates}
print(sorted({k for _,_,row in cases for k in row}))
(root/"examples.js").write_text("const examples = "+json.dumps(data,indent=2)+";\n", encoding="utf-8")
