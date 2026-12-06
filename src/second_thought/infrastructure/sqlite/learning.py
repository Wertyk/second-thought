"""Append reliability versions and calibration outcomes for resolved beliefs."""

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from math import sqrt

from second_thought.application import dto
from second_thought.application.ports.storage import LedgerClaim
from second_thought.domain.model.registry import Registry, SourceSpec
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis

_BINS = 10
_Z90 = 1.644854


class SQLiteLearning:
    def __init__(self, database: SQLiteDatabase, registry: Registry) -> None:
        self._db = database
        self._registry = registry

    def registry(self, at: datetime) -> Registry:
        return replace(self._registry, sources=self._sources(at))

    def _sources(self, at: datetime) -> dict[str, SourceSpec]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """SELECT * FROM source_reliability WHERE recorded_at <= ?
                ORDER BY recorded_at, rowid""",
                (to_millis(at),),
            )
            return dict(self._registry.sources) | {
                row["source_type"]: SourceSpec(row["alpha"], row["beta"]) for row in rows
            }

    def resolve(
        self, claim: LedgerClaim, prior: Sequence[dto.Belief], sources: Mapping[str, set[str]]
    ) -> None:
        now = claim.recorded_at
        current = self._sources(now)
        updates: dict[str, set[bool]] = defaultdict(set)
        with self._db.connection() as connection:
            for belief in prior:
                if belief.state in {dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED}:
                    continue
                agrees = belief.value == claim.value
                observed = sources.get(belief.id, set())
                connection.execute(
                    "INSERT OR IGNORE INTO outcomes VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        f"{claim.origin.claim_id}:{belief.id}",
                        belief.p,
                        belief.attribute,
                        json.dumps(sorted(observed)),
                        int(agrees),
                        claim.event_id,
                    ),
                )
                for source in observed:
                    updates[source].add(agrees)
            for source, results in updates.items():
                # One contribution per source and per resolved slot. Conflicting
                # assertions from the same source count as one disagreement.
                params = current.get(source, SourceSpec(1, 1))
                agrees = results == {True}
                connection.execute(
                    "INSERT OR IGNORE INTO source_reliability VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        source,
                        "*",
                        params.alpha + agrees,
                        params.beta + (not agrees),
                        to_millis(now),
                        claim.origin.claim_id,
                    ),
                )

    def calibration(self, now: datetime) -> dto.CalibrationResponse:
        sources = []
        for source, spec in sorted(self._sources(now).items()):
            total = spec.alpha + spec.beta
            mean = spec.alpha / total
            half = _Z90 * sqrt(mean * (1 - mean) / (total + 1))
            prior = self._registry.sources.get(source, SourceSpec(1, 1))
            sources.append(
                dto.SourceReliability(
                    source=source,
                    alpha=spec.alpha,
                    beta=spec.beta,
                    mean=mean,
                    interval_90=(max(0, mean - half), min(1, mean + half)),
                    n=round(total - prior.alpha - prior.beta),
                )
            )
        with self._db.connection() as connection:
            results = connection.execute(
                """SELECT o.p_at_resolution, o.outcome FROM outcomes o
                JOIN events e ON e.event_id = o.resolved_by WHERE e.recorded_at <= ?""",
                (to_millis(now),),
            ).fetchall()
        bins = []
        for index in range(_BINS):
            members = [row for row in results if min(int(row[0] * _BINS), _BINS - 1) == index]
            count = len(members)
            bins.append(
                dto.CalibrationBin(
                    low=index / _BINS,
                    high=(index + 1) / _BINS,
                    n=count,
                    mean_confidence=sum(row[0] for row in members) / count if count else 0,
                    observed_frequency=sum(row[1] for row in members) / count if count else 0,
                )
            )
        n = len(results)
        series = dto.CalibrationSeries(
            agent=dto.Agent.SECOND_THOUGHT,
            bins=bins,
            ece=sum(row.n * abs(row.mean_confidence - row.observed_frequency) for row in bins) / n
            if n
            else 0,
            brier=sum((row[0] - row[1]) ** 2 for row in results) / n if n else 0,
        )
        return dto.CalibrationResponse(series=[series], sources=sources, synthetic=False)
