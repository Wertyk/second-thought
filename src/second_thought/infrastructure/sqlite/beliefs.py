"""Read the ledger prefix and persist the value-free belief projection and transitions."""

import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby
from sqlite3 import Row
from typing import cast
from uuid import NAMESPACE_URL, uuid5

from second_thought.application import dto
from second_thought.application.ports.storage import LedgerClaim, LedgerEvent
from second_thought.application.use_cases.read_beliefs import BaselineFact, event_dto
from second_thought.domain.model.registry import AttributeSpec, Registry, ScopeKind
from second_thought.domain.services.beliefs import Candidate, Invalidation, age_days, project_slot
from second_thought.domain.services.cascade import Change
from second_thought.domain.services.forget_plan import in_category
from second_thought.domain.services.normalization import preferred_name_projection_keys
from second_thought.domain.services.provenance import ClaimOrigin
from second_thought.infrastructure.baseline.projection import SQLiteBaseline
from second_thought.infrastructure.sqlite.cascade import Snapshot, SQLiteCascade, country_changed
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis
from second_thought.infrastructure.sqlite.graph import render_graph
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger, claim_origin
from second_thought.infrastructure.sqlite.operations import SQLiteOperations

_CHANGE_THRESHOLD = 0.15


def _with_retirement(row: Row) -> ClaimOrigin:
    origin = claim_origin(row)
    if row["retired_at"] is None:
        return origin
    valid_to = from_millis(row["retired_at"])
    return replace(origin, valid_to=min(valid_to, origin.valid_to or valid_to))


type Scope = tuple[ScopeKind, str | None]


@dataclass(frozen=True, slots=True)
class _Slot:
    subject: str
    attribute: str
    scope: Scope


@dataclass(frozen=True, slots=True)
class _Time:
    valid_at: datetime
    tx_at: datetime
    before_event: str | None = None


@dataclass(frozen=True, slots=True)
class _Cause:
    kind: str
    id: str


@dataclass(frozen=True, slots=True)
class _Projected:
    scope: Scope
    candidate: Candidate
    belief: dto.Belief


def _ordered_beliefs(projection: Sequence[_Projected]) -> list[dto.Belief]:
    return sorted(
        (row.belief for row in projection),
        key=lambda row: (
            row.state == dto.BeliefState.REVOKED,
            row.state == dto.BeliefState.SUPERSEDED,
            any(flag.code == "announced" for flag in row.flags),
            -row.p,
            row.id,
        ),
    )


class SQLiteBeliefs:
    def __init__(  # noqa: PLR0913
        self,
        database: SQLiteDatabase,
        ledger: SQLiteLedger,
        registry: Registry,
        operations: SQLiteOperations,
        baseline: SQLiteBaseline,
        *,
        refresh_search: Callable[[str], bool] | None = None,
    ) -> None:
        self._database = database
        self._ledger = ledger
        self._registry = registry
        self._operations = operations
        self._cascade = SQLiteCascade(database, ledger, operations, registry)
        self._baseline = baseline
        self._refresh_search = refresh_search

    def record(
        self,
        event: LedgerEvent,
        claims: Sequence[LedgerClaim],
        now: datetime,
        *,
        resolution: bool = False,
        learn: bool = True,
    ) -> None:
        self._baseline.record(event, claims)
        self._record_effects(event, [claim.origin for claim in claims], resolution=resolution)
        if resolution and learn:
            for claim in claims:
                slot = _Slot(
                    claim.subject,
                    claim.origin.slot.attribute,
                    (claim.origin.slot.scope_kind, claim.origin.slot.scope_ref),
                )
                time = _Time(event.observed_at, event.recorded_at, before_event=event.id)
                prior, sources = self._resolution_inputs(slot, time)
                self._operations.learning.resolve(claim, prior, sources)
        attributes = {claim.origin.slot.attribute for claim in claims}
        if event.subject is not None:
            attributes.update(self._marks(event.id))
            for attribute in sorted(attributes):
                self._project(event.subject, attribute, _Time(now, now), _Cause("event", event.id))
        if claims and self._refresh_search is not None:
            self._refresh_search(event.id)

    def _record_effects(
        self,
        event: LedgerEvent,
        claims: Sequence[ClaimOrigin],
        *,
        resolution: bool = False,
    ) -> None:
        subject = event.subject
        if subject is None or event.request is None:
            return

        def project(
            attr: str,
            valid: datetime,
            tx: datetime,
            excluded_event: str | None,
        ) -> list[dto.Belief]:
            return self._project(subject, attr, _Time(valid, tx), excluded_event=excluded_event)

        with self._database.connection() as connection:
            if not connection.execute(
                "INSERT OR IGNORE INTO cascade_processed VALUES (?)",
                (event.id,),
            ).rowcount:
                return
            if resolution:
                connection.executemany(
                    "INSERT OR IGNORE INTO belief_resolutions VALUES (?)",
                    ((claim.claim_id,) for claim in claims if claim.slot.polarity == 1),
                )
            parent = event.request.meta.get("supersedes")
            if isinstance(parent, str) and parent != event.id:
                connection.execute(
                    """INSERT INTO graph_edges (src, rel, dst, origin)
                    SELECT ?, 'supersedes', ?, 'explicit'
                    WHERE EXISTS (
                        SELECT 1 FROM claims newer JOIN claims older
                            USING (subject_id, attribute, scope_kind, root_id)
                        WHERE newer.event_id = ? AND older.event_id = ?
                            AND newer.scope_ref IS older.scope_ref
                            AND newer.status = 'active' AND older.status = 'active'
                            AND newer.recorded_at >= older.recorded_at
                    )""",
                    (event.id, parent, event.id, parent),
                )
        self._cascade.seed_action(subject, event, project)
        for claim in claims:
            self._cascade_claim(subject, event, claim, project)

    def _cascade_claim(
        self,
        subject: str,
        event: LedgerEvent,
        claim: ClaimOrigin,
        project: Snapshot,
    ) -> None:
        if claim.slot.polarity != 1 or claim.provenance.parent_claim_id is not None:
            return
        attribute = claim.slot.attribute
        if not any(
            edge.attr == attribute
            for spec in self._registry.attributes.values()
            for edge in spec.depends_on
        ):
            return
        time = _Time(event.observed_at, event.recorded_at)
        slot = _Slot(subject, attribute, (claim.slot.scope_kind, claim.slot.scope_ref))
        rows = [
            row
            for row in self._claim_rows(subject, attribute, time)
            if (row["scope_kind"], row["scope_ref"]) == slot.scope
        ]
        spec = self._registry.attributes[attribute]
        prior = self._scope_beliefs(
            slot, [row for row in rows if row["event_id"] != event.id], spec, time
        )
        current = self._scope_beliefs(slot, rows, spec, time)
        before = next((b for b in prior if self._factual(b)), None)
        value = next(
            (b for b in current if b.id == self._identity(slot, claim.slot.value_key)),
            None,
        )
        if value is None or (before is not None and before.id == value.id):
            return
        if claim.provenance.basis == "intent" or (
            claim.valid_from is not None and claim.valid_from > claim.provenance.observed_at
        ):
            change: Change = "announced_change"
        elif before is None:
            return
        elif current[0].id == value.id or (
            value.p >= _CHANGE_THRESHOLD
            and not any(b.id == value.id and b.p >= _CHANGE_THRESHOLD for b in prior)
        ):
            change = "value_change"
        else:
            return
        marked, _ = self._cascade.apply(
            subject,
            event,
            claim,
            change,
            project,
            country_changed=country_changed(before.value if before else None, value.value, event),
        )
        if marked and change == "announced_change" and before is not None:
            self._write_announcement(claim, before)

    @staticmethod
    def _factual(belief: dto.Belief) -> bool:
        return belief.state not in {dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED} and all(
            flag.code != "announced" for flag in belief.flags
        )

    @staticmethod
    def _identity(slot: _Slot, key: bytes) -> str:
        identity = json.dumps([slot.subject, slot.attribute, *slot.scope, key.hex()])
        return uuid5(NAMESPACE_URL, identity).hex

    def _write_announcement(self, origin: ClaimOrigin, before: dto.Belief) -> None:
        with self._database.connection() as connection:
            for root in before.roots:
                connection.execute(
                    """INSERT OR IGNORE INTO graph_edges(src, rel, dst, origin)
                    SELECT ?, 'contradicts', claim_id, 'announced' FROM claims
                    WHERE event_id = ? AND attribute = ? AND root_id = ?""",
                    (origin.claim_id, root.event_id, before.attribute, root.id),
                )

    def _resolution_inputs(
        self, slot: _Slot, time: _Time
    ) -> tuple[list[dto.Belief], dict[str, set[str]]]:
        rows = [
            row
            for row in self._claim_rows(slot.subject, slot.attribute, time)
            if (row["scope_kind"], row["scope_ref"]) == slot.scope
        ]
        prior = [
            row.belief
            for row in self._scope(
                slot, rows, self._registry.attributes[slot.attribute], time, None
            )
            if row.belief.state not in {dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED}
        ]
        sources: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            origin = claim_origin(row)
            if origin.slot.polarity != 1 or origin.provenance.basis == "intent":
                continue
            key = self._identity(slot, origin.slot.value_key)
            if origin.provenance.basis == "presupposed":
                continue
            sources[key].update(
                relay
                for relay in (origin.provenance.source_type, *origin.provenance.relay_chain)
                if relay in self._registry.sources and relay != "inference_rule"
            )
        return prior, sources

    def _marks(self, event_id: str) -> list[str]:
        with self._database.connection() as connection:
            return [
                row[0]
                for row in connection.execute(
                    """SELECT DISTINCT i.attribute FROM invalidations i
                LEFT JOIN claims c ON c.claim_id = i.cause_claim_id
                WHERE coalesce(i.cause_event_id, c.event_id) = ? ORDER BY i.attribute""",
                    (event_id,),
                )
            ]

    def delta(self, event: LedgerEvent, now: datetime) -> dto.GraphDelta:
        subject = event.subject
        if subject is None:
            return dto.GraphDelta()
        marked = self._marks(event.id)
        attributes = set(marked) | {claim.attribute for claim in self._ledger.claims_for(event.id)}
        time = _Time(now, now)
        beliefs = [
            belief
            for attribute in sorted(attributes)
            for belief in self._project(subject, attribute, time)
        ]
        return dto.GraphDelta(
            changed_beliefs=beliefs,
            stale_marks=[
                attribute
                for attribute in marked
                if any(
                    b.attribute == attribute and b.state == dto.BeliefState.STALE for b in beliefs
                )
            ],
            paused_actions=sorted(self._cascade.action_dependencies(subject, event.id, now, now)),
        )

    def graph(self, subject: str, *, valid_at: datetime, tx_at: datetime) -> dto.GraphResponse:
        beliefs = [
            belief
            for _, attribute in self._slots(subject)
            for belief in self.snapshot(subject, attribute, valid_at=valid_at, tx_at=tx_at)
        ]
        return render_graph(
            self._database,
            self._ledger,
            self._operations,
            subject,
            valid_at,
            tx_at,
            beliefs,
        )

    @staticmethod
    def identity_for_claim(row: Row) -> str:
        slot = _Slot(row["subject_id"], row["attribute"], (row["scope_kind"], row["scope_ref"]))
        return SQLiteBeliefs._identity(slot, row["value_key"])

    def refresh(self, now: datetime) -> None:
        """Refresh time-sensitive opinions at an injected clock tick."""
        with self._database.transaction():
            for subject, attribute in self._slots():
                self._project(subject, attribute, _Time(now, now), _Cause("clock", now.isoformat()))

    def refresh_calibration(
        self, affected_beliefs: frozenset[str], *, outcomes_removed: bool
    ) -> tuple[int, int]:
        """Reproject outcome sources and confidences at their original resolution boundary."""
        with self._database.connection() as connection:
            outcomes = connection.execute(
                """SELECT o.outcome_id, o.source_types,
                    substr(o.outcome_id, instr(o.outcome_id, ':') + 1) AS belief_id,
                    c.claim_id, c.subject_id, c.attribute, c.scope_kind,
                    c.scope_ref, e.event_id, e.observed_at, e.recorded_at
                FROM outcomes o JOIN events e ON e.event_id = o.resolved_by
                JOIN claims c ON c.claim_id = substr(o.outcome_id, 1, instr(o.outcome_id, ':') - 1)
                ORDER BY e.recorded_at, e.rowid, c.claim_id"""
            ).fetchall()
            if not outcomes_removed and not any(
                row["belief_id"] in affected_beliefs for row in outcomes
            ):
                return 0, 0
            deleted = changed = 0
            for _, group in groupby(outcomes, key=lambda row: row["claim_id"]):
                first, *rest = group
                slot = _Slot(
                    first["subject_id"],
                    first["attribute"],
                    (first["scope_kind"], first["scope_ref"]),
                )
                time = _Time(
                    from_millis(first["observed_at"]),
                    from_millis(first["recorded_at"]),
                    before_event=first["event_id"],
                )
                prior, sources = self._resolution_inputs(slot, time)
                probabilities = {belief.id: belief.p for belief in prior}
                for row in (first, *rest):
                    outcome_id = row["outcome_id"]
                    belief_id = row["belief_id"]
                    affected = belief_id in affected_beliefs
                    if (p := probabilities.get(belief_id)) is None:
                        if affected:
                            deleted += connection.execute(
                                "DELETE FROM outcomes WHERE outcome_id = ?", (outcome_id,)
                            ).rowcount
                        continue
                    observed = (
                        json.dumps(sorted(sources.get(belief_id, ())))
                        if affected
                        else row["source_types"]
                    )
                    changed += connection.execute(
                        """UPDATE outcomes SET p_at_resolution = ?, source_types = ?
                        WHERE outcome_id = ? AND (p_at_resolution <> ? OR source_types <> ?)""",
                        (p, observed, outcome_id, p, observed),
                    ).rowcount
            return deleted, changed

    def retire_event(self, subject: str, event_id: str, now: datetime) -> None:
        """Close the event's claim intervals at the current valid and transaction time."""
        with self._database.transaction(), self._database.connection() as connection:
            attributes = connection.execute(
                """INSERT OR IGNORE INTO claim_retirements
                SELECT claim_id, ? FROM claims c
                WHERE subject_id = ? AND status = 'active'
                    AND observed_at <= ? AND coalesce(activated_at, recorded_at) <= ?
                    AND EXISTS (
                        SELECT 1 FROM claims matched WHERE matched.event_id = ?
                            AND matched.subject_id = c.subject_id
                            AND matched.attribute = c.attribute
                            AND matched.scope_kind = c.scope_kind
                            AND matched.scope_ref IS c.scope_ref
                            AND matched.value_key = c.value_key
                    )
                RETURNING (SELECT attribute FROM claims WHERE claim_id = claim_retirements.claim_id)
                """,
                (to_millis(now), subject, to_millis(now), to_millis(now), event_id),
            ).fetchall()
            for attribute in sorted({row[0] for row in attributes}):
                self._project(subject, attribute, _Time(now, now), _Cause("clock", now.isoformat()))

    def rebuild(self, now: datetime) -> None:
        """Rebuild both projections from the ledger, including existing S1 databases."""
        with self._database.transaction(), self._database.connection() as connection:
            events = connection.execute(
                """SELECT e.event_id FROM events e LEFT JOIN cascade_processed c USING (event_id)
                WHERE e.subject_id IS NOT NULL AND e.status = 'extracted' AND c.event_id IS NULL
                ORDER BY e.recorded_at, e.rowid"""
            ).fetchall()
            for row in events:
                if (event := self._ledger.get(row[0])) is None:
                    continue
                claims = connection.execute(
                    "SELECT * FROM claims WHERE event_id = ? AND status = 'active'",
                    (event.id,),
                )
                self._record_effects(event, [claim_origin(claim) for claim in claims])
            for subject, attribute in self._slots():
                self._project(
                    subject, attribute, _Time(now, now), _Cause("rebuild", now.isoformat())
                )

    def _slots(self, subject: str | None = None) -> list[tuple[str, str]]:
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT subject_id, attribute FROM claims WHERE (? IS NULL OR subject_id = ?)
                UNION SELECT subject_id, attribute FROM beliefs WHERE (? IS NULL OR subject_id = ?)
                ORDER BY subject_id, attribute""",
                (subject, subject, subject, subject),
            )
            return [
                (row["subject_id"], row["attribute"])
                for row in rows
                if row["attribute"] in self._registry.attributes
            ]

    def baseline(self, subject: str, attribute: str) -> BaselineFact | None:
        return self._baseline.fact(subject, attribute)

    def baseline_events(self, subject: str) -> dict[str, dto.EventRequest]:
        return self._baseline.events(subject)

    def events(
        self, subject: str, tx_at: datetime, attribute: str | None = None
    ) -> list[dto.Event]:
        return [
            event_dto(event) for event in self._ledger.subject_events(subject, tx_at, attribute)
        ]

    def purpose_allowed(
        self, subject: str, purpose: dto.Purpose, *, valid_at: datetime, tx_at: datetime
    ) -> bool:
        return self._ledger.purpose_allowed(
            self._registry, subject, purpose, valid_at=valid_at, tx_at=tx_at
        )

    def current(
        self, subject: str, now: datetime, attribute: str | None = None
    ) -> list[dto.Belief]:
        with self._database.transaction():
            slots = [(subject, attribute)] if attribute is not None else self._slots(subject)
            return [
                belief
                for owner, name in slots
                for belief in self._project(
                    owner, name, _Time(now, now), _Cause("refresh", now.isoformat())
                )
            ]

    def snapshot(
        self, subject: str, attribute: str, *, valid_at: datetime, tx_at: datetime
    ) -> list[dto.Belief]:
        return self._project(subject, attribute, _Time(valid_at, tx_at))

    def _claim_rows(
        self,
        subject: str,
        attribute: str,
        time: _Time,
        excluded_event: str | None = None,
    ) -> list[Row]:
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT c.*, e.capture_purposes, e.rowid AS event_order, r.valid_to AS retired_at,
                    br.claim_id IS NOT NULL AS resolution
                FROM claims c JOIN deks d ON d.dek_id = c.dek_id
                JOIN events e ON e.event_id = c.event_id
                LEFT JOIN belief_resolutions br USING (claim_id)
                LEFT JOIN claim_retirements r ON r.claim_id = c.claim_id AND r.valid_to <= ?
                WHERE c.subject_id = ? AND c.attribute = ?
                    AND c.recorded_at <= ? AND coalesce(c.activated_at, c.recorded_at) <= ?
                    AND (e.status = 'extracted' OR EXISTS (
                        SELECT 1 FROM redacted_evidence r WHERE r.claim_id = c.claim_id
                    )) AND c.status = 'active'
                    AND (? IS NULL OR c.event_id != ?)
                    AND (? IS NULL OR c.recorded_at < ? OR
                        e.rowid < (SELECT rowid FROM events WHERE event_id = ?))
                ORDER BY c.observed_at, c.recorded_at, e.rowid, c.claim_id""",
                (
                    to_millis(time.tx_at),
                    subject,
                    attribute,
                    to_millis(time.tx_at),
                    to_millis(time.tx_at),
                    excluded_event,
                    excluded_event,
                    time.before_event,
                    to_millis(time.tx_at),
                    time.before_event,
                ),
            ).fetchall()
            return cast("list[Row]", rows)

    def _project(
        self,
        subject: str,
        attribute: str,
        time: _Time,
        cause: _Cause | None = None,
        *,
        excluded_event: str | None = None,
    ) -> list[dto.Belief]:
        spec = self._registry.attributes[attribute]
        claims_by_scope: dict[Scope, list[Row]] = defaultdict(list)
        for row in self._claim_rows(subject, attribute, time, excluded_event):
            claims_by_scope[row["scope_kind"], row["scope_ref"]].append(row)

        projection = [
            result
            for scope, claims in claims_by_scope.items()
            for result in self._scope(_Slot(subject, attribute, scope), claims, spec, time, cause)
        ]
        if cause is not None:
            self._persist(subject, attribute, projection, time, cause)
        return _ordered_beliefs(projection)

    def _scope_beliefs(
        self, slot: _Slot, rows: list[Row], spec: AttributeSpec, time: _Time
    ) -> list[dto.Belief]:
        return _ordered_beliefs(self._scope(slot, rows, spec, time, None))

    def _scope(
        self, slot: _Slot, rows: list[Row], spec: AttributeSpec, time: _Time, cause: _Cause | None
    ) -> list[_Projected]:
        claims = {row["claim_id"]: row for row in rows}
        visible = {
            row["value_key"]: row for row in rows if row["observed_at"] <= to_millis(time.valid_at)
        }
        revoked: frozenset[bytes] = frozenset()
        values = {
            key: self._ledger.read_claim(row).value
            for key, row in visible.items()
            if key not in revoked
        }
        origins = [_with_retirement(row) for row in rows]
        resolutions = frozenset(row["claim_id"] for row in rows if row["resolution"])
        aliases = (
            preferred_name_projection_keys(origins, values, time.valid_at, resolutions)
            if slot.attribute == "preferred_name"
            else {}
        )
        base_rates = {
            key: spec.domain.base_rates.get(str(value).lower(), 1 / len(spec.domain.values))
            for key, value in values.items()
            if spec.domain.kind == "closed"
        }
        announcements = frozenset(
            row["claim_id"]
            for row in rows
            if row["basis"] == "intent"
            and row["observed_at"] <= to_millis(time.valid_at)
            and self._marks(row["event_id"])
        )
        result = project_slot(
            [
                replace(origin, slot=replace(origin.slot, value_key=aliases[key]))
                if (key := origin.slot.value_key) in aliases
                else origin
                for origin in origins
            ],
            self._operations.learning.registry(time.tx_at, before_event=time.before_event),
            spec,
            now=time.valid_at,
            base_rates=base_rates,
            invalidations=self._invalidations(slot, time, rows),
            revoked=revoked,
            resolutions=resolutions,
            announced_changes=announcements,
            action_derived=frozenset(
                row["claim_id"]
                for row in rows
                if announcements
                and row["root_id"] == "sor:orders"
                and self._cascade.order_action(self._root_source(row)["event_id"]) is not None
            ),
        )
        if cause is not None:
            self._write_conflicts(result.conflicts, claims)
        return [
            _Projected(
                slot.scope,
                candidate,
                self._belief(
                    slot,
                    spec,
                    _Rendered(candidate, values.get(candidate.key), claims, aliases),
                    time,
                ),
            )
            for candidate in result.candidates
        ]

    def _invalidations(
        self, slot: _Slot, time: _Time, claims: list[Row]
    ) -> dict[bytes | None, Invalidation]:
        tx_at = to_millis(time.tx_at)
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT i.value_key, i.reason, i.cause_observed_at, i.recorded_at,
                    e.event_id, e.rowid AS cause_order
                FROM invalidations i LEFT JOIN claims c ON i.cause_claim_id = c.claim_id
                LEFT JOIN events e ON coalesce(i.cause_event_id, c.event_id) = e.event_id
                WHERE i.subject_id = ? AND i.attribute = ? AND i.scope_kind = ? AND i.scope_ref IS ?
                    AND i.recorded_at <= ? AND i.cause_observed_at <= ?
                    AND (i.cleared_at IS NULL OR i.cleared_at > ?)
                ORDER BY i.cause_observed_at, i.recorded_at, i.invalidation_id""",
                (slot.subject, slot.attribute, *slot.scope, tx_at, to_millis(time.valid_at), tx_at),
            )
            result: dict[bytes | None, Invalidation] = {}
            orders = {
                claim["claim_id"]: self._cascade.order_action(claim["event_id"])
                for claim in claims
                if claim["root_id"] == "sor:orders"
            }
            for row in rows:
                observed = from_millis(row["cause_observed_at"])
                actions = (
                    self._cascade.action_dependencies(
                        slot.subject, row["event_id"], observed, from_millis(row["recorded_at"])
                    )
                    if orders and row["event_id"]
                    else set()
                )
                result[row["value_key"]] = Invalidation(
                    observed,
                    row["reason"],
                    row["event_id"],
                    frozenset(claim for claim, action in orders.items() if action in actions),
                    frozenset(
                        claim["claim_id"]
                        for claim in claims
                        if row["cause_order"] is not None
                        and claim["observed_at"] == row["cause_observed_at"]
                        and claim["event_order"] < row["cause_order"]
                    ),
                )
            return result

    def _write_conflicts(
        self, conflicts: Sequence[tuple[str, str]], claims: dict[str, Row]
    ) -> None:
        with self._database.connection() as connection:
            for pair in conflicts:
                prior, later = sorted(pair, key=lambda key: claims[key]["event_order"])
                connection.execute(
                    """INSERT INTO graph_edges(src, rel, dst, origin)
                    VALUES (?, 'contradicts', ?, 'explicit') ON CONFLICT DO NOTHING""",
                    (later, prior),
                )

    def conflicts(self, event_id: str) -> list[dto.Conflict]:
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT g.src, g.dst FROM graph_edges g JOIN claims c ON c.claim_id = g.src
                WHERE g.rel = 'contradicts' AND g.origin = 'explicit' AND c.event_id = ?
                ORDER BY g.src, g.dst""",
                (event_id,),
            ).fetchall()
            result = []
            for edge in rows:
                pair = [
                    self._ledger.read_claim(row)
                    for row in connection.execute(
                        """SELECT c.* FROM claims c JOIN deks d ON d.dek_id = c.dek_id
                        WHERE claim_id IN (?, ?) ORDER BY claim_id = ?""",
                        (edge["src"], edge["dst"], edge["src"]),
                    )
                ]
                if not pair or pair[0].id != edge["dst"] or pair[-1].id != edge["src"]:
                    continue
                prior, proposed = pair
                result.append(
                    dto.Conflict(
                        attribute=proposed.attribute,
                        prior_value=prior.value,
                        proposed_value=proposed.value,
                        reason="independent_overlapping_claims",
                    )
                )
            return result

    def _belief(
        self, slot: _Slot, spec: AttributeSpec, rendered: _Rendered, time: _Time
    ) -> dto.Belief:
        candidate = rendered.candidate
        flags = []
        if candidate.announced:
            flags.append(
                dto.BeliefFlag(
                    code="announced",
                    reason="Announced change",
                    alternative=rendered.value,
                )
            )
        if candidate.invalidation is not None:
            flags.append(
                dto.BeliefFlag(
                    code="invalidation",
                    reason=candidate.invalidation.reason,
                    event_id=candidate.invalidation.event_id,
                )
            )
        flags.extend(
            dto.BeliefFlag(
                code="opposing_evidence",
                reason="Evidence denies this value",
                event_id=self._root_source(rendered.claims[evidence.claim.claim_id])["event_id"],
            )
            for evidence in candidate.opposing_roots
        )
        roots = [
            self._root(evidence.claim.claim_id, evidence.mass, rendered.claims)
            for evidence in candidate.roots
        ]
        with self._database.connection() as connection:
            restricted = {
                row["purpose"]
                for row in connection.execute(
                    """SELECT category, purpose FROM restrictions
                    WHERE subject_id = ? AND lifted_at IS NULL""",
                    (slot.subject,),
                )
                if in_category(spec.category, row["category"]) or slot.attribute == row["category"]
            }
        captured = {
            purpose
            for row in rendered.claims.values()
            if rendered.aliases.get(row["value_key"], row["value_key"]) == candidate.key
            and row["polarity"] == 1
            and row["observed_at"] <= to_millis(time.valid_at)
            for purpose in json.loads(row["capture_purposes"])
        }
        purposes = [
            dto.Purpose(purpose)
            for purpose in spec.allowed_purposes
            if purpose in captured
            and purpose not in restricted
            and self.purpose_allowed(
                slot.subject, dto.Purpose(purpose), valid_at=time.valid_at, tx_at=time.tx_at
            )
        ]
        return dto.Belief(
            id=self._identity(slot, candidate.key),
            subject=slot.subject,
            attribute=slot.attribute,
            category=spec.category,
            value=rendered.value,
            scope_kind=slot.scope[0],
            scope_ref=slot.scope[1],
            state=dto.BeliefState(candidate.state),
            b=candidate.b,
            d=candidate.d,
            u=candidate.u,
            a=candidate.a,
            p=candidate.p,
            mentions=candidate.mentions,
            independent_roots=len(roots),
            roots=roots,
            freshness=dto.Freshness(
                age_days=age_days(candidate.freshest, time.valid_at),
                half_life_days=spec.half_life_days,
            ),
            flags=flags,
            purpose_ok=bool(purposes),
            purposes=purposes,
            would_change_my_mind=[],
        )

    def _root_source(self, row: Row) -> Row:
        source = row
        parent = row["parent_claim_id"]
        with self._database.connection() as connection:
            while parent is not None:
                ancestor = connection.execute(
                    """SELECT c.* FROM claims c JOIN deks d ON d.dek_id = c.dek_id
                    WHERE c.claim_id = ? AND c.root_id = ?""",
                    (parent, row["root_id"]),
                ).fetchone()
                if ancestor is None:
                    break
                source = cast("Row", ancestor)
                parent = source["parent_claim_id"]
        return source

    def _root(self, claim_id: str, mass: float, claims: dict[str, Row]) -> dto.EvidenceRoot:
        row = claims[claim_id]
        source = self._root_source(row)
        event = self._ledger.get(source["event_id"])
        request = event.request if event else None
        return dto.EvidenceRoot(
            id=row["root_id"],
            who=request.who if request else "redacted",
            channel=request.channel if request else "shredded",
            kind=row["root_kind"],
            basis=row["basis"],
            observed_at=from_millis(row["observed_at"]),
            verified=request.verified if request else False,
            weight=mass / (mass + self._registry.parameters.w),
            event_id=source["event_id"],
        )

    def _persist(
        self, subject: str, attribute: str, projection: list[_Projected], time: _Time, cause: _Cause
    ) -> None:
        valid_at, tx_at = to_millis(time.valid_at), to_millis(time.tx_at)
        with self._database.connection() as connection:
            before = {
                row["belief_id"]: row
                for row in connection.execute(
                    """SELECT belief_id, state, p FROM beliefs
                    WHERE subject_id = ? AND attribute = ?""",
                    (subject, attribute),
                )
            }
            connection.execute(
                "DELETE FROM beliefs WHERE subject_id = ? AND attribute = ?",
                (subject, attribute),
            )
            for row in projection:
                belief, candidate = row.belief, row.candidate
                connection.execute(
                    """INSERT INTO beliefs(belief_id, subject_id, attribute, scope_kind, scope_ref,
                    value_key, b, d, u, a, p, ev_pos, ev_neg, n_mentions, n_roots, roots, state,
                    reasons, valid_from, valid_to, announced, computed_for, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        belief.id,
                        subject,
                        attribute,
                        *row.scope,
                        candidate.key,
                        belief.b,
                        belief.d,
                        belief.u,
                        belief.a,
                        belief.p,
                        candidate.positive,
                        candidate.negative,
                        belief.mentions,
                        belief.independent_roots,
                        json.dumps(
                            [
                                {"id": root.id, "event_id": root.event_id, "weight": root.weight}
                                for root in belief.roots
                            ]
                        ),
                        belief.state,
                        json.dumps([flag.code for flag in belief.flags]),
                        to_millis(candidate.valid_from)
                        if candidate.valid_from is not None
                        else None,
                        to_millis(candidate.valid_to) if candidate.valid_to is not None else None,
                        candidate.announced,
                        valid_at,
                        tx_at,
                    ),
                )
                previous = before.get(belief.id)
                if previous is None or previous["state"] != belief.state:
                    connection.execute(
                        """INSERT INTO belief_events(belief_id, from_state, to_state, p_before,
                        p_after, cause_kind, cause_id, recorded_at, sim_t)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            belief.id,
                            previous["state"] if previous is not None else None,
                            belief.state,
                            previous["p"] if previous is not None else None,
                            belief.p,
                            cause.kind,
                            cause.id,
                            tx_at,
                            valid_at,
                        ),
                    )


@dataclass(frozen=True, slots=True)
class _Rendered:
    candidate: Candidate
    value: dto.JsonValue
    claims: dict[str, Row]
    aliases: dict[bytes, bytes]
