"""Summarize eligible probes as explicit numerators and denominators."""

from collections.abc import Sequence
from math import fsum
from typing import Literal

from pydantic import Field, JsonValue

from second_thought.application import dto
from second_thought.infrastructure.eval.artifacts import COUNT_METRICS, Ratio


class CalibrationPoint(dto.Contract):
    p: dto.Probability
    truth: bool


class Observation(dto.Contract):
    status: Literal["pass", "fail", "pending", "inconclusive"]
    reason: str | None = None
    observations: dict[str, JsonValue] = Field(default_factory=dict)
    expectations: dict[str, JsonValue] = Field(default_factory=dict)
    counts: dict[str, bool] = Field(default_factory=dict)
    calibration: CalibrationPoint | None = None
    turns: int = 0


class ProbeOutcome(Observation):
    index: int
    kind: str
    after_ops: int


class CaseOutcome(dto.Contract):
    id: str
    category: str
    policy: str
    applied_ops: int
    pending_ops: list[str]
    probes: list[ProbeOutcome]


def calibration(
    points: Sequence[CalibrationPoint],
) -> tuple[list[dto.CalibrationBin], Ratio, Ratio]:
    n_bins = 10
    members: list[list[CalibrationPoint]] = [[] for _ in range(n_bins)]
    for point in points:
        members[min(int(point.p * n_bins), n_bins - 1)].append(point)
    bins = [
        dto.CalibrationBin(
            low=index / n_bins,
            high=(index + 1) / n_bins,
            n=len(bucket),
            mean_confidence=fsum(item.p for item in bucket) / len(bucket) if bucket else 0,
            observed_frequency=sum(item.truth for item in bucket) / len(bucket) if bucket else 0,
        )
        for index, bucket in enumerate(members)
    ]
    ece = fsum(row.n * abs(row.mean_confidence - row.observed_frequency) for row in bins)
    brier = fsum((point.p - point.truth) ** 2 for point in points)
    return bins, Ratio.of(ece, len(points)), Ratio.of(brier, len(points))


def summarize(
    cases: Sequence[CaseOutcome],
) -> tuple[dict[str, Ratio], list[dto.CalibrationBin]]:
    probes = [probe for case in cases for probe in case.probes if probe.status != "pending"]
    counts = {}
    for metric in COUNT_METRICS:
        items = [probe.counts[metric] for probe in probes if metric in probe.counts]
        counts[metric] = Ratio.of(sum(items), len(items))
    bins, ece, brier = calibration(
        [probe.calibration for probe in probes if probe.calibration is not None]
    )
    return {
        **counts,
        "ece": ece,
        "brier": brier,
        "cost_usd_per_case": Ratio.of(
            0, sum(any(p.status != "pending" for p in c.probes) for c in cases)
        ),
        "llm_calls_per_turn": Ratio.of(0, sum(probe.turns for probe in probes)),
        "p50_latency_ms": Ratio(numerator=None, denominator=0, value=None),
        "p95_latency_ms": Ratio(numerator=None, denominator=0, value=None),
    }, bins
