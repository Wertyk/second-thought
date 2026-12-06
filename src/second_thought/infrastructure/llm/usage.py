"""In-memory counters for an isolated model evaluation."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from second_thought.application import dto


class LiveAccounting(dto.Contract):
    live_calls: int
    json_failures: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_samples_ms: list[int]


@dataclass
class ModelUsage:
    requests: Counter[str] = field(default_factory=Counter)
    live_calls: int = 0
    replay_hits: int = 0
    misses: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)
    json_failures: int = 0
    fallbacks: int = 0
    latency_samples_ms: list[int] = field(default_factory=list)

    def add(self, other: ModelUsage) -> None:
        self.requests.update(other.requests)
        self.live_calls += other.live_calls
        self.replay_hits += other.replay_hits
        self.misses += other.misses
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cost += other.cost
        self.json_failures += other.json_failures
        self.fallbacks += other.fallbacks
        self.latency_samples_ms.extend(other.latency_samples_ms)

    def accounting(self) -> LiveAccounting | None:
        if not self.live_calls:
            return None
        return LiveAccounting(
            live_calls=self.live_calls,
            json_failures=self.json_failures,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            estimated_cost_usd=float(self.cost),
            latency_samples_ms=self.latency_samples_ms,
        )

    def summary(self) -> dict[str, object]:
        return {
            "calls": self.requests.total(),
            "calls_by_prompt": dict(self.requests),
            "live_calls": self.live_calls,
            "replay_hits": self.replay_hits,
            "misses": self.misses,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "estimated_cost_usd": float(self.cost),
            "json_failures": self.json_failures,
            "fallbacks": self.fallbacks,
        }
