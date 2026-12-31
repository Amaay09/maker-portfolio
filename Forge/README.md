# Forge

I kept redrawing simple mechanical parts. I wanted to describe a part once, then ask for a change without restating every dimension.

## Try it locally

From the repository root with Python 3.12 in a fresh environment, run

```sh
python -m pip install -r Forge/backend/requirements.txt
python Forge/backend/demo.py
```

This uses Forge’s local provider, the in-process FastAPI application and an isolated temporary database. It accepts the mounting plate plan and submits three width changes. At each step the runner loads the exported STEP solid back into CadQuery, checks its validity and measures the circular edges. It discards the temporary projects and exports afterwards.

[See the measured hole positions](../RESULTS.md#forge). To try another size, change the list at the bottom of [demo.py](backend/demo.py). Keep 100 as the starting width, which is the template default.

## Inside the application

- [React interface](src/App.tsx) for conversations, design review and version history.
- [Planning](backend/app/ai.py) interprets requirements with Gemini when configured. The offline example uses the built-in local provider and exercises the actual geometry and revision path. It does not measure Gemini’s ability to interpret new prompts.
- [Mounting plate template](backend/app/templates.py) places holes relative to each corner. [The geometry engine](backend/app/cad_engine.py) uses CadQuery to build the solid.
- [API](backend/app/main.py) handles plan approval, revision and export. [Feature schema](backend/app/schemas.py) defines the structured parameters and operations.

## Optional local interface

In a clean environment without a Gemini key, start the backend from the repository root.

```sh
python -m uvicorn app.main:app --app-dir Forge/backend --host 127.0.0.1 --port 8010
```

In a second terminal, run the following and open http://127.0.0.1:5173.

```sh
cd Forge
npm ci
npm run dev
```

Try “Create a mounting plate”, approve the proposed design, then enter “Change width to 130 mm”. The local mode handles a limited set of requests. Personal project history and environment files are excluded. The example runner is a new testing tool written with Codex.
