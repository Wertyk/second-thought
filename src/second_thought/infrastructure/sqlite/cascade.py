"""Map registry cascades to bitemporal invalidations and operational effects."""

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from functools import cache
from uuid import NAMESPACE_URL, uuid5

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from second_thought.application import dto
from second_thought.application.ports.storage import LedgerEvent
from second_thought.application.ports.turns import ActionRevision
from second_thought.application.use_cases.ingest_event import explicit_scope
from second_thought.domain.model.registry import Registry, ScopeKind
from second_thought.domain.services.cascade import CITY_COUNTRIES, Change, cascade
from second_thought.domain.services.provenance import ClaimOrigin
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations, action_id

type Snapshot = Callable[[str, datetime, datetime, str | None], list[dto.Belief]]
_AWARE = TypeAdapter(AwareDatetime)
_REVIEW_WINDOW = timedelta(days=14)
_INACTIVE = {dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED}


class SQLiteCascade:
    def __init__(
        self,
        database: SQLiteDatabase,
        ledger: SQLiteLedger,
        operations: SQLiteOperations,
        registry: Registry,
    ) -> None:
        self._db = database
        self._ledger = ledger
        self._operations = operations
        self._registry = registry

    def seed_action(self, subject: str, event: LedgerEvent, project: Snapshot) -> None:
        request = event.payload()
        plan = request.meta.get("action")
        if not isinstance(plan, dict):
            return
        identifier, kind, runs = plan.get("id"), plan.get("kind"), plan.get("runs")
        if (
            not isinstance(identifier, str)
            or not isinstance(kind, str)
            or not isinstance(runs, list)
        ):
            return
        spec = self._registry.actions.get(kind)
        if spec is None:
            return
        try:
            dates = sorted(_AWARE.validate_python(date) for date in runs)
        except ValidationError:
            return
        # The scenario lists a completed run and the next pending run of the recurring plan.
        scheduled = dates[-1] if dates else None
        account_bound = any(
            "account" in self._registry.attributes[attr].scope_kinds for attr in spec.slots
        )
        scope = explicit_scope(request)
        account = scope[1] if scope is not None and scope[0] == "account" else None
        values = {}
        for attr in spec.slots:
            candidates = project(attr, event.observed_at, event.recorded_at, None)
            current = next(
                (
                    row
                    for row in candidates
                    if row.scope_kind != "account" or row.scope_ref == account
                ),
                None,
            )
            if current is not None:
                values[attr] = current.value
        for agent in dto.Agent:
            action = dto.Action(
                id=identifier
                if agent == dto.Agent.SECOND_THOUGHT
                else action_id(event.id, agent, kind),
                subject=subject,
                kind=kind,
                purpose=dto.Purpose(spec.purpose),
                state=dto.ActionState.ACTIVE,
                scheduled_at=scheduled,
                uses=list(spec.slots),
                reason="Recurring delivery scheduled",
                cause_event_id=event.id,
                scope_kind="account" if account_bound else None,
                scope_ref=account if account_bound else None,
            )
            self._operations.save_action(
                ActionRevision(action, agent, values),
                observed_at=event.observed_at,
                recorded_at=event.recorded_at,
            )

    def apply(  # noqa: PLR0913
        self,
        subject: str,
        event: LedgerEvent,
        cause: ClaimOrigin,
        change: Change,
        project: Snapshot,
        *,
        country_changed: bool,
    ) -> tuple[set[str], set[str]]:
        observed = cause.provenance.observed_at

        @cache
        def unshielded_scopes(attribute: str) -> tuple[tuple[ScopeKind, str | None], ...]:
            scopes = tuple(
                (kind, cause.slot.scope_ref if kind == cause.slot.scope_kind else None)
                for kind in self._registry.attributes[attribute].scope_kinds
            )
            newer = {
                (belief.scope_kind, belief.scope_ref)
                for belief in project(attribute, event.recorded_at, event.recorded_at, event.id)
                if belief.state not in _INACTIVE
                and (belief.scope_kind, belief.scope_ref) in scopes
                and any(
                    root.observed_at > observed
                    and root.basis in {"stated", "verified", "system_record"}
                    and self.order_action(root.event_id) is None
                    for root in belief.roots
                )
            }
            return tuple(scope for scope in scopes if scope not in newer)

        marked = cascade(
            self._registry.attributes,
            cause.slot.attribute,
            change,
            country_changed=country_changed,
            shielded=lambda attribute: not unshielded_scopes(attribute),
            max_depth=self._registry.parameters.cascade_max_depth,
        )
        if not marked:
            return set(), set()
        reason = f"{cause.slot.attribute} {change.replace('_', ' ')} in {event.id}"
        with self._db.connection() as connection:
            for attribute, depth in marked.items():
                for scope, ref in unshielded_scopes(attribute):
                    invalidation_id = uuid5(
                        NAMESPACE_URL, f"{cause.claim_id}/{attribute}/{scope}"
                    ).hex
                    connection.execute(
                        """INSERT INTO invalidations(invalidation_id, subject_id, attribute,
                        scope_kind, scope_ref, reason, cause_claim_id, cause_observed_at, origin,
                        depth, recorded_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'registry', ?, ?) ON CONFLICT DO NOTHING""",
                        (
                            invalidation_id,
                            subject,
                            attribute,
                            scope,
                            ref,
                            reason,
                            cause.claim_id,
                            to_millis(observed),
                            depth,
                            to_millis(event.recorded_at),
                        ),
                    )
        paused = self._mark_actions(subject, event, marked.keys(), reason)
        return set(marked), paused

    def order_action(self, event_id: str) -> str | None:
        event = self._ledger.get(event_id)
        if event is None or event.request is None or event.source.channel != "orders":
            return None
        order = event.request.meta.get("order")
        ref = order.get("action_id") if isinstance(order, dict) else None
        return ref if isinstance(ref, str) else None

    def action_dependencies(
        self, subject: str, cause: str, observed: datetime, recorded: datetime
    ) -> set[str]:
        return {
            row.action.id
            for row in self._operations.actions(
                subject, dto.Agent.SECOND_THOUGHT, valid_at=observed, tx_at=recorded
            )
            if row.action.state == dto.ActionState.PAUSED and row.action.cause_event_id == cause
        }

    def _mark_actions(
        self, subject: str, event: LedgerEvent, marked: Iterable[str], reason: str
    ) -> set[str]:
        # Materialize once as a set; each action can depend on multiple affected slots.
        affected = set(marked)
        paused = set()
        for row in self._operations.actions(
            subject, dto.Agent.SECOND_THOUGHT, valid_at=event.observed_at, tx_at=event.recorded_at
        ):
            action = row.action
            if affected.isdisjoint(action.uses):
                continue
            if action.state in {dto.ActionState.ACTIVE, dto.ActionState.HELD}:
                changes = {"state": dto.ActionState.PAUSED, "reason": reason}
                paused.add(action.id)
            elif action.state == dto.ActionState.EXECUTED and self._recent(
                action.id, event.observed_at
            ):
                changes = {"reason": f"needs_review: {reason}"}
            else:
                continue
            revised = action.model_copy(update={**changes, "cause_event_id": event.id})
            self._operations.save_action(
                ActionRevision(revised, row.agent, row.values),
                observed_at=event.observed_at,
                recorded_at=event.recorded_at,
            )
        return paused

    def _recent(self, action_id: str, now: datetime) -> bool:
        with self._db.connection() as connection:
            row = connection.execute(
                "SELECT executed_at FROM actions WHERE action_id = ?", (action_id,)
            ).fetchone()
        return (
            row is not None
            and row[0] is not None
            and (to_millis(now - _REVIEW_WINDOW) <= int(row[0]) <= to_millis(now))
        )


def country_changed(before: dto.JsonValue, after: dto.JsonValue, event: LedgerEvent) -> bool:
    announcement = event.payload().meta.get("announced_change")
    explicit = announcement.get("country") if isinstance(announcement, dict) else None
    old = CITY_COUNTRIES.get(str(before).casefold())
    new = explicit or CITY_COUNTRIES.get(str(after).casefold())
    return old is not None and new is not None and old != new
