"""Summarize eligible probes as explicit numerators and denominators."""

from collections.abc import Sequence
from math import ceil, fsum
from typing import Literal

from pydantic import Field, JsonValue

from second_thought.application import dto
from second_thought.infrastructure.eval.artifacts import OWN_COUNT_METRICS, Ratio
from second_thought.infrastructure.llm.usage import LiveAccounting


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
    llm_calls: int = 0
    setup_llm_calls: int | None = None
    live_attempts: int | None = None
    accounting: LiveAccounting | None = None


def aggregate_accounting(cases: Sequence[CaseOutcome]) -> LiveAccounting | None:
    measured = [case.accounting for case in cases if case.accounting is not None]
    if not measured:
        return None
    return LiveAccounting(
        live_calls=sum(row.live_calls for row in measured),
        json_failures=sum(row.json_failures for row in measured),
        input_tokens=sum(row.input_tokens for row in measured),
        output_tokens=sum(row.output_tokens for row in measured),
        estimated_cost_usd=fsum(row.estimated_cost_usd for row in measured),
        latency_samples_ms=[sample for row in measured for sample in row.latency_samples_ms],
    )


def _percentile(samples: Sequence[int], percentile: float) -> Ratio:
    if not samples:
        return Ratio(numerator=None, denominator=0, value=None)
    return Ratio(
        numerator=None, denominator=len(samples), value=samples[ceil(len(samples) * percentile) - 1]
    )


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
    for metric in OWN_COUNT_METRICS:
        items = [probe.counts[metric] for probe in probes if metric in probe.counts]
        counts[metric] = Ratio.of(sum(items), len(items))
    bins, ece, brier = calibration(
        [probe.calibration for probe in probes if probe.calibration is not None]
    )
    accounting = aggregate_accounting(cases)
    samples = sorted(accounting.latency_samples_ms) if accounting is not None else []
    turn_calls = (
        Ratio.of(
            sum(case.llm_calls - (case.setup_llm_calls or 0) for case in cases),
            sum(probe.turns for probe in probes),
        )
        if all(case.setup_llm_calls is not None for case in cases)
        else Ratio(numerator=None, denominator=0, value=None)
    )
    return {
        **counts,
        "ece": ece,
        "brier": brier,
        "llm_calls_per_turn": turn_calls,
        "cost_per_case_usd": Ratio.of(accounting.estimated_cost_usd, len(cases))
        if accounting
        else Ratio(numerator=None, denominator=0, value=None),
        "json_failure_rate": Ratio.of(accounting.json_failures, accounting.live_calls)
        if accounting
        else Ratio(numerator=None, denominator=0, value=None),
        "p50_latency_ms": _percentile(samples, 0.5),
        "p95_latency_ms": _percentile(samples, 0.95),
    }, bins
