"""Delivery-facing engine for the ledger and belief projection."""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Never

from second_thought.application import dto
from second_thought.application.ports.storage import (
    HybridSearchIndex,
    HybridSearchResult,
    JudgmentLog,
    SearchRequest,
)
from second_thought.application.ports.turns import Operations
from second_thought.application.use_cases.chat_turn import ChatTurn
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.application.use_cases.forget import Forget
from second_thought.application.use_cases.ingest_event import EventImport, IngestEvent
from second_thought.application.use_cases.read_beliefs import BaselineFact, ReadBeliefs
from second_thought.application.use_cases.resolve_evidence import ResolveEvidence


class SimClock:
    def __init__(self, now: datetime) -> None:
        self.set(now)

    def now(self) -> datetime:
        return self._now

    def set(self, when: datetime) -> None:
        if when.utcoffset() is None:
            raise ValueError("The simulation clock requires a timezone")
        self._now = when


class LedgerEngine:
    def __init__(  # noqa: PLR0913, PLR0917
        self,
        ingest_event: IngestEvent,
        clock: SimClock,
        beliefs: ReadBeliefs,
        turns: ChatTurn,
        resolve: ResolveEvidence,
        operations: Operations,
        meta: dto.MetaResponse,
        *,
        privacy: Forget,
        read_receipt_transcript: Callable[[str], dto.RelianceReceipt],
        read_baseline_receipt: Callable[[str, bool], dto.RelianceReceipt],
        search: HybridSearchIndex | None = None,
        eval_results: Callable[[], dto.EvalResultsResponse] | None = None,
        eval_calibration: Callable[[], list[dto.CalibrationSeries]] | None = None,
        runtime_meta: Callable[[dto.MetaResponse], dto.MetaResponse] | None = None,
        judgment_log: JudgmentLog | None = None,
        retire_event: Callable[[str, str, datetime], None] | None = None,
    ) -> None:
        self._ingest_event = ingest_event
        self._clock = clock
        self._beliefs = beliefs
        self._turns = turns
        self._resolve = resolve
        self._operations = operations
        self._meta = meta
        self._eval_results = eval_results
        self._eval_calibration = eval_calibration
        self._runtime_meta = runtime_meta
        self._judgment_log = judgment_log
        self._privacy = privacy
        self._read_receipt_transcript = read_receipt_transcript
        self._read_baseline_receipt = read_baseline_receipt
        self._search = search
        self._retire_event = retire_event

    def meta(self) -> dto.MetaResponse:
        meta = self._meta.model_copy(update={"now": self._clock.now()})
        return self._runtime_meta(meta) if self._runtime_meta is not None else meta

    def ingest(self, request: dto.EventRequest) -> dto.EventResponse:
        return self._ingest_event.execute(request)

    def ingest_batch(self, request: dto.BatchEventRequest) -> dto.BatchEventResponse:
        results = [self.ingest(event) for event in request.events]
        return dto.BatchEventResponse(
            results=results, blocked_count=sum(row.blocked_count for row in results)
        )

    def import_events(self, entries: Sequence[EventImport]) -> dto.BatchEventResponse:
        """Replay a trusted stream without advancing the simulation clock."""
        results = [self._ingest_event.import_event(entry) for entry in entries]
        return dto.BatchEventResponse(
            results=results, blocked_count=sum(row.blocked_count for row in results)
        )

    def clock(self, request: dto.ClockRequest) -> dto.ClockResponse:
        with self._privacy.store.maintenance():
            if request.now is not None:
                now = request.now
            elif request.advance_seconds is not None:
                try:
                    now = self._clock.now() + timedelta(seconds=request.advance_seconds)
                except OverflowError as error:
                    raise OperationConflict(
                        "Clock advance exceeds the supported date range"
                    ) from error
            else:
                now = self._clock.now()
            self._beliefs.projection.refresh(now)
            self._clock.set(now)
            self._privacy.expire()
            return dto.ClockResponse(now=now)

    def belief(self, subject: str, attribute: str) -> dto.BeliefResponse:
        return self._beliefs.belief(subject, attribute)

    def inspector(self, subject: str, query: dto.InspectorQuery) -> dto.InspectorResponse:
        return self._beliefs.inspector(subject, query)

    def as_of(self, subject: str, query: dto.AsOfQuery) -> dto.AsOfResponse:
        return self._beliefs.as_of(subject, query)

    def baseline_fact(self, subject: str, attribute: str) -> BaselineFact | None:
        return self._beliefs.projection.baseline(subject, attribute)

    def baseline_events(self, subject: str) -> dict[str, dto.EventRequest]:
        return self._beliefs.projection.baseline_events(subject)

    def retire_event(self, subject: str, event_id: str) -> None:
        if self._retire_event is None:
            raise OperationConflict("Event retirement is unavailable")
        self._retire_event(subject, event_id, self._clock.now())

    def forget_baseline_events(self, event_ids: Sequence[str]) -> None:
        self._privacy.store.finish_baseline(event_ids)

    def chat_turn(self, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        return self._chat_turn(request, read_only=False)

    def probe_turn(self, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        return self._chat_turn(request, read_only=True)

    def _chat_turn(self, request: dto.ChatTurnRequest, *, read_only: bool) -> dto.ChatTurnResponse:
        if (
            dto.Agent.SECOND_THOUGHT in request.agents
            and (reply := self._privacy.chat(request, read_only=read_only)) is not None
        ):
            return self._turns.privacy_turn(request, reply)
        if read_only:
            return self._turns.probe(request)
        return self._turns.execute(request)

    def actions(
        self, subject: str, *, agent: dto.Agent = dto.Agent.SECOND_THOUGHT
    ) -> dto.ActionsResponse:
        now = self._clock.now()
        self._beliefs.require_subject(subject)
        return dto.ActionsResponse(
            actions=[
                row.action
                for row in self._turns.actions(subject, agent, now)
                if self._beliefs.purpose_allowed(subject, row.action.purpose, now)
            ]
        )

    def graph(self, subject: str, query: dto.GraphQuery) -> dto.GraphResponse:
        return self._beliefs.graph(subject, query)

    def verify(self, tool: dto.LookupTool, request: dto.VerifyRequest) -> dto.VerifyResponse:
        return self._resolve.verify(tool, request)

    def sor(self) -> dto.SoRResponse:
        return self._resolve.sor()

    def set_sor(self, record: dto.SoRRecord) -> dto.SoRRecord:
        return self._resolve.set_sor(record)

    def confirm(
        self,
        subject: str,
        attribute: str,
        request: dto.ConfirmRequest,
    ) -> dto.FeedbackResponse:
        return self._resolve.feedback(subject, attribute, request)

    def correct(
        self,
        subject: str,
        attribute: str,
        request: dto.CorrectRequest,
    ) -> dto.FeedbackResponse:
        self._beliefs.require_subject(subject)
        return self._resolve.feedback(subject, attribute, request)

    def receipt(self, receipt_id: str, *, include_transcript: bool = False) -> dto.Receipt:
        self._privacy.recover()
        read = self._read_receipt_transcript if include_transcript else self._operations.receipt
        if (receipt := self._privacy.store.receipt(receipt_id)) is not None:
            return receipt
        try:
            return read(receipt_id)
        except ResourceNotFound:
            return self._read_baseline_receipt(receipt_id, include_transcript)

    def session_db_path(self) -> Path:
        return self._privacy.session_db_path()

    async def search(self, request: SearchRequest) -> HybridSearchResult:
        if self._search is None:
            raise OperationConflict("Search is unavailable")
        return await self._search.search(request)

    def forget_preview(self, subject: str, request: dto.ForgetRequest) -> dto.ForgetPreview:
        return self._privacy.preview(subject, request)

    def forget(self, subject: str, request: dto.ForgetRequest) -> dto.ForgetResponse:
        return self._privacy.execute(subject, request)

    def restrict(self, subject: str, request: dto.RestrictRequest) -> dto.RestrictionResponse:
        return self._privacy.restrict(subject, request)

    def lift_restriction(self, subject: str, restriction_id: str) -> dto.RestrictionResponse:
        return self._privacy.lift(subject, restriction_id)

    def consent(
        self, subject: str, request_id: str, request: dto.ConsentRequest
    ) -> dto.ConsentResponse:
        return self._privacy.consent(subject, request_id, request)

    def signing_key(self) -> dto.SigningKey:
        return self._privacy.signing_key()

    def verify_receipt(self, request: dto.VerifyReceiptRequest) -> dto.VerifyReceiptResponse:
        return self._privacy.verify(request)

    def calibration(self) -> dto.CalibrationResponse:
        session = self._operations.calibration(self._clock.now())
        if self._eval_calibration is None:
            return session
        try:
            evaluation = self._eval_calibration()
        except ResourceNotFound:
            return session
        return dto.CalibrationResponse(
            series=[*session.series, *evaluation],
            sources=session.sources,
            synthetic=session.synthetic or bool(evaluation),
        )

    def eval_results(self) -> dto.EvalResultsResponse:
        if self._eval_results is None:
            raise ResourceNotFound("Evaluation results are unavailable")
        return self._eval_results()

    def _unavailable(self, *_args: object, **_kwargs: object) -> Never:
        raise OperationConflict("This operation is unavailable in the evidence ledger slice")

    def judgments(self, subject: str | None = None) -> dto.JudgmentsResponse:
        if self._judgment_log is None:
            self._unavailable()
        return dto.JudgmentsResponse(judgments=list(self._judgment_log.list(subject=subject)))

    reset = _unavailable
    resume = cancel = _unavailable

    def leak_probe(self, request: dto.LeakProbeRequest) -> dto.LeakProbeResponse:
        return self._privacy.leak_probe(request)
