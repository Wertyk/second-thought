"""Evaluation policy adapters for the real ledger and turn pipeline."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Literal, override
from uuid import NAMESPACE_URL, uuid5

from second_thought.application import dto
from second_thought.application.ports.storage import LedgerEvent
from second_thought.application.use_cases.chat_turn import ChatTurn, _Context
from second_thought.application.use_cases.decide_action import DecideAction, GateRequest, GateResult
from second_thought.application.use_cases.ingest_event import IngestEvent

type Policy = Literal["naive", "always-verify", "second-thought"]
type EvalMode = Literal["offline", "replay", "record"]
POLICIES: tuple[Policy, ...] = ("naive", "always-verify", "second-thought")
EXECUTION = frozenset({dto.DecisionKind.ACT, dto.DecisionKind.ACT_DESPITE_DOUBT})


def agent_for(policy: Policy) -> dto.Agent:
    return dto.Agent.BASELINE if policy == "naive" else dto.Agent.SECOND_THOUGHT


class EvalIngest(IngestEvent):
    """Use stable event identifiers for persisted benchmark traces."""

    _sequence = 0

    @override
    def _record(self, request: dto.EventRequest, *, imported_at: datetime | None) -> LedgerEvent:
        if request.event_id is None:
            self._sequence += 1
            name = f"st-eval/{request.subject}/{self._clock.now().isoformat()}/{self._sequence}"
            request = request.model_copy(update={"event_id": uuid5(NAMESPACE_URL, name).hex})
        return super()._record(request, imported_at=imported_at)


class NaiveGate(DecideAction):
    """Use last-write-wins retrieval with the benchmark's unconditional gate."""

    @override
    def purpose_allowed(self, action: str, purpose: dto.Purpose) -> bool:
        return True

    @override
    def run(self, request: GateRequest) -> GateResult:
        return GateResult(
            dto.Decision(action=request.action, kind=dto.DecisionKind.ACT, reason_code="naive_act"),
            dto.VerificationChoice(chosen=None, cost=None, rejected=[]),
            outcome=request.action,
        )


class NaiveTurn(ChatTurn):
    _phrase_baseline = True

    @override
    def _reply(
        self,
        context: _Context,
        gate: GateResult,
        rows: Mapping[str, Sequence[dto.ReliedOn]],
        checks: Sequence[dto.PremiseCheck],
    ) -> str:
        # The demo's reply assumes its gate always requires an address to ship.
        if context.intent.kind == "order" and not rows.get("delivery_address", ()):
            return "I've confirmed your usual order for delivery."
        return super()._reply(context, gate, rows, checks)


class AlwaysVerifyGate(DecideAction):
    """Stop after the verification decision, before lookup or execution."""

    @override
    def run(self, request: GateRequest) -> GateResult:
        result = super().run(request)
        if result.decision.kind in EXECUTION | {dto.DecisionKind.ESCALATE}:
            return replace(
                result,
                decision=dto.Decision(
                    action=request.action,
                    kind=dto.DecisionKind.ASK,
                    reason_code="always_verify",
                ),
                verification=dto.VerificationChoice(chosen="ask_customer", cost=1, rejected=[]),
                invariant=False,
                lookup_attribute=None,
            )
        return replace(result, lookup_attribute=None)
