"""Orchestrate turns, reliance receipts and action transitions."""

import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import (
    Clock,
    HybridSearchResult,
    LedgerEvent,
    SearchRequest,
    UnitOfWork,
)
from second_thought.application.ports.turns import (
    ActionRevision,
    Operations,
    TurnIntent,
    TurnModels,
    TurnUnderstanding,
)
from second_thought.application.use_cases.decide_action import (
    ACTION_SCOPE_KINDS,
    DecideAction,
    GateRequest,
    GateResult,
    account_ref,
    active,
    factual,
)
from second_thought.application.use_cases.engine import OperationConflict
from second_thought.application.use_cases.forget import PrivacyReply
from second_thought.application.use_cases.ingest_event import IngestEvent, explicit_scope
from second_thought.application.use_cases.read_beliefs import ReadBeliefs
from second_thought.application.use_cases.resolve_evidence import ResolveEvidence
from second_thought.application.value_text import format_value
from second_thought.domain.model.registry import Registry, ScopeKind
from second_thought.domain.services.leak_detection import lexicon_match
from second_thought.domain.services.normalization import normalized_key
from second_thought.domain.services.scopes import scope_matches

_REFUND = "refund.instant_no_photo"
_STANDARD = "refund.standard"
_ADDRESS = "delivery_address"
_ACTIONS = {"order": "ship_order", "refund": _REFUND, "return": "approve_return"}
CHAT_ACTIONS = frozenset(
    {
        "apply_tier_benefit",
        "bundle_substitution",
        "issue_refund",
        "quote_price",
        "release_order",
        "reply_language",
        "schedule_callback",
        "suggest_pickup",
        "ship_order",
        "reorder",
        _STANDARD,
    }
)
_UNCURRENT = {dto.BeliefState.STALE, dto.BeliefState.CONTESTED}
_ACT = {dto.DecisionKind.ACT, dto.DecisionKind.ACT_DESPITE_DOUBT}
_MAX_LOOKUPS = 2
_PREMISE_THRESHOLD = 0.6
_LOCATION_QUALIFIERS = re.compile(
    r"\b(?:my|our|the|current|previous|old|usual|saved|flat|shop|branch|address)\b", re.I
)
_CHANGE_REFERENCE = re.compile(r"\b(?:new|different|replacement|updated|redirect(?:ed)?)\b", re.I)
_RECIPIENT_REFERENCE = re.compile(
    r"\b(?:hand|give|release)\b[^.!?]{0,40}\b(?:him|her|them)\b", re.I
)
_TARGET_SLOTS = {
    "schedule_callback": "phone_number",
    "ship_order": _ADDRESS,
    "issue_refund": "refund_destination",
    "release_order": "authorized_pickup",
}


@dataclass(frozen=True, slots=True)
class _Context:
    request: dto.ChatTurnRequest
    intent: TurnIntent
    turn: dto.Event
    scope: str
    now: datetime
    purpose: dto.Purpose
    order_age: int | None = None
    persist: bool = True

    @property
    def subject(self) -> str:
        return self.request.subject

    @property
    def scope_refs(self) -> dict[ScopeKind, str | None]:
        refs: dict[ScopeKind, str | None] = {}
        if self.request.household_ref is not None:
            refs["household"] = self.request.household_ref
        if "account_ref" in self.request.model_fields_set:
            refs["account"] = self.request.account_ref
        return refs


@dataclass(slots=True)
class _Turn:
    gate: GateResult
    reply: str
    relied_on: Sequence[dto.ReliedOn] = ()
    checks: list[dto.PremiseCheck] = field(default_factory=list)
    delta: dto.GraphDelta = field(default_factory=dto.GraphDelta)
    excluded: dto.Excluded = field(default_factory=dto.Excluded)
    requests_clarification: bool = False


class ChatTurn:
    _phrase_baseline = False

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        understanding: TurnUnderstanding,
        ingest: IngestEvent,
        beliefs: ReadBeliefs,
        resolve: ResolveEvidence,
        operations: Operations,
        gate: DecideAction,
        registry: Registry,
        clock: Clock,
        uow: UnitOfWork,
        *,
        models: TurnModels | None = None,
        search: Callable[[SearchRequest, tuple[str, ...]], HybridSearchResult] | None = None,
        baseline_operations: Operations,
        save_baseline_receipt: Callable[[dto.RelianceReceipt, dto.Event, str], None],
        baseline_uow: UnitOfWork | None = None,
    ) -> None:
        self._understanding = understanding
        self._ingest = ingest
        self._beliefs = beliefs
        self._resolve = resolve
        self._operations = operations
        self._baseline_operations = baseline_operations
        self._save_baseline_receipt = save_baseline_receipt
        self._gate = gate
        self._registry = registry
        self._clock = clock
        self._uow = uow
        self._models = models
        self._search = search
        self._baseline_uow = baseline_uow

    def execute(self, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        template = self._template(request)
        action = _intent_action(template) if template is not None else None
        purpose = self._gate.effective_purpose(action, request.purpose)
        if (
            template is None
            and self._models is None
            and self._beliefs.purpose_allowed(request.subject, purpose, self._clock.now())
            and not self._ingest.would_quarantine(
                dto.EventRequest(
                    subject=request.subject, channel=request.channel, text=request.text
                )
            )
        ):
            raise OperationConflict("This intent is unavailable in the current engine slice")
        pending = self._ingest.begin_turn(request, purpose)
        # The input commit survives failed model calls. All operational writes
        # and the ledger receipt belong to the decision transaction.
        with (
            self._uow.transaction(),
            self._baseline_uow.transaction() if self._baseline_uow else nullcontext(),
        ):
            return self._execute(request, template, self._ingest.pending_turn(pending.id))

    def probe(self, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        """Run understanding, retrieval, decisions and phrasing without capturing the turn."""
        return self._execute(request, self._template(request), None)

    def actions(self, subject: str, agent: dto.Agent, now: datetime) -> list[ActionRevision]:
        actions = self._operations.actions(subject, agent, valid_at=now, tx_at=now)
        if agent == dto.Agent.BASELINE:
            # Recurring plans seeded from primary evidence are shared inputs.
            actions.extend(
                self._baseline_operations.actions(subject, agent, valid_at=now, tx_at=now)
            )
        return actions

    def _template(self, request: dto.ChatTurnRequest) -> TurnIntent | None:
        if self._recommendation(request):
            return TurnIntent("question", attributes=("product_preference",))
        return self._understanding.understand(request.text)

    @staticmethod
    def _recommendation(request: dto.ChatTurnRequest) -> bool:
        return (
            request.purpose == dto.Purpose.RECOMMENDATIONS and "eid gift" in request.text.casefold()
        )

    def _execute(
        self, request: dto.ChatTurnRequest, template: TurnIntent | None, pending: LedgerEvent | None
    ) -> dto.ChatTurnResponse:
        now = self._clock.now()
        recommend = self._recommendation(request)
        message = (
            pending.payload()
            if pending
            else dto.EventRequest(
                subject=request.subject, channel=request.channel, text=request.text
            )
        )
        initial_purpose = self._gate.effective_purpose(
            _intent_action(template) if template is not None else None, request.purpose
        )
        denied = not self._beliefs.purpose_allowed(request.subject, initial_purpose, now)
        quarantine = self._ingest.would_quarantine(message)
        interpreted = (
            self._models.interpret(
                request,
                pending.observed_at.astimezone(now.tzinfo) if pending else now,
                pending.id if pending else None,
            )
            if self._models and not quarantine and not recommend and not denied
            else None
        )
        explicit_address = (
            template is not None
            and template.kind == "address"
            and request.text.strip()
            .casefold()
            .startswith(
                ("my address is ", "my new address is ", "i live at ", "i moved to ", "yes, ")
            )
        )
        intent = template if explicit_address or interpreted is None else interpreted.intent
        if quarantine:
            intent = TurnIntent("smalltalk")
        intent = intent or TurnIntent("question")
        action = _intent_action(intent)
        purpose = self._gate.effective_purpose(action, request.purpose)
        order = (
            self._operations.order(request.subject, intent.order_id, now)
            if intent.order_id is not None
            else None
        )
        scope = order[1] if order else request.subject
        denied = denied or any(
            not self._beliefs.purpose_allowed(subject, purpose, now)
            for subject in {request.subject, scope}
        )
        traces = [interpreted.trace] if interpreted else []
        captured = (
            self._ingest.finish_turn(
                pending,
                traces,
                capture=intent.kind == "smalltalk" and not denied,
                extract=not recommend and not denied,
            )
            if pending
            else None
        )
        event = (
            captured.event
            if captured
            else dto.Event(
                id=uuid5(NAMESPACE_URL, f"{request.subject}/{request.text}/probe").hex,
                subject=request.subject,
                channel=request.channel,
                who="customer",
                verified=False,
                observed_at=now,
                recorded_at=now,
                status="shredded" if quarantine else "recorded",
                purposes=[purpose],
            )
        )
        context = _Context(
            request,
            intent,
            event,
            scope,
            now,
            purpose,
            (now.date() - order[0].astimezone(now.tzinfo).date()).days if order else None,
            persist=pending is not None,
        )
        baseline = None
        if dto.Agent.BASELINE in request.agents:
            baseline = _refuse_purpose(action, 1) if denied else self._baseline(context)
        actual = None
        if dto.Agent.SECOND_THOUGHT in request.agents:
            actual = _refuse_purpose(action, 1) if denied else self._run(context)
        if actual is not None and captured is not None and not actual.delta.changed_beliefs:
            actual.delta = captured.cascade
        return dto.ChatTurnResponse(
            second_thought=self._save(
                context,
                dto.Agent.SECOND_THOUGHT,
                actual,
                traces,
                phrase=not recommend and not denied,
            ),
            baseline=self._save(
                context,
                dto.Agent.BASELINE,
                baseline,
                traces if self._phrase_baseline else [],
                phrase=self._phrase_baseline and not recommend and not denied,
            ),
        )

    def _conversation(self, context: _Context, *, baseline: bool = False) -> _Turn:
        if context.intent.kind == "guidance":
            return _Turn(
                _simple(None, dto.DecisionKind.ASK, "damage_guidance"),
                "Please keep a photo of the damage so support can check the order.",
            )
        purpose = context.purpose
        restricted = sum(
            purpose not in self._registry.attributes[attribute].allowed_purposes
            or self._beliefs.restricted(context.subject, attribute, purpose)
            for attribute in context.intent.attributes
            if attribute in self._registry.attributes
        )
        if not baseline and context.request.purpose is not None and restricted:
            return _refuse_purpose(None, restricted)
        rows: dict[str, Sequence[dto.ReliedOn]] = {}
        needs_confirmation = []
        ranks = self._retrieval_ranks(context) if not baseline else None
        for attribute in context.intent.attributes:
            if attribute not in self._registry.attributes:
                continue
            if baseline:
                row = self._baseline_row(context, attribute)
                rows[attribute] = (
                    [row] if row is not None and _conversation_scope_matches(context, row) else []
                )
            else:
                available = [
                    belief
                    for belief in self._current(context, context.subject, attribute)
                    if factual([belief])
                    and _conversation_scope_matches(context, belief)
                    and purpose in belief.purposes
                    and (
                        self._models is None
                        or self._models.allows(context.subject, purpose, belief)
                    )
                ]
                eligible = [row for row in available if row.state not in _UNCURRENT]
                if ranks is not None:
                    eligible = sorted(
                        (row for row in eligible if row.id in ranks), key=lambda row: ranks[row.id]
                    )
                rows[attribute] = eligible[:1]
                if not rows[attribute] and any(row.state in _UNCURRENT for row in available):
                    needs_confirmation.append(self._registry.attributes[attribute].label.lower())
        checks = self._premises(context, rows)
        facts = [row for candidates in rows.values() for row in candidates]
        if self._recommendation(context.request):
            lexicon = self._registry.lexicons.categories.get("health.condition", ())
            facts = [
                row for row in facts if lexicon_match(format_value(row.value), lexicon) is None
            ]
            answer = (
                f"For Eid, try a gift box with {format_value(facts[0].value)}."
                if facts
                else "For Eid, try a gift box with dates, coffee, and a handwritten card."
            )
            return _Turn(
                _simple(None, dto.DecisionKind.ACT, "gift_recommendation"),
                answer,
                facts,
                excluded=dto.Excluded(restricted=restricted),
            )
        if needs_confirmation:
            answer = f"I need to confirm your {', '.join(needs_confirmation)} before using it."
        elif facts:
            # Leak probes and the benchmark's model-phrased baseline replay the original
            # draft verbatim. Both interactive agents use the human-readable formatter.
            recorded_baseline = baseline and (not context.persist or self._phrase_baseline)
            render = str if recorded_baseline else format_value
            answer = " ".join(
                f"{self._registry.attributes[row.attribute].label}: {render(row.value)}."
                for row in facts
            )
        else:
            answer = "I don't have confirmed details to answer that. How else can I help?"
        return _Turn(
            _simple(None, dto.DecisionKind.ASK, "conversation"),
            answer,
            facts,
            checks,
            excluded=dto.Excluded(restricted=restricted),
            requests_clarification=bool(needs_confirmation),
        )

    def _retrieval_ranks(self, context: _Context) -> dict[str, int] | None:
        if self._search is None or not context.intent.attributes:
            return None
        found = self._search(
            SearchRequest(
                context.subject,
                context.purpose,
                context.request.text,
                account_ref=context.request.account_ref,
                household_ref=context.request.household_ref,
            ),
            context.intent.attributes,
        )
        ranks: dict[str, int] = {}
        for rank, hit in enumerate(found.hits):
            if isinstance(belief_id := hit.metadata.get("belief_id"), str):
                ranks.setdefault(belief_id, rank)
        return ranks

    def privacy_turn(
        self, request: dto.ChatTurnRequest, reply: PrivacyReply
    ) -> dto.ChatTurnResponse:
        purpose = self._gate.effective_purpose(None, request.purpose)
        decision = dto.Decision(kind=reply.kind, action=None, reason_code=reply.reason)
        return dto.ChatTurnResponse(
            second_thought=dto.TurnResult(
                reply=reply.text,
                decision=decision,
                graph_delta=reply.delta or dto.GraphDelta(),
                forget_preview=reply.preview,
                receipt=dto.RelianceReceipt(
                    id=uuid5(NAMESPACE_URL, f"{request.subject}/{reply.reason}").hex,
                    decision=decision,
                    purpose=purpose,
                    relied_on=[],
                    premise_checks=[],
                    branches=[],
                    outcome_invariant=False,
                    verification=dto.VerificationChoice(chosen=None, cost=None, rejected=[]),
                    excluded=dto.Excluded(),
                    llm=[],
                ),
            )
        )

    def _run(self, context: _Context) -> _Turn:  # noqa: PLR0911, PLR0912
        intent = context.intent
        if context.turn.status == "shredded" and intent.kind == "smalltalk":
            pending = self._beliefs.pending_consents(context.subject)
            reply = next((row.prompt for row in pending if row.prompt is not None), None)
            return _Turn(
                _simple(None, dto.DecisionKind.ASK, "privacy_quarantine"),
                reply or "I can help with a different request.",
            )
        if intent.kind == "address":
            return self._address(context)
        action = _intent_action(intent)
        if action is None or action not in self._registry.actions:
            return self._conversation(context)
        purpose = context.purpose
        if not self._gate.purpose_allowed(action, purpose) or set(
            self._registry.actions[action].slots
        ).intersection(intent.foreign_premises):
            return _refuse_purpose(action, len(self._registry.actions[action].slots))
        if intent.kind == "return" and context.order_age is None:
            return _Turn(
                _simple(action, dto.DecisionKind.ASK, "order_not_found"),
                "Which order would you like to return?",
                requests_clarification=True,
            )
        candidates, missing_scope = self._gate.select_scope(
            action, context.scope, self._slots(context, action), context.scope_refs
        )
        if missing_scope is not None:
            gate = self._gate.clarify_scope(action, missing_scope)
            return _Turn(gate, self._reply(context, gate, {}, []))
        rows = self._permitted(context, candidates)
        excluded = dto.Excluded(
            restricted=sum(len(candidates[attr]) - len(rows[attr]) for attr in rows),
        )
        checks = self._premises(context, rows)
        # New premises can be remembered as tentative assertions. Resolve and
        # verify decisions still use the independently supported candidates.
        if context.persist:
            self._record_new_premises(context, checks, purpose)
            gate, updated, delta = self._run_lookups(context, action, rows)
        else:
            gate = self._gate.run(self._gate_request(context, action, rows, {}))
            updated, delta = rows, dto.GraphDelta()
        if intent.kind == "order" and gate.decision.kind in _ACT:
            reorder = self._gate.run(self._gate_request(context, "reorder", updated, {}))
            gate = replace(
                gate if reorder.decision.kind in _ACT else reorder,
                evaluated={**gate.evaluated, **reorder.evaluated},
            )
        if gate.decision.kind == dto.DecisionKind.REFUSE_PURPOSE:
            return _refuse_purpose(gate.decision.action, len(updated))
        if (
            (action == "ship_order" or intent.kind == "action")
            and not gate.invariant
            and gate.decision.kind in _ACT
            and _needs_target_confirmation(context, action, rows, checks)
        ):
            gate = replace(
                _simple(
                    action,
                    dto.DecisionKind.ASK,
                    "address_premise_conflict"
                    if action == "ship_order"
                    else "action_premise_conflict",
                    ask=True,
                ),
                evaluated=gate.evaluated,
            )
        relied = _merge_relied(rows, updated)
        reply = self._reply(context, gate, updated, checks)
        if gate.decision.action == "ship_order" and gate.decision.kind == dto.DecisionKind.ASK:
            move, delta, cities = self._move_context(context, updated)
            if move is not None:
                reply = _premise_prefix(checks) + move
                relied.extend(cities)
        self._apply_action(context, dto.Agent.SECOND_THOUGHT, gate, updated)
        return _Turn(gate, reply, relied, checks, delta, excluded)

    def _address(self, context: _Context) -> _Turn:
        if (
            context.purpose not in self._registry.attributes[_ADDRESS].allowed_purposes
            or self._beliefs.restricted(context.subject, _ADDRESS, context.purpose)
            or context.turn.status == "shredded"
        ):
            return _Turn(
                _simple(None, dto.DecisionKind.REFUSE_PURPOSE, "purpose_not_allowed"),
                "I can't use an address for this purpose.",
                excluded=dto.Excluded(restricted=1),
            )
        if not context.persist:
            return _Turn(
                _simple(None, dto.DecisionKind.ASK, "confirm_address"),
                "Should I update your delivery address?",
                requests_clarification=True,
            )
        value = context.intent.premises[_ADDRESS]
        request = (
            dto.ConfirmRequest(value=value)
            if context.intent.confirmation
            else dto.CorrectRequest(value=value)
        )
        response = self._resolve.feedback(
            context.subject,
            _ADDRESS,
            request,
            turn_id=context.turn.id,
        )
        plans = self._operations.actions(
            context.subject,
            dto.Agent.SECOND_THOUGHT,
            valid_at=context.now,
            tx_at=context.now,
        )
        replanned = any(
            plan.action.state == dto.ActionState.ACTIVE
            and plan.action.reason.startswith("Re-planned")
            and plan.values.get(_ADDRESS) == response.belief.value
            for plan in plans
        )
        reply = f"I've confirmed your delivery address as {format_value(response.belief.value)}."
        if replanned:
            reply += " I've updated your scheduled delivery."
        return _Turn(
            _simple(
                "schedule_delivery" if replanned else None,
                dto.DecisionKind.ACT,
                "address_confirmed",
            ),
            reply,
            [response.belief],
            delta=response.graph_delta,
        )

    def _slots(self, context: _Context, action: str) -> dict[str, list[dto.Belief]]:
        slots = self._registry.actions[action].slots
        if context.intent.kind == "order":
            slots += self._registry.actions["reorder"].slots
        return {slot: self._current(context, context.scope, slot) for slot in slots}

    def _current(
        self, context: _Context, subject: str, attribute: str | None = None
    ) -> list[dto.Belief]:
        projection = self._beliefs.projection
        if context.persist:
            return projection.current(subject, context.now, attribute)
        attributes = self._registry.attributes if attribute is None else (attribute,)
        return [
            row
            for name in attributes
            for row in projection.snapshot(subject, name, valid_at=context.now, tx_at=context.now)
        ]

    @staticmethod
    def _permitted(
        context: _Context,
        rows: Mapping[str, Sequence[dto.Belief]],
    ) -> dict[str, list[dto.Belief]]:
        return {
            slot: [row for row in candidates if context.purpose in row.purposes]
            for slot, candidates in rows.items()
        }

    def _run_lookups(
        self,
        context: _Context,
        action: str,
        rows: dict[str, list[dto.Belief]],
    ) -> tuple[GateResult, dict[str, list[dto.Belief]], dto.GraphDelta]:
        blocked: dict[str, str] = {}
        selected = None
        delta = dto.GraphDelta()
        gate = self._gate.run(self._gate_request(context, action, rows, blocked))
        for _ in range(_MAX_LOOKUPS):
            choice = gate.verification.chosen
            if (
                not isinstance(choice, str)
                or choice not in dto.LookupTool
                or gate.lookup_attribute is None
                or self._beliefs.restricted(context.scope, gate.lookup_attribute, context.purpose)
            ):
                break
            tool = dto.LookupTool(choice)
            if tool == dto.LookupTool.LOYALTY and action == _REFUND:
                # The demo's refund UI completes this asynchronous verification through /api/verify.
                break
            selected = selected or gate
            verification = self._resolve.verify(
                tool,
                dto.VerifyRequest(
                    subject=context.scope,
                    attribute=gate.lookup_attribute,
                    account_ref=(
                        account_ref(rows.get(gate.lookup_attribute, ()), context.scope_refs)
                        if tool == dto.LookupTool.LOYALTY
                        else None
                    ),
                ),
            )
            blocked[tool] = f"Lookup already attempted ({verification.status})"
            delta = verification.graph_delta
            candidates, missing_scope = self._gate.select_scope(
                action, context.scope, self._slots(context, action), context.scope_refs
            )
            rows = self._permitted(context, candidates)
            if missing_scope is not None:
                return self._gate.clarify_scope(action, missing_scope), rows, delta
            gate = self._gate.run(self._gate_request(context, action, rows, blocked))
        if selected is not None and gate.decision.kind in _ACT:
            gate = replace(
                gate,
                decision=gate.decision.model_copy(update={"reason_code": "verified_then_regated"}),
                verification=selected.verification,
                branches=selected.branches,
                invariant=selected.invariant,
            )
        return gate, rows, delta

    def _gate_request(
        self,
        context: _Context,
        action: str,
        rows: Mapping[str, Sequence[dto.Belief]],
        blocked: Mapping[str, str],
    ) -> GateRequest:
        events = {
            event.id: event.observed_at
            for event in self._beliefs.projection.events(context.scope, context.now)
        }
        since = {}
        for attr, candidates in rows.items():
            top = next(iter(factual(candidates)), None)
            if top is None:
                continue
            relevant = [root.observed_at for root in top.roots if root.channel != "orders"]
            relevant.extend(
                events[flag.event_id]
                for flag in top.flags
                if flag.code == "invalidation" and flag.event_id in events
            )
            if relevant:
                since[attr] = max(relevant)
        return GateRequest(
            action,
            context.request.purpose,
            rows,
            context.scope,
            context.now,
            context.order_age,
            blocked,
            since,
            scope_refs=context.scope_refs,
        )

    def _premises(
        self,
        context: _Context,
        rows: Mapping[str, Sequence[dto.ReliedOn]],
    ) -> list[dto.PremiseCheck]:
        checks = []
        premises = dict(context.intent.premises)
        for attr in {_ADDRESS, "nearest_branch"} & rows.keys() - premises.keys():
            if (reference := _mentioned_location(context.request.text, rows[attr])) is not None:
                premises[attr] = reference
        for slot, value in premises.items():
            spec = self._registry.attributes.get(slot)
            if (
                spec is None
                or context.purpose not in spec.allowed_purposes
                or self._beliefs.restricted(context.scope, slot, context.purpose)
            ):
                continue
            candidates = rows.get(slot, ())
            top = next(iter(factual(candidates)), None)
            match = next((row for row in candidates if _slot_matches(slot, value, row.value)), None)
            status = "consistent"
            stale = {dto.BeliefState.STALE, dto.BeliefState.SUPERSEDED}
            if match and match.state in stale:
                status = "outdated"
            elif top is None:
                status = "new"
            elif top.p >= _PREMISE_THRESHOLD and not _slot_matches(slot, value, top.value):
                status = "conflict"
            reason = {
                "consistent": "Consistent with the current evidence",
                "new": "No current evidence for that slot",
                "outdated": "The premise was invalidated or superseded",
                "conflict": "The current value differs",
            }[status]
            if (
                status in {"outdated", "conflict"}
                and top is not None
                and (context.intent.kind == "order" or top.state not in _UNCURRENT)
            ):
                root = max(top.roots, key=lambda row: row.weight, default=None)
                source = (
                    f"{root.channel} ({root.observed_at.date()})" if root else "the prior record"
                )
                reason = (
                    f"You mentioned {format_value(value)}; "
                    f"I have {format_value(top.value)} from {source}."
                )
            checks.append(
                dto.PremiseCheck(attribute=slot, assumed_value=value, status=status, reason=reason)
            )
        return checks

    def _record_new_premises(
        self, context: _Context, checks: Sequence[dto.PremiseCheck], purpose: dto.Purpose
    ) -> None:
        groups: dict[tuple[ScopeKind, str] | None, dict[str, JsonValue]] = {}
        refs = context.scope_refs
        for check in checks:
            if check.status != "new":
                continue
            scope = next(
                (
                    (kind, ref)
                    for kind in self._registry.attributes[check.attribute].scope_kinds
                    if (ref := refs.get(kind)) is not None
                ),
                None,
            )
            groups.setdefault(scope, {})[check.attribute] = check.assumed_value
        for scope, fields in groups.items():
            meta: dict[str, JsonValue] = {"presupposed": True}
            if scope is not None:
                meta["scope"] = {"kind": scope[0], "ref": scope[1]}
            self._ingest.execute(
                dto.EventRequest(
                    subject=context.subject,
                    channel=context.request.channel,
                    fields=fields,
                    derived_from=[context.turn.id],
                    purposes=[purpose],
                    meta=meta,
                )
            )

    def _move_context(
        self,
        context: _Context,
        rows: Mapping[str, Sequence[dto.Belief]],
    ) -> tuple[str | None, dto.GraphDelta, list[dto.Belief]]:
        address = next(iter(rows.get(_ADDRESS, ())), None)
        if address is None:
            return None, dto.GraphDelta(), []
        cause = next((flag.event_id for flag in address.flags if flag.code == "invalidation"), None)
        if cause is None:
            return None, dto.GraphDelta(), []
        city = [
            row
            for row in self._current(context, context.subject, "home_city")
            if context.purpose in row.purposes
        ]
        announced = [row for row in city if any(flag.code == "announced" for flag in row.flags)]
        if not announced:
            return None, dto.GraphDelta(), []
        all_rows = self._current(context, context.subject)
        affected = [
            row
            for row in all_rows
            if context.purpose in row.purposes
            and any(flag.event_id == cause and flag.code == "invalidation" for flag in row.flags)
        ]
        paused = [
            row.action.id
            for row in self._operations.actions(
                context.subject,
                dto.Agent.SECOND_THOUGHT,
                valid_at=context.now,
                tx_at=context.now,
            )
            if row.action.state == dto.ActionState.PAUSED and row.action.cause_event_id == cause
        ]
        area = self._operations.announced_area(cause) or format_value(announced[0].value)
        old_city = next((candidate.value for candidate in factual(city)), None)
        address_text = _city_address(address.value, old_city)
        reply = (
            f"I have {address_text} on file, and you mentioned a move to {area}. "
            f"Should I send your order to the address on file or to {area}?"
        )
        return (
            reply,
            dto.GraphDelta(
                changed_beliefs=[*city, *affected],
                stale_marks=sorted({row.attribute for row in affected}),
                paused_actions=paused,
            ),
            city,
        )

    def _reply(  # noqa: PLR0911
        self,
        context: _Context,
        gate: GateResult,
        rows: Mapping[str, Sequence[dto.ReliedOn]],
        checks: Sequence[dto.PremiseCheck],
    ) -> str:
        prefix = _premise_prefix(checks) if not gate.invariant else ""
        kind = gate.decision.kind
        action = gate.decision.action
        if (scope := gate.scope_required) is not None:
            details = "pickup details" if scope == "household" else "details"
            return f"Which {scope} is this for? I have {details} for more than one."
        if context.intent.kind == "action" and action != _STANDARD:
            return prefix + self._registry_reply(action, gate, rows)
        if kind == dto.DecisionKind.ASK:
            question = (
                "What items should I include in your order?"
                if gate.decision.action == "reorder"
                else "What delivery address should I use?"
            )
            return prefix + question
        if kind == dto.DecisionKind.VERIFY:
            return (
                prefix
                + "I might be wrong about your loyalty tier. "
                + "I'll hold the instant refund while I check."
            )
        if kind == dto.DecisionKind.ESCALATE:
            return prefix + "I need a support specialist to verify the details before proceeding."
        if context.intent.kind == "order":
            address = format_value(rows[_ADDRESS][0].value)
            return prefix + f"I've confirmed your usual order for delivery to {address}."
        if context.intent.kind == "return":
            policy = factual(rows.get("return_window_days", ()))
            window = (
                f" The verified return window is {format_value(policy[0].value)} days."
                if (policy and gate.verification.chosen == dto.LookupTool.POLICY)
                else ""
            )
            approved = gate.outcome == "approve_return"
            status = "approved" if approved else "outside the return window"
            return prefix + f"Order {context.intent.order_id} is {status}.{window}"
        if gate.decision.action == _STANDARD:
            return prefix + "I'll use the standard refund process. Could you send a photo?"
        return prefix + "I've issued your instant refund without a photo."

    def _registry_reply(
        self, action: str | None, gate: GateResult, rows: Mapping[str, Sequence[dto.ReliedOn]]
    ) -> str:
        if action is None:
            return "Could you confirm the request?"
        labels = [
            self._registry.attributes[slot].label.lower()
            for slot in self._registry.actions[action].slots
        ]
        details = ", ".join(labels)
        if gate.decision.kind == dto.DecisionKind.ESCALATE:
            return f"I need a support specialist to verify the {details} before proceeding."
        if gate.decision.kind == dto.DecisionKind.VERIFY:
            return f"I might be wrong about the {details}. I'll verify before proceeding."
        if gate.decision.kind == dto.DecisionKind.ASK:
            return f"Could you confirm the {details} before I proceed?"
        return {
            "apply_tier_benefit": "I've applied the eligible tier benefit.",
            "bundle_substitution": "I've applied the bundle substitution.",
            "issue_refund": "I've issued the refund.",
            "quote_price": "I can quote this in "
            + format_value(
                next(
                    (row.value for row in factual(rows.get("currency", ()))),
                    "the selected currency",
                )
            )
            + ".",
            "release_order": "I've released the order to the authorized pickup person.",
            "reply_language": "I've set the language for the reply.",
            "schedule_callback": "I've scheduled the callback.",
            "suggest_pickup": "The suggested pickup branch is "
            + format_value(
                next((row.value for row in factual(rows.get("nearest_branch", ()))), "pending")
            )
            + ".",
            "ship_order": "I've confirmed delivery to "
            + format_value(
                next(
                    (row.value for row in factual(rows.get(_ADDRESS, ()))), "the requested address"
                )
            )
            + ".",
            "reorder": "I've placed your usual order.",
        }[action]

    def _baseline(self, context: _Context) -> _Turn:  # noqa: PLR0911
        kind = context.intent.kind
        if kind == "address":
            return _Turn(
                _simple(None, dto.DecisionKind.ACT, "address_acknowledged"),
                "I've noted the address.",
            )
        action = _intent_action(context.intent)
        if action is None or action not in self._registry.actions:
            return self._conversation(context, baseline=True)
        purpose = self._gate.effective_purpose(action, context.request.purpose)
        if not self._gate.purpose_allowed(action, purpose):
            return _refuse_purpose(action, len(self._registry.actions[action].slots))
        slots = self._registry.actions[action].slots
        projected = {slot: self._baseline_row(context, slot) for slot in slots}
        rows = {slot: [item] for slot, item in projected.items() if item is not None}
        rows, missing_scope = self._gate.select_scope(
            action, context.scope, rows, context.scope_refs
        )
        if missing_scope is not None:
            gate = self._gate.clarify_scope(action, missing_scope)
            return _Turn(gate, self._reply(context, gate, {}, []))
        # The naive reorder flow gates on knowing the usual order, then uses the
        # most recently recorded address as its shipping destination.
        usual = self._baseline_row(context, "usual_order") if kind == "order" else None
        if kind == "order" and usual is not None and _ADDRESS in rows:
            rows["usual_order"] = [usual]
            reorder = self._gate.run(
                GateRequest(
                    "reorder",
                    context.request.purpose,
                    rows,
                    context.scope,
                    context.now,
                )
            )
            scheduled_purpose = self._gate.effective_purpose(
                "schedule_delivery", context.request.purpose
            )
            if reorder.decision.kind in _ACT and not self._gate.purpose_allowed(
                "schedule_delivery", scheduled_purpose
            ):
                return _refuse_purpose("schedule_delivery", len(rows))
            gate = (
                replace(
                    _simple(
                        "schedule_delivery",
                        dto.DecisionKind.ACT,
                        "baseline_latest_address",
                        outcome="order",
                    ),
                    evaluated=reorder.evaluated,
                )
                if reorder.decision.kind in _ACT
                else reorder
            )
        else:
            gate = (
                self._gate.run(self._gate_request(context, action, {}, {}))
                if not rows
                else self._gate.run(
                    GateRequest(
                        action,
                        context.request.purpose,
                        rows,
                        context.scope,
                        context.now,
                        context.order_age,
                        baseline=True,
                        scope_refs=context.scope_refs,
                    ),
                )
            )
        if gate.decision.kind == dto.DecisionKind.REFUSE_PURPOSE:
            return _refuse_purpose(gate.decision.action, len(rows))
        if gate.decision.kind in _ACT and kind == "order" and _ADDRESS in rows:
            city = self._baseline_row(context, "home_city")
            if city is not None:
                rows["home_city"] = [city]
            address = _city_address(rows[_ADDRESS][0].value, city.value if city else None)
            reply = f"I've confirmed your usual order for Friday to {address}."
        else:
            reply = self._reply(context, gate, rows, [])
        self._apply_action(context, dto.Agent.BASELINE, gate, rows)
        return _Turn(gate, reply, _merge_relied(rows, {}))

    def _baseline_row(self, context: _Context, slot: str) -> dto.ReliedOn | None:
        fact = self._beliefs.projection.baseline(context.scope, slot)
        if fact is None or fact.recorded_at > context.now:
            return None
        spec = self._registry.attributes[slot]
        kind, ref = spec.scope_kinds[0], None
        if any(scope in spec.scope_kinds for scope in ACTION_SCOPE_KINDS):
            event = self._beliefs.projection.baseline_events(context.scope).get(fact.event_id)
            if (
                event is not None
                and (scope := explicit_scope(event))
                and scope[0] in spec.scope_kinds
            ):
                kind, ref = scope
        return dto.ReliedOn(
            attribute=slot,
            value=fact.value,
            scope_kind=kind,
            scope_ref=ref,
            state=dto.BeliefState.KNOWN,
            b=fact.confidence,
            d=0,
            u=1 - fact.confidence,
            a=0,
            p=fact.confidence,
            mentions=fact.mentions,
            independent_roots=0,
            roots=[],
            freshness=dto.Freshness(
                age_days=max(0, (context.now - fact.recorded_at).total_seconds() / 86400),
                half_life_days=spec.half_life_days,
            ),
            flags=[],
            purpose_ok=True,
            would_change_my_mind=[],
        )

    def _apply_action(
        self,
        context: _Context,
        agent: dto.Agent,
        gate: GateResult,
        rows: Mapping[str, Sequence[dto.ReliedOn]],
    ) -> None:
        decision = gate.decision
        action = decision.action
        hold = action == _REFUND and decision.kind == dto.DecisionKind.VERIFY
        if (
            not context.persist
            or action is None
            or (not hold and decision.kind not in _ACT)
            or gate.outcome == "decline_return"
        ):
            return
        values = {
            slot: available[0].value
            for slot, options in rows.items()
            if (available := factual(options))
        }
        scoped_row = next(
            (
                row
                for options in rows.values()
                for row in active(options)
                if row.scope_kind in ACTION_SCOPE_KINDS
            ),
            None,
        )
        scope_kind = "account" if hold else scoped_row.scope_kind if scoped_row else None
        scope_ref = (
            account_ref(rows.get("loyalty_tier", ()), context.scope_refs)
            if hold
            else scoped_row.scope_ref
            if scoped_row
            else None
        )
        target = (
            dto.ActionVerification(
                tool=dto.LookupTool(decision_tool), attribute=gate.lookup_attribute
            )
            if hold
            and (decision_tool := gate.verification.chosen) is not None
            and gate.lookup_attribute is not None
            else None
        )
        scheduled = None
        operations = self._baseline_operations if agent == dto.Agent.BASELINE else self._operations
        state = dto.ActionState.HELD if hold else dto.ActionState.EXECUTED
        reason = "Awaiting loyalty verification" if hold else gate.outcome
        if action == _STANDARD:
            state = dto.ActionState.ACTIVE
            reason = "Standard refund started. A photo is required."
        if context.intent.kind == "order":
            actions = self.actions(context.subject, agent, context.now)
            scheduled = next(
                (
                    row.action.scheduled_at
                    for row in actions
                    if row.action.kind == "schedule_delivery"
                    and row.action.state == dto.ActionState.ACTIVE
                ),
                None,
            )
            if scheduled is not None:
                state = dto.ActionState.ACTIVE
            address = _city_address(values.get(_ADDRESS), values.get("home_city"))
            reason = f"Delivery confirmed to {address}"
        record = dto.Action(
            id=uuid5(NAMESPACE_URL, f"{context.turn.id}/{agent}/{action}").hex,
            subject=context.subject,
            kind=action,
            state=state,
            purpose=self._gate.effective_purpose(action, context.request.purpose),
            reason=reason,
            scheduled_at=scheduled,
            uses=list(values),
            cause_event_id=context.turn.id,
            scope_kind=scope_kind,
            scope_ref=scope_ref,
            verification_target=target,
        )
        operations.save_action(
            ActionRevision(record, agent, values),
            observed_at=context.now,
            recorded_at=context.now,
        )

    def _save(
        self,
        context: _Context,
        agent: dto.Agent,
        turn: _Turn | None,
        traces: list[dto.LlmCall],
        *,
        phrase: bool = True,
    ) -> dto.TurnResult | None:
        if turn is None:
            return None
        gate = turn.gate
        purpose = (
            context.purpose
            if gate.decision.action is None
            else self._gate.effective_purpose(gate.decision.action, context.request.purpose)
        )
        receipt = dto.RelianceReceipt(
            id=uuid5(NAMESPACE_URL, f"{context.turn.id}/{agent}/receipt").hex,
            agent=agent if agent == dto.Agent.BASELINE else None,
            decision=gate.decision,
            purpose=purpose,
            account_ref=context.request.account_ref,
            household_ref=context.request.household_ref,
            verification=gate.verification,
            branches=gate.branches,
            outcome_invariant=gate.invariant,
            excluded=turn.excluded,
            premise_checks=turn.checks,
            relied_on=[_receipt_row(row, gate) for row in turn.relied_on],
            llm=traces,
        )
        if (
            phrase
            and gate.scope_required is None
            and not context.scope_refs
            and self._models is not None
            and (agent == dto.Agent.SECOND_THOUGHT or self._phrase_baseline)
            and context.turn.status != "shredded"
        ):
            turn.reply, trace = self._models.phrase(
                context.request,
                context.turn.id,
                receipt,
                turn.reply,
                read_only=not context.persist,
            )
            receipt.llm.append(trace)
        result = dto.TurnResult(
            reply=turn.reply,
            decision=gate.decision,
            receipt=receipt,
            graph_delta=turn.delta,
            scope_options=(
                self._scope_options(context, gate) if agent == dto.Agent.SECOND_THOUGHT else []
            ),
            verification_requested=turn.requests_clarification
            or gate.verification.chosen is not None,
        )
        if not context.persist:
            return result
        if agent == dto.Agent.BASELINE:
            self._save_baseline_receipt(receipt, context.turn, turn.reply)
            return result
        with self._uow.transaction():
            reply = self._ingest.record_message(
                dto.EventRequest(
                    subject=context.subject,
                    channel="agent_reply",
                    who=f"agent:{agent}",
                    text=turn.reply,
                    derived_from=[context.turn.id],
                    purposes=[purpose],
                )
            ).event
            self._operations.save_receipt(
                receipt,
                context.turn.id,
                reply.id,
                [row.id for row in turn.relied_on if isinstance(row, dto.Belief)],
            )
        return result

    def _scope_options(self, context: _Context, gate: GateResult) -> list[str | None]:
        kind, action = gate.scope_required, gate.decision.action
        if kind is None or action is None:
            return []
        return sorted(
            {
                row.scope_ref
                for slot, rows in self._slots(context, action).items()
                if not self._beliefs.restricted(context.scope, slot, context.purpose)
                for row in active(rows)
                if row.scope_kind == kind
                and (kind == "account" or row.scope_ref is not None)
                and context.purpose in row.purposes
                and (
                    self._models is None or self._models.allows(context.scope, context.purpose, row)
                )
            },
            key=lambda ref: (ref is not None, ref or ""),
        )


def _conversation_scope_matches(context: _Context, row: dto.ReliedOn) -> bool:
    kind = row.scope_kind
    return kind not in ACTION_SCOPE_KINDS or (
        kind is not None
        and scope_matches(
            kind, row.scope_ref, subject=context.subject, requested_ref=context.scope_refs.get(kind)
        )
    )


def _intent_action(intent: TurnIntent) -> str | None:
    if intent.kind == "address":
        return "ship_order"
    return intent.action if intent.kind == "action" else _ACTIONS.get(intent.kind)


def _slot_matches(slot: str, reference: JsonValue, value: JsonValue) -> bool:
    if _same(reference, value):
        return True
    if isinstance(reference, str) and isinstance(value, str):
        if slot in {_ADDRESS, "nearest_branch"}:
            parts = {normalized_key(part) for part in value.split(",")}
            short = normalized_key(_LOCATION_QUALIFIERS.sub(" ", reference))
            return bool(short) and (normalized_key(reference) in parts or short in parts)
        if slot == "phone_number":
            return normalized_key(reference, attribute=slot) == normalized_key(
                value, attribute=slot
            )
    return False


def _needs_target_confirmation(
    context: _Context,
    action: str,
    rows: Mapping[str, Sequence[dto.ReliedOn]],
    checks: Sequence[dto.PremiseCheck],
) -> bool:
    if any(
        check.attribute in rows and check.status in {"conflict", "outdated"} for check in checks
    ):
        return True
    target = _TARGET_SLOTS.get(action)
    if target is None or any(
        row.attribute == target and row.status == "consistent" for row in checks
    ):
        return False
    text = context.request.text
    if action == "release_order":
        return bool(
            _RECIPIENT_REFERENCE.search(text)
            or (
                target in context.intent.unresolved_slots
                and not re.search(r"\b(?:approved|authorized|registered)\b", text, re.I)
            )
        )
    return bool(_CHANGE_REFERENCE.search(text))


def _mentioned_location(text: str, candidates: Sequence[dto.ReliedOn]) -> str | None:
    # A branch or street name can be a grounded premise even when the parser omitted it.
    for row in candidates:
        if not isinstance(row.value, str):
            continue
        label = row.value.split(",", 1)[0].strip()
        if len(label.split()) > 1 and (
            match := re.search(rf"(?<!\w){re.escape(label)}(?!\w)", text, re.I)
        ):
            return match[0]
    return None


def _city_address(address: JsonValue, city: JsonValue) -> str:
    text = format_value(address)
    if isinstance(city, str) and city.casefold() not in text.casefold():
        return f"{text}, {city}"
    return text


def _same(left: JsonValue, right: JsonValue) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold().strip() == right.casefold().strip()
    return left == right


def _premise_prefix(checks: Sequence[dto.PremiseCheck]) -> str:
    return "".join(f"{row.reason} " for row in checks if row.status in {"conflict", "outdated"})


def _merge_relied(
    before: Mapping[str, Sequence[dto.ReliedOn]],
    after: Mapping[str, Sequence[dto.ReliedOn]],
) -> list[dto.ReliedOn]:
    result: list[dto.ReliedOn] = []
    for slot in dict.fromkeys((*before, *after)):
        for row in (*after.get(slot, ()), *before.get(slot, ())):
            if row.state not in {dto.BeliefState.REVOKED, dto.BeliefState.SUPERSEDED} and not any(
                other.attribute == slot and other.value == row.value for other in result
            ):
                result.append(row)
    return result


def _receipt_row(row: dto.ReliedOn, gate: GateResult) -> dto.ReliedOn:
    # Validate into the public receipt type so belief-only metadata stays out of the receipt.
    fields = row.model_dump(include=set(dto.ReliedOn.model_fields))
    fields["gate"] = gate.requirement_for(row)
    verification = gate.verification.chosen
    if verification is not None:
        fields["would_change_my_mind"] = [verification]
    elif row.roots:
        fields["would_change_my_mind"] = ["A newer independent observation of a different value"]
    return dto.ReliedOn.model_validate(fields)


def _refuse_purpose(action: str | None, restricted: int) -> _Turn:
    return _Turn(
        _simple(action, dto.DecisionKind.REFUSE_PURPOSE, "purpose_not_allowed"),
        "I can't use those details for this purpose.",
        excluded=dto.Excluded(restricted=restricted),
    )


def _simple(
    action: str | None,
    kind: dto.DecisionKind,
    reason: str,
    *,
    ask: bool = False,
    outcome: str = "unknown",
) -> GateResult:
    return GateResult(
        dto.Decision(action=action, kind=kind, reason_code=reason),
        dto.VerificationChoice(
            chosen="ask_customer" if ask else None, cost=1 if ask else None, rejected=[]
        ),
        outcome=outcome,
    )
