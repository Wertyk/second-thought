"""Read current and historical beliefs through the same ledger projection."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import Clock, LedgerClaim, LedgerEvent, UnitOfWork
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.domain.model.registry import Registry


class Projection(Protocol):
    def refresh(self, now: datetime) -> None: ...
    def record(
        self,
        event: LedgerEvent,
        claims: Sequence[LedgerClaim],
        now: datetime,
        *,
        resolution: bool = False,
        learn: bool = True,
    ) -> None: ...
    def delta(self, event: LedgerEvent, now: datetime) -> dto.GraphDelta: ...
    def graph(self, subject: str, *, valid_at: datetime, tx_at: datetime) -> dto.GraphResponse: ...
    def conflicts(self, event_id: str) -> list[dto.Conflict]: ...
    def events(
        self, subject: str, tx_at: datetime, attribute: str | None = None
    ) -> list[dto.Event]: ...
    def current(
        self, subject: str, now: datetime, attribute: str | None = None
    ) -> list[dto.Belief]: ...

    def snapshot(
        self, subject: str, attribute: str, *, valid_at: datetime, tx_at: datetime
    ) -> list[dto.Belief]: ...

    def baseline(self, subject: str, attribute: str) -> BaselineFact | None: ...


class BaselineFact(dto.Contract):
    """The latest assertion in a slot and its naive mention-based confidence."""

    value: JsonValue
    event_id: str
    recorded_at: datetime
    mentions: int
    confidence: float


def event_dto(event: LedgerEvent) -> dto.Event:
    request = event.request
    status = (
        "shredded"
        if event.status == "shredded"
        else ("unassigned" if event.subject is None else "recorded")
    )
    return dto.Event(
        id=event.id,
        subject=event.subject,
        observed_at=event.observed_at,
        recorded_at=event.recorded_at,
        status=status,
        channel=request.channel if request else "shredded",
        who=request.who if request else "redacted",
        verified=request.verified if request else False,
        text=request.text if request else None,
        fields=request.fields if request else {},
        derived_from=list(event.parents),
        purposes=request.purposes if request else [],
    )


_INACTIVE = {dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED}


def _select(beliefs: Sequence[dto.Belief]) -> dto.Belief | None:
    return next(
        (belief for belief in beliefs if belief.state not in _INACTIVE),
        next(iter(beliefs), None),
    )


class ReadBeliefs:
    def __init__(
        self,
        projection: Projection,
        clock: Clock,
        registry: Registry,
        uow: UnitOfWork,
        customers: Sequence[dto.Customer],
    ) -> None:
        self.projection = projection
        self._clock = clock
        self._registry = registry
        self._uow = uow
        self._customers = {customer.id: customer for customer in customers}

    def _attribute(self, attribute: str) -> None:
        if attribute not in self._registry.attributes:
            raise ResourceNotFound(f"Unknown attribute {attribute}")

    def _customer(self, subject: str, events: Sequence[dto.Event]) -> dto.Customer:
        if not events and subject not in self._customers:
            raise ResourceNotFound(f"Unknown subject {subject}")
        return self._customers.get(subject) or dto.Customer(id=subject, name=subject)

    def require_subject(self, subject: str) -> None:
        self._customer(subject, self.projection.events(subject, self._clock.now()))

    def belief(self, subject: str, attribute: str) -> dto.BeliefResponse:
        self._attribute(attribute)
        now = self._clock.now()
        with self._uow.transaction():
            candidates = self.projection.current(subject, now, attribute)
            if not candidates:
                raise ResourceNotFound(f"Unknown belief {attribute} for {subject}")
            evidence = self.projection.events(subject, now, attribute)
        return dto.BeliefResponse(
            subject=subject, attribute=attribute, candidates=candidates, evidence=evidence
        )

    def inspector(self, subject: str, query: dto.InspectorQuery) -> dto.InspectorResponse:
        now = self._clock.now()
        with self._uow.transaction():
            events = self.projection.events(subject, now)
            customer = self._customer(subject, events)
            groups: dict[str, list[dto.Belief]] = {}
            for belief in self.projection.current(subject, now):
                if belief.state != dto.BeliefState.REVOKED and (
                    query.purpose is None or query.purpose in belief.purposes
                ):
                    groups.setdefault(belief.category, []).append(belief)
        return dto.InspectorResponse(
            customer=customer,
            groups=groups,
            revoked=[],
            restrictions=[],
            pending_consents=[],
            events=events if query.purpose is None else [],
        )

    def graph(self, subject: str, query: dto.GraphQuery) -> dto.GraphResponse:
        now = self._clock.now()
        valid_at, tx_at = query.valid_at or now, query.tx_at or now
        with self._uow.transaction():
            self._customer(subject, self.projection.events(subject, max(now, tx_at)))
            return self.projection.graph(subject, valid_at=valid_at, tx_at=tx_at)

    def as_of(self, subject: str, query: dto.AsOfQuery) -> dto.AsOfResponse:
        self._attribute(query.attribute)
        now = self._clock.now()
        valid_at, tx_at = query.valid_at or now, query.tx_at or now
        with self._uow.transaction():
            self._customer(subject, self.projection.events(subject, max(now, tx_at)))
            historical = _select(
                self.projection.snapshot(subject, query.attribute, valid_at=valid_at, tx_at=tx_at)
            )
            current = _select(self.projection.current(subject, now, query.attribute))
        return dto.AsOfResponse(
            subject=subject,
            attribute=query.attribute,
            valid_at=valid_at,
            tx_at=tx_at,
            belief=historical,
            current=current,
            changed=historical != current,
        )
