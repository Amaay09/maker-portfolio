"""Interval-valued consequence evidence for prospective policy evaluation.

The legacy point table remains available for reproducing historical analyses.
Accepted prospective campaigns must load a frozen, independently elicited
interval registry through :class:`IntervalConsequenceModel`.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .outcome import BURDEN, LATENCY, supported_hazards
from .types import ABNORMAL_HAZARDS, Action, ActionEstimate, DecisionInput, Hazard


@dataclass(frozen=True)
class ConsequenceInterval:
    lower: float
    median: float
    upper: float
    severity_rank: float
    confidence: float

    def __post_init__(self) -> None:
        if not (0.0 <= self.lower <= self.median <= self.upper <= 1.0):
            raise ValueError("Safe-resolution interval must satisfy 0 <= L <= M <= U <= 1")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Confidence must be in [0, 1]")


@dataclass(frozen=True)
class IntervalConsequenceModel:
    version: str
    provenance: str
    cells: dict[tuple[Hazard, Action], ConsequenceInterval]

    @classmethod
    def from_csv(cls, path: Path) -> "IntervalConsequenceModel":
        rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
        if len(rows) != len(Hazard) * len(Action):
            raise ValueError("A frozen consequence model must contain exactly 49 cells")
        versions = {row["model_version"] for row in rows}
        provenances = {row["provenance"] for row in rows}
        if len(versions) != 1 or len(provenances) != 1:
            raise ValueError("Consequence model version and provenance must be uniform")
        cells: dict[tuple[Hazard, Action], ConsequenceInterval] = {}
        for row in rows:
            key = (Hazard(row["hazard"]), Action(row["action"]))
            if key in cells:
                raise ValueError(f"Duplicate consequence cell: {key}")
            cells[key] = ConsequenceInterval(
                lower=float(row["safe_resolution_lower"]),
                median=float(row["safe_resolution_median"]),
                upper=float(row["safe_resolution_upper"]),
                severity_rank=float(row["severity_rank"]),
                confidence=float(row["confidence"]),
            )
        expected = {(hazard, action) for hazard in Hazard for action in Action}
        if set(cells) != expected:
            raise ValueError("Consequence registry is not a complete hazard-action matrix")
        return cls(versions.pop(), provenances.pop(), cells)

    def estimate(self, hazard: Hazard, action: Action) -> ActionEstimate:
        cell = self.cells[(hazard, action)]
        return ActionEstimate(
            survival_probability=cell.lower,
            severity=cell.severity_rank,
            burden=BURDEN[action],
            expected_latency_s=LATENCY[action],
            safe_resolution_lower=cell.lower,
            safe_resolution_median=cell.median,
            safe_resolution_upper=cell.upper,
            consequence_model_version=self.version,
        )


def interval_expected_estimate(
    item: DecisionInput,
    action: Action,
    model: IntervalConsequenceModel,
) -> ActionEstimate:
    """Evaluate a feasible action with the frozen robust policy semantics."""
    hazards = supported_hazards(item)
    uncertain = item.uncertainty_status != "confident" or len(hazards) != 1
    if uncertain:
        values = [model.estimate(hazard, action) for hazard in hazards]
        return ActionEstimate(
            survival_probability=min(value.safe_resolution_lower for value in values),
            severity=max(value.severity for value in values),
            burden=BURDEN[action],
            expected_latency_s=LATENCY[action],
            safe_resolution_lower=min(value.safe_resolution_lower for value in values),
            safe_resolution_median=min(value.safe_resolution_median for value in values),
            safe_resolution_upper=min(value.safe_resolution_upper for value in values),
            consequence_model_version=model.version,
        )
    if hazards == [Hazard.NORMAL]:
        probabilities = {Hazard.NORMAL: 1.0}
    else:
        probabilities = {
            Hazard(label): float(probability)
            for label, probability in item.level2_probabilities.items()
            if label in {hazard.value for hazard in ABNORMAL_HAZARDS}
        }
        if not probabilities:
            probabilities = {hazards[0]: 1.0}
    total = sum(probabilities.values()) or 1.0
    weighted = [
        (probability / total, model.estimate(hazard, action))
        for hazard, probability in probabilities.items()
    ]
    lower = sum(weight * value.safe_resolution_lower for weight, value in weighted)
    median = sum(weight * value.safe_resolution_median for weight, value in weighted)
    upper = sum(weight * value.safe_resolution_upper for weight, value in weighted)
    return ActionEstimate(
        survival_probability=lower,
        severity=sum(weight * value.severity for weight, value in weighted),
        burden=BURDEN[action],
        expected_latency_s=LATENCY[action],
        safe_resolution_lower=lower,
        safe_resolution_median=median,
        safe_resolution_upper=upper,
        consequence_model_version=model.version,
    )
