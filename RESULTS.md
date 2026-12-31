# Results from the three examples

## Forge

I kept the hole centres 10 mm from each adjacent edge. The measurements below come from reimporting the four STEP files with CadQuery. The origin for the table is the lower left corner of the plate.

| Width | Left hole x | Right hole x | Distance between centres |
|---:|---:|---:|---:|
| 100 mm | 10 | 90 | 80 mm |
| 110 mm | 10 | 100 | 90 mm |
| 120 mm | 10 | 110 | 100 mm |
| 130 mm | 10 | 120 | 110 mm |

Each solid was 70 mm deep and 6 mm thick. The two rows of 5 mm holes stayed at y = 10 and 60 mm. The [test](Forge/backend/demo.py) checks these values on the exported geometry.

## SkyShield

For each response, the table gives the lower of two model estimates. The same assumed descent and fault evidence produce two different choices.

| Simulated response | 12 m | 32 m |
|---|---:|---:|
| Stabilise and recover | 0.283 | 0.405 |
| Controlled descent | 0.585 | 0.607 |
| Immediate landing | **0.639** | 0.660 |
| Deploy parachute | Excluded | **0.769** |

The [policy replay](SkyShield/demo.py) checks each case. These are illustrative scores, not field measurements.

## Caelum

The [offline demo](Caelum/demo.cjs) retrieved “Workshop log” and put the 30-minute plate check ahead of a 45-minute print in a 45-minute window. It then tested the two email requests.

| Requested action | Awaiting approval | Approved with a draft-only permission |
|---|---|---|
| Draft | Blocked | Allowed by policy |
| Send | Blocked | Blocked |

No email service was loaded. The runner never executes either action.

[Back to the project index](README.md)
