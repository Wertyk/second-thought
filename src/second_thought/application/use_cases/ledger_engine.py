"""Delivery-facing engine for the ledger and belief projection."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Never

from second_thought.application import dto
from second_thought.application.use_cases.engine import OperationConflict
from second_thought.application.use_cases.ingest_event import EventImport, IngestEvent
from second_thought.application.use_cases.read_beliefs import BaselineFact, ReadBeliefs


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
    def __init__(self, ingest_event: IngestEvent, clock: SimClock, beliefs: ReadBeliefs) -> None:
        self._ingest_event = ingest_event
        self._clock = clock
        self._beliefs = beliefs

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

    def _unavailable(self, *_args: object, **_kwargs: object) -> Never:
        raise OperationConflict("This operation is unavailable in the evidence ledger slice")

    meta = reset = chat_turn = confirm = correct = _unavailable
    forget_preview = forget = restrict = lift_restriction = consent = _unavailable
    graph = actions = resume = cancel = verify = sor = set_sor = _unavailable
    receipt = verify_receipt = signing_key = leak_probe = _unavailable
    calibration = eval_results = judgments = _unavailable
