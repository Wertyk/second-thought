"""Delivery-facing engine for the evidence ledger slice."""

from datetime import datetime, timedelta
from typing import Never

from second_thought.application import dto
from second_thought.application.use_cases.engine import OperationConflict
from second_thought.application.use_cases.ingest_event import IngestEvent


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
    def __init__(self, ingest_event: IngestEvent, clock: SimClock) -> None:
        self._ingest_event = ingest_event
        self._clock = clock

    def ingest(self, request: dto.EventRequest) -> dto.EventResponse:
        return self._ingest_event.execute(request)

    def ingest_batch(self, request: dto.BatchEventRequest) -> dto.BatchEventResponse:
        return dto.BatchEventResponse(
            results=[self.ingest(event) for event in request.events], blocked_count=0
        )

    def clock(self, request: dto.ClockRequest) -> dto.ClockResponse:
        if request.now is not None:
            self._clock.set(request.now)
        elif request.advance_seconds is not None:
            try:
                self._clock.set(self._clock.now() + timedelta(seconds=request.advance_seconds))
            except OverflowError as error:
                raise OperationConflict("Clock advance exceeds the supported date range") from error
        return dto.ClockResponse(now=self._clock.now())

    def _unavailable(self, *_args: object, **_kwargs: object) -> Never:
        raise OperationConflict("This operation is unavailable in the evidence ledger slice")

    meta = reset = chat_turn = inspector = belief = confirm = correct = _unavailable
    forget_preview = forget = restrict = lift_restriction = consent = _unavailable
    graph = as_of = actions = resume = cancel = verify = sor = set_sor = _unavailable
    receipt = verify_receipt = signing_key = leak_probe = _unavailable
    calibration = eval_results = judgments = _unavailable
