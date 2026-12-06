"""Read the ledger prefix and persist the value-free belief projection and transitions."""

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from sqlite3 import Row
from uuid import NAMESPACE_URL, uuid5

from second_thought.application import dto
from second_thought.application.ports.storage import LedgerClaim, LedgerEvent
from second_thought.application.use_cases.read_beliefs import BaselineFact, event_dto
from second_thought.domain.model.registry import AttributeSpec, Registry
from second_thought.domain.services.beliefs import Candidate, Invalidation, age_days, project_slot
from second_thought.infrastructure.baseline.projection import SQLiteBaseline
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger, claim_origin

type Scope = tuple[str, str | None]


@dataclass(frozen=True, slots=True)
class _Slot:
    subject: str
    attribute: str
    scope: Scope


@dataclass(frozen=True, slots=True)
class _Time:
    valid_at: datetime
    tx_at: datetime


@dataclass(frozen=True, slots=True)
class _Cause:
    kind: str
    id: str


@dataclass(frozen=True, slots=True)
class _Projected:
    scope: Scope
    candidate: Candidate
    belief: dto.Belief


class SQLiteBeliefs:
    def __init__(self, database: SQLiteDatabase, ledger: SQLiteLedger, registry: Registry) -> None:
        self._database = database
        self._ledger = ledger
        self._registry = registry
        self._baseline = SQLiteBaseline(database, ledger)

    def record(self, event: LedgerEvent, claims: Sequence[LedgerClaim], now: datetime) -> None:
        """Update only the affected slots inside the ledger's extraction transaction."""
        for subject, attribute in sorted(
            {(claim.subject, claim.origin.slot.attribute) for claim in claims}
        ):
            self._project(subject, attribute, _Time(now, now), _Cause("event", event.id))
            self._baseline.project(subject, attribute)

    def refresh(self, now: datetime) -> None:
        """Refresh time-sensitive opinions at an injected clock tick."""
        with self._database.transaction():
            for subject, attribute in self._slots():
                self._project(subject, attribute, _Time(now, now), _Cause("clock", now.isoformat()))

    def rebuild(self, now: datetime) -> None:
        """Rebuild both projections from the ledger, including existing S1 databases."""
        with self._database.transaction():
            for subject, attribute in self._slots():
                self._project(
                    subject, attribute, _Time(now, now), _Cause("rebuild", now.isoformat())
                )
                self._baseline.project(subject, attribute)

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

    def events(
        self, subject: str, tx_at: datetime, attribute: str | None = None
    ) -> list[dto.Event]:
        return [
            event_dto(event) for event in self._ledger.subject_events(subject, tx_at, attribute)
        ]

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

    def _project(
        self, subject: str, attribute: str, time: _Time, cause: _Cause | None = None
    ) -> list[dto.Belief]:
        spec = self._registry.attributes[attribute]
        claims_by_scope: dict[Scope, list[Row]] = defaultdict(list)
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT c.*, e.rowid AS event_order FROM claims c
                JOIN deks d ON d.dek_id = c.dek_id
                JOIN events e ON e.event_id = c.event_id
                WHERE c.subject_id = ? AND c.attribute = ? AND c.recorded_at <= ?
                    AND e.status = 'extracted' AND c.status = 'active'
                ORDER BY c.observed_at, c.recorded_at, e.rowid, c.claim_id""",
                (subject, attribute, to_millis(time.tx_at)),
            )
            for row in rows:
                claims_by_scope[row["scope_kind"], row["scope_ref"]].append(row)

        projection = [
            result
            for scope, claims in claims_by_scope.items()
            for result in self._scope(_Slot(subject, attribute, scope), claims, spec, time, cause)
        ]
        if cause is not None:
            self._persist(subject, attribute, projection, time, cause)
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

    def _scope(
        self, slot: _Slot, rows: list[Row], spec: AttributeSpec, time: _Time, cause: _Cause | None
    ) -> list[_Projected]:
        claims = {row["claim_id"]: row for row in rows}
        visible = {
            row["value_key"]: row for row in rows if row["observed_at"] <= to_millis(time.valid_at)
        }
        revoked = self._revoked(slot, spec, visible)
        values = {
            key: self._ledger.read_claim(row).value
            for key, row in visible.items()
            if key not in revoked
        }
        base_rates = {
            key: spec.domain.base_rates.get(str(value).lower(), 1 / len(spec.domain.values))
            for key, value in values.items()
            if spec.domain.kind == "closed"
        }
        result = project_slot(
            [claim_origin(row) for row in rows],
            self._registry,
            spec,
            now=time.valid_at,
            base_rates=base_rates,
            invalidations=self._invalidations(slot, time),
            revoked=revoked,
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
                    _Rendered(candidate, values.get(candidate.key), claims),
                    time.valid_at,
                ),
            )
            for candidate in result.candidates
        ]

    def _invalidations(self, slot: _Slot, time: _Time) -> dict[bytes | None, Invalidation]:
        tx_at = to_millis(time.tx_at)
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT i.value_key, i.reason, i.cause_observed_at, c.event_id
                FROM invalidations i LEFT JOIN claims c ON i.cause_claim_id = c.claim_id
                WHERE i.subject_id = ? AND i.attribute = ? AND i.scope_kind = ? AND i.scope_ref IS ?
                    AND i.recorded_at <= ? AND (i.cleared_at IS NULL OR i.cleared_at > ?)
                ORDER BY i.cause_observed_at, i.recorded_at, i.invalidation_id""",
                (slot.subject, slot.attribute, *slot.scope, tx_at, tx_at),
            )
            return {
                row["value_key"]: Invalidation(
                    from_millis(row["cause_observed_at"]), row["reason"], row["event_id"]
                )
                for row in rows
            }

    def _revoked(
        self, slot: _Slot, spec: AttributeSpec, visible: dict[bytes, Row]
    ) -> frozenset[bytes]:
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT value_hmac FROM tombstones WHERE subject_id = ?
                AND (attribute = ? OR (attribute IS NULL AND category = ?))""",
                (slot.subject, slot.attribute, spec.category),
            ).fetchall()
        values = {row["value_hmac"] for row in rows}
        return frozenset(visible if None in values else visible.keys() & values)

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
        self, slot: _Slot, spec: AttributeSpec, rendered: _Rendered, now: datetime
    ) -> dto.Belief:
        candidate = rendered.candidate
        identity = json.dumps([slot.subject, slot.attribute, *slot.scope, candidate.key.hex()])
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
        roots = [
            self._root(evidence.claim.claim_id, evidence.mass, rendered.claims)
            for evidence in candidate.roots
        ]
        return dto.Belief(
            id=uuid5(NAMESPACE_URL, identity).hex,
            subject=slot.subject,
            attribute=slot.attribute,
            category=spec.category,
            value=rendered.value,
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
                age_days=age_days(candidate.freshest, now),
                half_life_days=spec.half_life_days,
            ),
            flags=flags,
            purpose_ok=bool(spec.allowed_purposes),
            purposes=[dto.Purpose(purpose) for purpose in spec.allowed_purposes],
            would_change_my_mind=[],
        )

    def _root(self, claim_id: str, mass: float, claims: dict[str, Row]) -> dto.EvidenceRoot:
        row = claims[claim_id]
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
                source = ancestor
                parent = source["parent_claim_id"]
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
