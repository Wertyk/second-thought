"""Delivery-facing engine for the ledger and belief projection."""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Never

from second_thought.application import dto
from second_thought.application.ports.storage import JudgmentLog
from second_thought.application.ports.turns import Operations
from second_thought.application.use_cases.chat_turn import ChatTurn
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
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
        eval_results: Callable[[], dto.EvalResultsResponse] | None = None,
        eval_calibration: Callable[[], list[dto.CalibrationSeries]] | None = None,
        runtime_meta: Callable[[dto.MetaResponse], dto.MetaResponse] | None = None,
        judgment_log: JudgmentLog | None = None,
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

    def meta(self) -> dto.MetaResponse:
        meta = self._meta.model_copy(update={"now": self._clock.now()})
        return self._runtime_meta(meta) if self._runtime_meta is not None else meta

    def ingest(self, request: dto.EventRequest) -> dto.EventResponse:
        return self._ingest_event.execute(request)

    def ingest_batch(self, request: dto.BatchEventRequest) -> dto.BatchEventResponse:
        return dto.BatchEventResponse(
            results=[self.ingest(event) for event in request.events], blocked_count=0
        )

    def import_events(self, entries: Sequence[EventImport]) -> dto.BatchEventResponse:
        """Replay a trusted stream without advancing the simulation clock."""
        return dto.BatchEventResponse(
            results=[self._ingest_event.import_event(entry) for entry in entries], blocked_count=0
        )

    def clock(self, request: dto.ClockRequest) -> dto.ClockResponse:
        if request.now is not None:
            now = request.now
        elif request.advance_seconds is not None:
            try:
                now = self._clock.now() + timedelta(seconds=request.advance_seconds)
            except OverflowError as error:
                raise OperationConflict("Clock advance exceeds the supported date range") from error
        else:
            now = self._clock.now()
        self._beliefs.projection.refresh(now)
        self._clock.set(now)
        return dto.ClockResponse(now=now)

    def belief(self, subject: str, attribute: str) -> dto.BeliefResponse:
        return self._beliefs.belief(subject, attribute)

    def inspector(self, subject: str, query: dto.InspectorQuery) -> dto.InspectorResponse:
        return self._beliefs.inspector(subject, query)

    def as_of(self, subject: str, query: dto.AsOfQuery) -> dto.AsOfResponse:
        return self._beliefs.as_of(subject, query)

    def baseline_fact(self, subject: str, attribute: str) -> BaselineFact | None:
        return self._beliefs.projection.baseline(subject, attribute)

    def chat_turn(self, request: dto.ChatTurnRequest) -> dto.ChatTurnResponse:
        return self._turns.execute(request)

    def actions(
        self, subject: str, *, agent: dto.Agent = dto.Agent.SECOND_THOUGHT
    ) -> dto.ActionsResponse:
        now = self._clock.now()
        self._beliefs.require_subject(subject)
        return dto.ActionsResponse(
            actions=[
                row.action
                for row in self._operations.actions(subject, agent, valid_at=now, tx_at=now)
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
        return self._resolve.feedback(subject, attribute, request.value, confirmation=True)

    def correct(
        self,
        subject: str,
        attribute: str,
        request: dto.CorrectRequest,
    ) -> dto.FeedbackResponse:
        self._beliefs.require_subject(subject)
        return self._resolve.feedback(subject, attribute, request.value, confirmation=False)

    def receipt(self, receipt_id: str) -> dto.RelianceReceipt:
        return self._operations.receipt(receipt_id)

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
    forget_preview = forget = restrict = lift_restriction = consent = _unavailable
    resume = cancel = _unavailable
    verify_receipt = signing_key = leak_probe = _unavailable
