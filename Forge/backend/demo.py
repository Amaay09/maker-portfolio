"""Run Forge's local planning, revision and STEP export path without external services."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

from fastapi.testclient import TestClient
import cadquery as cq

def measure(step_file):
    part = cq.importers.importStep(str(step_file)).val()
    assert part.isValid() and len(part.Solids()) == 1
    bounds = part.BoundingBox()
    width, depth, thickness = [round(x, 3) for x in (bounds.xlen, bounds.ylen, bounds.zlen)]
    holes = set()
    for edge in part.Edges():
        if edge.geomType() == "CIRCLE":
            c = edge.arcCenter()
            holes.add((round(c.x-bounds.xmin, 3), round(c.y-bounds.ymin, 3), round(2*edge.radius(), 3)))
    expected = {(x,y,5) for x in (10,width-10) for y in (10,depth-10)}
    assert holes == expected, (holes, expected)
    assert depth == 70 and thickness == 6
    return dict(width=width, depth=depth, thickness=thickness, holes=sorted(holes))

def run(directory, widths):
    os.environ.update(AI_PROVIDER="demo", GEMINI_API_KEY="",
                      DATABASE_PATH=str(directory/"demo.db"), ARTIFACT_DIR=str(directory/"artifacts"))
    from app.main import app
    from app.config import settings
    assert settings.ai_provider == "demo" and not settings.gemini_api_key
    results = []
    with TestClient(app) as client:
        def post(url, **kwargs):
            response = client.post(url, **kwargs)
            response.raise_for_status()
            return response.json()
        project = post("/api/projects", json={"name": "Four-hole plate"})
        path = "/api/projects/" + project["id"]
        def say(message):
            return post(path + "/messages", json={"message": message})
        say("Create a mounting plate")
        plan = client.get(path + "/plans").json()[0]
        spec = post("/api/plans/" + plan["id"] + "/approve")["spec"]
        for i, width in enumerate(widths):
            if i:
                spec = say(f"Change width to {width} mm")["spec"]
            revision = spec["revision"]
            assert revision == i + 1
            output = directory/"artifacts"/project["id"]/str(revision)/"model.step"
            dims = measure(output)
            assert width == dims["width"]
            results.append(dims)
    return results

if __name__ == "__main__":
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rows = run(Path(tmp).resolve(), [100,110,120,130])
    if "--json" in sys.argv:
        print(json.dumps(rows))
    else:
        for row in rows:
            x = sorted({h[0] for h in row["holes"]})
            print(f'{row["width"]:3.0f} mm plate | {x[1]-x[0]:3.0f} mm between hole centres')
        print("Four valid STEP solids. All holes measure 5 mm across and stay 10 mm from the edges.")
