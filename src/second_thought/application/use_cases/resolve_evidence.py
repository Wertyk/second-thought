"""Turn trusted customer feedback and simulator answers into ledger evidence."""

from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import Clock, UnitOfWork
from second_thought.application.ports.turns import (
    ActionRevision,
    Operations,
    RecordSimulator,
    RecordSnapshot,
)
from second_thought.application.use_cases.decide_action import (
    DecideAction,
    GateRequest,
    active,
    factual,
    lookup_snapshot,
)
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.application.use_cases.ingest_event import IngestEvent
from second_thought.application.use_cases.read_beliefs import ReadBeliefs
from second_thought.application.value_text import format_value
from second_thought.domain.model.registry import Registry, ScopeKind
from second_thought.domain.services.stakes import Confidence, passes

_REFUND = "refund.instant_no_photo"
_STANDARD = "refund.standard"
_LOYALTY_TARGET = dto.ActionVerification(tool=dto.LookupTool.LOYALTY, attribute="loyalty_tier")
_CITY_DETAILS = {
    "dubai": {
        "home_city": "Dubai",
        "nearest_branch": "Dubai Marina",
        "timezone": "Asia/Dubai",
        "currency": "AED",
    },
    "riyadh": {
        "home_city": "Riyadh",
        "nearest_branch": "Riyadh Olaya",
        "timezone": "Asia/Riyadh",
        "currency": "SAR",
    },
    "jeddah": {
        "home_city": "Jeddah",
        "nearest_branch": "Jeddah",
        "timezone": "Asia/Riyadh",
        "currency": "SAR",
    },
}


class ResolveEvidence:
    def __init__(  # noqa: PLR0913, PLR0917
        self,
        ingest: IngestEvent,
        beliefs: ReadBeliefs,
        operations: Operations,
        simulator: RecordSimulator,
        registry: Registry,
        clock: Clock,
        uow: UnitOfWork,
    ) -> None:
        self._ingest = ingest
        self._beliefs = beliefs
        self._operations = operations
        self._simulator = simulator
        self._registry = registry
        self._clock = clock
        self._uow = uow
        self._gate = DecideAction(registry, simulator)

    def verify(self, tool: dto.LookupTool, request: dto.VerifyRequest) -> dto.VerifyResponse:
        with self._uow.transaction():
            return self._verify(tool, request)

    def _verify(self, tool: dto.LookupTool, request: dto.VerifyRequest) -> dto.VerifyResponse:
        now = self._clock.now()
        snapshot = lookup_snapshot(self._simulator, tool, request, now)
        if snapshot is None:
            return dto.VerifyResponse(status="not_found", graph_delta=dto.GraphDelta())
        record = snapshot.record
        if record.timeout:
            visible = None if self._ingest.would_quarantine(self._record_event(record)) else record
            return dto.VerifyResponse(
                status="timeout", record=visible, graph_delta=dto.GraphDelta()
            )

        spec = self._registry.attributes[record.attribute]
        if tool == dto.LookupTool.CRM and self._crm_is_old(record, snapshot.observed_at, now):
            raise OperationConflict("The CRM record predates the evidence being verified")
        observed = (
            snapshot.observed_at
            if tool == dto.LookupTool.CRM
            else snapshot.effective_at
            if tool == dto.LookupTool.POLICY
            else now
        )
        key = f"sor/{record.tool}/{snapshot.version}"
        result = self._ingest.resolve(
            dto.EventRequest(
                subject=record.subject,
                channel=tool,
                who=f"system:{tool.removeprefix('lookup_')}",
                verified=True,
                verification="system",
                observed_at=observed,
                fields={record.attribute: record.value},
                purposes=[dto.Purpose(purpose) for purpose in spec.allowed_purposes],
                idempotency_key=key,
                meta=_scope_meta("account", record.account_ref),
            )
        )
        if result.blocked_count or result.event.status == "shredded" or result.pending_consents:
            return dto.VerifyResponse(status="not_found", graph_delta=dto.GraphDelta())
        scope = (spec.scope_kinds[0], record.account_ref)
        candidates = self._slot(record.subject, record.attribute, now, scope)
        belief = next(iter(candidates), None)
        if (tool, record.attribute) == (_LOYALTY_TARGET.tool, _LOYALTY_TARGET.attribute):
            self._settle_refunds(record, candidates, result.event.id, now)
        return dto.VerifyResponse(
            status="verified",
            record=record,
            belief=belief,
            graph_delta=result.cascade,
        )

    def _crm_is_old(self, record: dto.SoRRecord, observed: datetime, now: datetime) -> bool:
        candidates = self._beliefs.projection.current(record.subject, now, record.attribute)
        events = {e.id: e.observed_at for e in self._beliefs.projection.events(record.subject, now)}
        return any(
            any(root.observed_at > observed for root in row.roots if root.channel != "orders")
            or any(
                flag.event_id in events and events[flag.event_id] >= observed for flag in row.flags
            )
            for row in factual(candidates)[:1]
        )

    def _settle_refunds(
        self, record: dto.SoRRecord, slot: list[dto.Belief], event_id: str, now: datetime
    ) -> None:
        attribute = record.attribute
        candidates = [row for row in slot if dto.Purpose.SUPPORT in row.purposes]
        deciding = next(iter(factual(active(candidates))), None)
        if deciding is None or self._beliefs.restricted(
            record.subject, attribute, dto.Purpose.SUPPORT
        ):
            return
        result = self._gate.run(
            GateRequest(
                _REFUND,
                dto.Purpose.SUPPORT,
                {attribute: candidates},
                record.subject,
                now,
                blocked={"lookup_loyalty": "The verification has already run"},
                scope_refs={"account": record.account_ref},
            )
        )
        if result.decision.kind not in {dto.DecisionKind.ACT, dto.DecisionKind.ACT_DESPITE_DOUBT}:
            return
        if result.outcome not in {_REFUND, _STANDARD}:
            return
        state = dto.ActionState.EXECUTED if result.outcome == _REFUND else dto.ActionState.CANCELLED
        for row in self._operations.actions(
            record.subject,
            dto.Agent.SECOND_THOUGHT,
            valid_at=now,
            tx_at=now,
        ):
            action = row.action
            # Older held refunds could only target the default account and loyalty lookup.
            if (
                action.kind != _REFUND
                or action.state != dto.ActionState.HELD
                or action.scope_ref != record.account_ref
                or (action.verification_target or _LOYALTY_TARGET) != _LOYALTY_TARGET
            ):
                continue
            revised = action.model_copy(
                update={
                    "state": state,
                    "reason": f"Loyalty verified as {format_value(deciding.value)}",
                    "cause_event_id": event_id,
                    "scope_kind": "account",
                    "verification_target": _LOYALTY_TARGET,
                    "uses": [attribute],
                }
            )
            values = {attribute: deciding.value}
            self._operations.save_action(
                ActionRevision(revised, row.agent, values),
                observed_at=now,
                recorded_at=now,
            )
            if result.outcome == _STANDARD:
                standard = revised.model_copy(
                    update={
                        "id": uuid5(NAMESPACE_URL, f"{action.id}/standard").hex,
                        "kind": _STANDARD,
                        "state": dto.ActionState.ACTIVE,
                        "reason": "Standard refund started. A photo is required.",
                    }
                )
                self._operations.save_action(
                    ActionRevision(standard, row.agent, values),
                    observed_at=now,
                    recorded_at=now,
                )

    def feedback(
        self,
        subject: str,
        attribute: str,
        request: dto.ConfirmRequest | dto.CorrectRequest,
        *,
        turn_id: str | None = None,
    ) -> dto.FeedbackResponse:
        with self._uow.transaction():
            return self._feedback(subject, attribute, request, turn_id=turn_id)

    def _feedback(
        self,
        subject: str,
        attribute: str,
        request: dto.ConfirmRequest | dto.CorrectRequest,
        *,
        turn_id: str | None,
    ) -> dto.FeedbackResponse:
        spec = self._registry.attributes.get(attribute)
        if spec is None:
            raise ResourceNotFound(f"Unknown attribute {attribute}")
        now = self._clock.now()
        scope = (spec.scope_kinds[0], None)
        selected = None
        if (belief_id := request.belief_id) is not None:
            selected = next(
                (
                    row
                    for row in self._beliefs.projection.current(subject, now, attribute)
                    if row.id == belief_id
                ),
                None,
            )
            if selected is None or selected.scope_kind is None:
                raise ResourceNotFound(f"Unknown belief {belief_id} for {subject}")
            scope = (selected.scope_kind, selected.scope_ref)
        current = self._slot(subject, attribute, now, scope)
        confirmation = isinstance(request, dto.ConfirmRequest)
        value = request.value
        target = selected or next(iter(current), None)
        if target is not None and target.state == dto.BeliefState.REVOKED:
            raise OperationConflict("Forgotten beliefs require consent before recording")
        if selected is not None and selected.state == dto.BeliefState.SUPERSEDED:
            raise OperationConflict("Select a current belief before recording feedback")
        if confirmation and turn_id is None:
            if target is None:
                raise ResourceNotFound(f"Unknown belief {attribute} for {subject}")
            if value is not None and target.value != value:
                raise OperationConflict("Use correct to replace the current value")
            value = target.value
        purposes = [dto.Purpose(purpose) for purpose in spec.allowed_purposes]
        fields: dict[str, JsonValue] = {attribute: value}
        details = self._city_details(value) if attribute == "delivery_address" else {}
        if details:
            fields["home_city"] = details["home_city"]
        result = self._ingest.resolve(
            dto.EventRequest(
                subject=subject,
                channel="confirmation" if confirmation else "correction",
                verified=True,
                verification="channel_match",
                fields=fields,
                purposes=purposes,
                derived_from=[turn_id] if turn_id is not None else [],
                meta=_scope_meta(*scope),
            )
        )
        delta = result.cascade
        if details:
            derived = self._ingest.resolve(
                dto.EventRequest(
                    subject=subject,
                    channel="agent_inference",
                    who="system:agent",
                    fields={key: item for key, item in details.items() if key != "home_city"},
                    purposes=[dto.Purpose.SUPPORT, dto.Purpose.FULFILMENT, dto.Purpose.PAYMENTS],
                    derived_from=[result.event.id],
                ),
                learn=False,
            )
            merged = {
                row.id: row for row in (*delta.changed_beliefs, *derived.cascade.changed_beliefs)
            }
            delta = dto.GraphDelta(
                changed_beliefs=list(merged.values()),
                stale_marks=sorted(
                    {row.attribute for row in merged.values() if row.state == dto.BeliefState.STALE}
                ),
                paused_actions=sorted(
                    set(delta.paused_actions) | set(derived.cascade.paused_actions)
                ),
            )
        updated = self._slot(subject, attribute, now, scope)
        if not updated:
            raise ResourceNotFound(f"Unknown belief {attribute} for {subject}")
        resolved = next((claim for claim in result.claims if claim.attribute == attribute), None)
        belief = (
            next((row for row in updated if row.value == resolved.value), updated[0])
            if resolved is not None
            else updated[0]
        )
        if attribute == "delivery_address" and result.event.status == "recorded":
            self._replan(subject, now, belief, result.event.id)
        return dto.FeedbackResponse(belief=belief, graph_delta=delta)

    def _slot(
        self, subject: str, attribute: str, now: datetime, scope: tuple[ScopeKind, str | None]
    ) -> list[dto.Belief]:
        return [
            row
            for row in self._beliefs.projection.current(subject, now, attribute)
            if (row.scope_kind, row.scope_ref) == scope
        ]

    @staticmethod
    def _city_details(address: JsonValue) -> dict[str, str]:
        if not isinstance(address, str):
            return {}
        parts = address.casefold().replace(",", " ").split()
        return next((details for city, details in _CITY_DETAILS.items() if city in parts), {})

    def _replan(self, subject: str, now: datetime, belief: dto.Belief, event_id: str) -> None:
        for row in self._operations.actions(
            subject,
            dto.Agent.SECOND_THOUGHT,
            valid_at=now,
            tx_at=now,
        ):
            action = row.action
            if "delivery_address" not in action.uses or action.state not in {
                dto.ActionState.PAUSED,
                dto.ActionState.ACTIVE,
            }:
                continue
            if (
                action.state == dto.ActionState.ACTIVE
                and row.values.get("delivery_address") == belief.value
            ):
                continue
            values = self._replan_values(action, now)
            if values is None:
                continue
            revised = action.model_copy(
                update={
                    "state": dto.ActionState.ACTIVE,
                    "reason": f"Re-planned for {format_value(values['delivery_address'])}",
                    "cause_event_id": event_id,
                }
            )
            self._operations.save_action(
                ActionRevision(revised, row.agent, values),
                observed_at=now,
                recorded_at=now,
            )

    def _replan_values(self, action: dto.Action, now: datetime) -> dict[str, JsonValue] | None:
        spec = self._registry.actions.get(action.kind)
        if spec is None or not self._gate.purpose_allowed(action.kind, action.purpose):
            return None
        # Older delivery revisions without a binding use the default account.
        account = action.scope_ref if action.scope_kind == "account" else None
        values = {}
        for slot in dict.fromkeys((*spec.slots, *action.uses)):
            if self._beliefs.restricted(action.subject, slot, action.purpose):
                return None
            top = next(
                (
                    candidate
                    for candidate in self._beliefs.projection.current(action.subject, now, slot)
                    if (candidate.scope_kind != "account" or candidate.scope_ref == account)
                    and factual([candidate])
                ),
                None,
            )
            if top is None or action.purpose not in top.purposes:
                return None
            confidence = Confidence(
                top.p, top.u, top.state, frozenset(root.kind for root in top.roots)
            )
            if top.value is None or not passes(spec, confidence):
                return None
            values[slot] = top.value
        return values

    @staticmethod
    def _record_event(record: dto.SoRRecord) -> dto.EventRequest:
        return dto.EventRequest(
            subject=record.subject,
            channel=record.tool,
            who=f"system:{record.tool}",
            fields={record.attribute: record.value},
            meta=_scope_meta("account", record.account_ref),
        )

    def sor(self) -> dto.SoRResponse:
        return dto.SoRResponse(
            records=[
                row.record
                for row in self._simulator.list()
                if not self._ingest.would_quarantine(self._record_event(row.record))
            ]
        )

    def set_sor(self, record: dto.SoRRecord) -> dto.SoRRecord:
        tool = self._registry.verifications[record.tool]
        if tool.resolves != "all" and record.attribute not in tool.resolves:
            raise OperationConflict("The tool does not resolve that attribute")
        if record.account_ref is not None and record.tool != dto.LookupTool.LOYALTY:
            raise OperationConflict("Account references are supported by the loyalty lookup")
        with self._uow.transaction():
            event = self._record_event(record)
            blocked = self._ingest.would_quarantine(event)
            if blocked:
                self._ingest.execute(event)
            else:
                now = self._clock.now()
                self._simulator.upsert(RecordSnapshot(record, now, now))
        if blocked:
            raise OperationConflict("A forgetting tombstone blocks this record")
        return record


def _scope_meta(kind: ScopeKind, ref: str | None) -> dict[str, JsonValue]:
    return {"scope": {"kind": kind, "ref": ref}} if ref is not None else {}
