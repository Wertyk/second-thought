"""Derive source reliability and calibration from attributable resolution outcomes."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from math import sqrt

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.domain.model.registry import Registry, SourceSpec
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis

_BINS = 10
_Z90 = 1.644854


class SQLiteLearning:
    def __init__(self, database: SQLiteDatabase, registry: Registry) -> None:
        self._db = database
        self._registry = registry

    def registry(self, at: datetime, *, before_event: str | None = None) -> Registry:
        return replace(self._registry, sources=self._sources(at, before_event=before_event))

    def _sources(self, at: datetime, *, before_event: str | None = None) -> dict[str, SourceSpec]:
        tick = to_millis(at)
        with self._db.connection() as connection:
            # One observation per resolution claim and source. If that source
            # backed conflicting candidates, a disagreement takes precedence.
            rows = connection.execute(
                """WITH contributions AS (
                    SELECT s.value AS source, min(o.outcome) AS agrees
                    FROM outcomes o JOIN events e ON e.event_id = o.resolved_by
                    CROSS JOIN json_each(o.source_types) s
                    WHERE e.recorded_at < ? OR (e.recorded_at = ? AND
                        (? IS NULL OR e.rowid < (SELECT rowid FROM events WHERE event_id = ?)))
                    GROUP BY substr(o.outcome_id, 1, instr(o.outcome_id, ':') - 1), s.value
                )
                SELECT source, sum(agrees) AS alpha, sum(1 - agrees) AS beta
                FROM contributions GROUP BY source""",
                (tick, tick, before_event, before_event),
            )
            sources = dict(self._registry.sources)
            for source, alpha, beta in rows:
                prior = self._registry.sources.get(source, SourceSpec(1, 1))
                sources[source] = SourceSpec(prior.alpha + alpha, prior.beta + beta)
            return sources

    def resolve(
        self,
        claim_id: str,
        event_id: str,
        value: JsonValue,
        prior: Sequence[dto.Belief],
        sources: Mapping[str, set[str]],
    ) -> tuple[int, int]:
        rows = [
            (
                f"{claim_id}:{belief.id}",
                belief.p,
                belief.attribute,
                json.dumps(sorted(sources.get(belief.id, ()))),
                int(belief.value == value),
                event_id,
            )
            for belief in prior
        ]
        with self._db.connection() as connection:
            deleted = connection.execute(
                """DELETE FROM outcomes
                WHERE substr(outcome_id, 1, instr(outcome_id, ':') - 1) = ?
                AND outcome_id NOT IN (SELECT value FROM json_each(?))""",
                (claim_id, json.dumps([row[0] for row in rows])),
            ).rowcount
            changed = connection.executemany(
                """INSERT INTO outcomes VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(outcome_id) DO UPDATE SET
                    p_at_resolution = excluded.p_at_resolution,
                    source_types = excluded.source_types,
                    outcome = excluded.outcome,
                    resolved_by = excluded.resolved_by
                WHERE outcomes.p_at_resolution <> excluded.p_at_resolution
                    OR outcomes.source_types <> excluded.source_types
                    OR outcomes.outcome <> excluded.outcome
                    OR outcomes.resolved_by <> excluded.resolved_by""",
                rows,
            ).rowcount
            return deleted, changed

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
