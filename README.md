# Maker portfolio · Amaay Gupta

Three small experiments from projects I built. The examples run without an API key, a connected account or flight hardware.

**[Download the examples and source](https://github.com/Amaay09/maker-portfolio/archive/refs/heads/main.zip)** · Extract the ZIP and open **index.html** in a browser. Everything the preview needs is inside the folder. You can also run the original code locally using the links below.

| Project | What to try | Code |
| --- | --- | --- |
| [Forge](Forge/README.md) | Widen a plate from 100 to 130 mm. Where do its four mounting holes end up? | [CAD engine](Forge/backend/app/cad_engine.py) · [Run the test](Forge/backend/demo.py) |
| [SkyShield](SkyShield/README.md) | Compare the same simulated descent at 12 m and 32 m. What changes when a parachute becomes feasible? | [Decision policy](SkyShield/skyshield_part2/policies.py) · [Research code](https://github.com/Amaay09/skyshield-uav-emergency-response) |
| [Caelum](Caelum/README.md) | Approve an email request with permission to draft only. Then try sending it. | [Command router](Caelum/src/commands/commandRouter.ts) · [Approval checks](Caelum/src/security/policyEngine.ts) |

## What runs where

The [browser preview](index.html) replays measured Forge exports and simulated SkyShield outputs. It runs Caelum’s command router and policy in the browser using synthetic proposals. The scripts below run the project code directly. For a short walkthrough without setup, [see the results](RESULTS.md).

From the extracted folder with Python 3.12 and Node.js 22, use a fresh Python environment and run

```sh
python -m pip install -r Forge/backend/requirements.txt
python Forge/backend/demo.py
python SkyShield/demo.py
node Caelum/demo.cjs
```

For SkyShield alone, only NumPy is needed. Caelum’s demo uses just Node. The optional [refresh script](refresh.py) regenerates the saved measurements in [examples.js](examples.js) from CadQuery and the SkyShield policy.

## Work and assistance

These are snapshots of projects by Amaay Gupta. The source for the public Caelum build covers its offline functions. Private connectors, credentials, personal records and account-specific settings are excluded. SkyShield is a research prototype. The [full research repository](https://github.com/Amaay09/skyshield-uav-emergency-response) documents datasets, modelling assumptions and limitations.

I used ChatGPT to help debug later software projects, especially Caelum, compare approaches and look for workarounds. Forge uses Gemini to interpret design requests and CadQuery to build solids. I used Codex to organise SkyShield research materials and prepare its public repository. Codex assembled this repository from my project files, wrote the isolated demo runners, preview and documentation, and tested them. Each project folder describes what the example actually exercises. The commits here document packaging, not the original development timeline.
