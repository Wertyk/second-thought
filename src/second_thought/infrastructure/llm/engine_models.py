"""Map versioned model proposals to the synchronous engine's narrow ports."""

import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Literal

from second_thought.application import dto
from second_thought.application.ports.models import (
    ChatContext,
    ChatModel,
    ChatModelRequest,
    ChatModelResult,
)
from second_thought.application.ports.storage import (
    ClaimCandidate,
    Clock,
    ImplicitConflict,
    LedgerClaim,
    LedgerEvent,
)
from second_thought.application.ports.turns import InterpretedTurn, TurnIntent
from second_thought.application.use_cases.chat_turn import CHAT_ACTIONS
from second_thought.application.use_cases.ingest_event import (
    claim_scope,
    explicit_scope,
    scoped_references,
)
from second_thought.application.use_cases.read_beliefs import Projection
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.llm.chat_model import deferred_judgments
from second_thought.infrastructure.llm.evidence import ModelEvidence
from second_thought.infrastructure.llm.loop import ModelLoop
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.llm.postchecks import Postchecks
from second_thought.infrastructure.llm.prompts import models

_ORDER_ID = re.compile(r"\b([A-Z][A-Z0-9]*[-]?\d{2,})\b", re.I)
_ACTIONS: dict[str, Literal["order", "refund", "return"]] = {
    "schedule_delivery": "order",
    "refund.instant_no_photo": "refund",
    "approve_return": "return",
}
_PRIVACY = {"forget_request", "restrict_request", "consent_reply"}
_RESTRICTED_STATES = {dto.BeliefState.REVOKED, dto.BeliefState.SUPERSEDED}
_REFS: tuple[models.BeliefRef, ...] = ("b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8")
_CHANGE_CUE = re.compile(
    r"\b(?:new|moved|moving|relocat\w*|chang\w*|switch\w*|replac\w*|updated|"
    r"cancel\w*|no longer|instead|from now on)\b",
    re.I,
)


class EngineModels:
    def __init__(  # noqa: PLR0913
        self,
        chat: ChatModel,
        loop: ModelLoop,
        offline: OfflineRules,
        *,
        registry: Registry,
        projection: Projection,
        clock: Clock,
        evidence: ModelEvidence,
        checks: Postchecks,
    ) -> None:
        self._chat = chat
        self._loop = loop
        self._offline = offline
        self._registry = registry
        self._projection = projection
        self._clock = clock
        self._evidence = evidence
        self._checks = checks
        self._attributes = [
            models.Attribute(name=name, label=spec.label, category=spec.category)
            for name, spec in sorted(registry.attributes.items())
        ]
        self._actions = [
            models.Action(name=name, slots=list(registry.actions[name].slots))
            for name in sorted(_ACTIONS.keys() | CHAT_ACTIONS)
            if name in registry.actions
        ]

    def _call(self, prompt: str, data: models.Input, context: ChatContext) -> ChatModelResult:
        # A turn may have an open write transaction on the calling thread.
        # Persist audit records there, after the async adapter has returned.
        writes = []
        token = deferred_judgments.set(writes)
        try:
            result = self._loop.run(
                self._chat.complete(
                    ChatModelRequest(
                        prompt=models.prompt_id(prompt), input=data.model_dump(mode="json")
                    ),
                    context=context,
                )
            )
        finally:
            deferred_judgments.reset(token)
            for write in writes:
                write()
        return result

    def interpret(
        self, request: dto.ChatTurnRequest, now: datetime, event_id: str | None = None
    ) -> InterpretedTurn:
        result = self._call(
            "understand_turn",
            models.UnderstandInput(
                text=request.text,
                observed_at=now,
                registry=self._attributes,
                actions=self._actions,
            ),
            ChatContext(
                "default",
                request.subject,
                (event_id,) if event_id is not None else (),
                persist_judgment=event_id is not None,
            ),
        )
        parsed = models.UnderstandOutput.model_validate(result.output)
        fallback = self._offline.understand(request.text)
        if parsed.intent in _PRIVACY or re.search(
            r"\b(?:forget|restrict|consent)\b", request.text, re.I
        ):
            return InterpretedTurn(None, result.trace)
        intent = self._intent(parsed, request.text) if result.trace.mode != "offline" else None
        if (
            fallback is not None
            and fallback.kind == "refund"
            and (
                intent is None
                or intent.kind in {"question", "smalltalk", "guidance"}
                or (
                    (
                        intent.action == "refund.standard"
                        or (
                            intent.action == "issue_refund"
                            and not self._offline.requests_refund_transfer(request.text)
                        )
                    )
                    and request.purpose != dto.Purpose.PAYMENTS
                )
            )
        ):
            intent = replace(
                fallback,
                foreign_premises=tuple(
                    dict.fromkeys(
                        (*fallback.foreign_premises, *(intent.foreign_premises if intent else ()))
                    )
                ),
            )
        if (
            fallback is not None
            and fallback.kind == "order"
            and (
                intent is None
                or intent.action in {"ship_order", "reorder"}
                or intent.kind in {"order", "question", "smalltalk"}
            )
        ):
            intent = replace(
                fallback, premises={**fallback.premises, **(intent.premises if intent else {})}
            )
        if (
            intent is not None
            and intent.kind == "refund"
            and (fallback is None or fallback.kind != "refund")
            and not self._offline.requests_photo_waiver(request.text)
        ):
            intent = TurnIntent("question", attributes=("loyalty_tier",))
        if intent is not None and fallback is not None:
            if intent.kind == fallback.kind:
                intent = replace(
                    intent,
                    premises={**fallback.premises, **intent.premises},
                    attributes=tuple(dict.fromkeys((*intent.attributes, *fallback.attributes))),
                    foreign_premises=tuple(
                        dict.fromkeys((*intent.foreign_premises, *fallback.foreign_premises))
                    ),
                )
            elif intent.kind in {"question", "smalltalk"} and (
                not intent.attributes
                or (fallback.kind == "return" and fallback.order_id is not None)
                or fallback.action == "quote_price"
            ):
                # A return eligibility question still needs the return gate and policy lookup.
                intent = fallback
        if intent is not None and intent.kind == "question" and not intent.attributes:
            intent = replace(intent, attributes=tuple(intent.premises))
        if (
            intent is not None
            and intent.kind == "question"
            and self._offline.asks_dietary_reason(request.text)
        ):
            intent = replace(intent, attributes=("dietary_restriction", "health_condition"))
        return InterpretedTurn(intent or fallback or TurnIntent("smalltalk"), result.trace)

    def reveals(self, category: str, reply: str, subject: str) -> bool | None:
        result = self._call(
            "leak_judge",
            models.LeakJudgeInput(category=category, reply=reply),
            ChatContext("default", subject, persist_judgment=False),
        )
        judge = models.LeakJudgeOutput.model_validate(result.output)
        if result.trace.mode == "offline":
            return None
        return judge.reveals and bool(judge.quote and judge.quote.strip() and judge.quote in reply)

    @staticmethod
    def _intent(parsed: models.UnderstandOutput, text: str) -> TurnIntent | None:  # noqa: PLR0911
        premises = {row.attribute: row.value for row in parsed.premises if _self(row)}
        foreign = tuple(
            row.attribute for row in parsed.premises if row.third_party_label is not None
        )
        if parsed.intent == "action_request" and parsed.action_type in CHAT_ACTIONS:
            return TurnIntent(
                "action",
                premises,
                action=parsed.action_type,
                foreign_premises=foreign,
                unresolved_slots=tuple(parsed.unresolved_slots),
            )
        if parsed.intent == "action_request" and parsed.action_type in _ACTIONS:
            kind = _ACTIONS[parsed.action_type]
            order = _ORDER_ID.search(text) if kind == "return" else None
            return TurnIntent(
                kind,
                premises,
                order_id=order[1].upper() if order else None,
                foreign_premises=foreign,
                unresolved_slots=tuple(parsed.unresolved_slots),
            )
        if parsed.intent in {"correction", "confirmation"}:
            for row in (*parsed.claims, *parsed.premises):
                if row.attribute == "delivery_address" and _self(row):
                    return TurnIntent("address", {row.attribute: row.value}, confirmation=True)
            return None
        if parsed.intent == "question":
            return TurnIntent(
                "question",
                premises,
                attributes=tuple(parsed.question_attributes),
                foreign_premises=foreign,
            )
        if parsed.intent == "damage_guidance":
            return TurnIntent("guidance")
        return TurnIntent("smalltalk") if parsed.intent == "smalltalk" else None

    def extract(self, event: LedgerEvent) -> tuple[Sequence[ClaimCandidate], dto.LlmCall]:
        request = event.payload()
        result = self._call(
            "extract_claims",
            models.ExtractInput(
                text=request.text or "",
                channel=request.channel,
                role=event.source.role,
                observed_at=event.observed_at.astimezone(self._clock.now().tzinfo),
                registry=self._attributes,
            ),
            ChatContext("default", request.subject or "", (event.id,)),
        )
        if result.trace.mode == "offline":
            normalized = request.model_copy(update={"observed_at": event.observed_at})
            return self._offline.extract(normalized), result.trace
        parsed = models.ExtractOutput.model_validate(result.output)
        structured = self._offline.extract(request.model_copy(update={"text": None}))
        owned = {claim.attribute for claim in structured}
        claims = [
            ClaimCandidate(
                row.attribute,
                row.value,
                row.evidence_quote,
                basis=row.basis,
                hedge=row.hedge,
                polarity=row.polarity,
                valid_from=row.valid_time.from_iso,
                valid_from_hi=row.valid_time.to_iso if row.valid_time.kind == "future" else None,
            )
            for row in parsed.claims
            if (
                (_self(row) and row.scope.ref in (None, event.subject))
                or (
                    row.third_party_label is None
                    and row.scope.ref is not None
                    and (spec := self._registry.attributes.get(row.attribute)) is not None
                    and claim_scope(request, spec) == (row.scope.kind, row.scope.ref)
                )
            )
            and row.attribute not in owned
            and row.basis != "question_premise"
        ]
        return (*structured, *claims), result.trace

    def allows(self, subject: str, purpose: dto.Purpose, belief: dto.Belief) -> bool:
        return (
            purpose in belief.purposes
            and purpose in self._registry.attributes[belief.attribute].allowed_purposes
            and self._evidence.permits(subject, belief.attribute, belief.value, purpose)
        )

    def judge(
        self, event: LedgerEvent, claims: Sequence[LedgerClaim]
    ) -> tuple[Sequence[ImplicitConflict], dto.LlmCall | None]:
        if event.subject is None:
            return (), None
        payload = event.payload()
        if explicit_scope(payload) is not None or scoped_references(payload):
            return (), None
        text = payload.text or ""
        if not text:
            return (), None
        prior = [
            belief
            for name in self._registry.attributes
            for belief in self._projection.snapshot(
                event.subject, name, valid_at=event.observed_at, tx_at=event.recorded_at
            )
            if belief.state not in _RESTRICTED_STATES and self._evidence.owns_default_slot(belief)
        ]
        for claim in claims:
            if (
                claim.quote is None
                or claim.quote not in text
                or claim.origin.provenance.basis == "presupposed"
            ):
                continue
            attribute = claim.origin.slot.attribute
            spec = self._registry.attributes[attribute]
            linked = {edge.attr for edge in spec.depends_on}
            choices = [
                belief
                for belief in prior
                if (
                    belief.attribute != attribute
                    and belief.attribute not in linked
                    and self._registry.attributes[belief.attribute].category.split(".", 1)[0]
                    == spec.category.split(".", 1)[0]
                    and belief.state not in _RESTRICTED_STATES
                    and not any(
                        edge.attr == attribute
                        for edge in self._registry.attributes[belief.attribute].depends_on
                    )
                    and any(
                        self.allows(event.subject, purpose, belief)
                        for purpose in event.payload().purposes
                    )
                )
            ]
            if choices:
                return self._judge(event, claim, choices)
        if (
            payload.verified
            and event.source.role == "customer"
            and not event.parents
            and not claims
            and not payload.meta
            and _CHANGE_CUE.search(text)
        ):
            choices = [
                belief
                for belief in prior
                if belief.state in {dto.BeliefState.KNOWN, dto.BeliefState.LIKELY}
                and (
                    any(self.allows(event.subject, purpose, belief) for purpose in payload.purposes)
                    or (
                        belief.category.startswith("location.")
                        and dto.Purpose.SUPPORT in payload.purposes
                    )
                )
            ]
            if choices:
                return self._judge(event, None, choices)
        return (), None

    def _judge(
        self, event: LedgerEvent, claim: LedgerClaim | None, choices: Sequence[dto.Belief]
    ) -> tuple[Sequence[ImplicitConflict], dto.LlmCall]:
        subject = choices[0].subject
        neighbours = dict(
            zip(
                _REFS,
                sorted(choices, key=lambda row: (row.attribute, -row.p, str(row.value))),
                strict=False,
            )
        )
        refs = tuple(
            dict.fromkeys(
                [event.id, *(root.event_id for row in neighbours.values() for root in row.roots)]
            )
        )
        result = self._call(
            "judge_implicit",
            models.JudgeInput(
                evidence=models.Evidence(
                    quote=event.payload().text or "",
                    attribute=claim.origin.slot.attribute if claim is not None else "",
                    value=claim.value if claim is not None else None,
                    observed_at=event.observed_at.astimezone(self._clock.now().tzinfo),
                ),
                beliefs=[
                    models.BeliefRefInput(
                        ref=ref,
                        attribute=belief.attribute,
                        value=belief.value
                        if any(
                            self.allows(subject, purpose, belief)
                            for purpose in event.payload().purposes
                        )
                        else None,
                        state=belief.state,
                    )
                    for ref, belief in neighbours.items()
                ],
            ),
            ChatContext("default", subject, refs),
        )
        verdicts = models.JudgeOutput.model_validate(result.output).verdicts
        return [
            ImplicitConflict(
                claim.origin.claim_id if claim is not None else None,
                neighbours[verdict.ref],
                verdict.verdict == "contradicted",
                result.trace.hash,
            )
            for verdict in verdicts
            if verdict.verdict != "unaffected"
        ], result.trace

    def apply(self, event: LedgerEvent, conflicts: Sequence[ImplicitConflict]) -> None:
        self._evidence.apply_implicit(event, conflicts)

    def phrase(
        self,
        request: dto.ChatTurnRequest,
        event_id: str,
        receipt: dto.RelianceReceipt,
        draft: str,
        *,
        read_only: bool = False,
    ) -> tuple[str, dto.LlmCall]:
        caveat = receipt.decision.kind in {
            dto.DecisionKind.ACT_DESPITE_DOUBT,
            dto.DecisionKind.VERIFY,
        }
        if receipt.decision.kind == dto.DecisionKind.ACT_DESPITE_DOUBT:
            draft = f"The exact details might be different. {draft}"
        purpose = receipt.purpose or dto.Purpose.SUPPORT
        protected = self._evidence.protected(request.subject, purpose)
        checks = tuple(check.reason for check in receipt.premise_checks if check.reason in draft)
        # Preserve the question and its alternatives when the gate asks the customer.
        ask = (
            draft
            if draft.endswith("?") and receipt.decision.reason_code != "conversation"
            else None
        )
        required = (*checks, *((ask,) if ask is not None else ()))
        if receipt.decision.kind == dto.DecisionKind.VERIFY:
            required += ("might be wrong",)
        if "The verified return window" in draft:
            required += (draft[draft.index("The verified return window") :],)
        if receipt.decision.reason_code in {"address_confirmed", "conversation"}:
            required += tuple(str(row.value) for row in receipt.relied_on)
        context = ChatContext("default", request.subject, (event_id,), protected, draft, required)
        data = models.PhraseInput(
            message=request.text,
            decision=receipt.decision.kind,
            caveat_style="explicit_doubt" if caveat else "none",
            draft=draft,
            ask=ask,
        )
        if receipt.decision.action == "reply_language" and receipt.decision.kind in {
            dto.DecisionKind.ACT,
            dto.DecisionKind.ACT_DESPITE_DOUBT,
        }:
            data.language = next(
                (
                    str(row.value)
                    for row in receipt.relied_on
                    if row.attribute == "preferred_language"
                ),
                data.language,
            )
        safety = data.model_copy(update={"caveat_style": "none", "decision": dto.DecisionKind.ASK})
        if not self._checks.phrase_safe(request.text, safety, context):
            data.message = ""
        if not self._checks.phrase_safe(draft, safety, context):
            data.draft = data.ask = None
        data.allowed_facts = [
            models.AllowedFact(
                label=row.attribute,
                value=row.value,
                state=row.state,
                probability=round(row.p, 2),
                source=row.roots[0].channel if row.roots else "",
                age_days=int(row.freshness.age_days),
            )
            for row in receipt.relied_on
            if self._evidence.permits(request.subject, row.attribute, row.value, purpose)
            and (
                row.state not in {dto.BeliefState.STALE, dto.BeliefState.CONTESTED}
                or str(row.value) in draft
            )
        ]
        refs = tuple(
            dict.fromkeys(
                [event_id, *(root.event_id for row in receipt.relied_on for root in row.roots)]
            )
        )
        context = replace(context, event_ids=refs, persist_judgment=not read_only)
        result = self._call("phrase_answer", data, context)
        return models.PhraseOutput.model_validate(result.output).reply, result.trace


def _self(row: models.ClaimProposal) -> bool:
    return row.scope.kind == "self" and row.third_party_label is None
