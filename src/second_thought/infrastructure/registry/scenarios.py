"""Load replayable customer scenarios without writing to the event ledger."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from graphlib import CycleError, TopologicalSorter
from itertools import groupby
from pathlib import Path
from typing import Annotated, Self

from pydantic import AfterValidator, AwareDatetime, Field, JsonValue, TypeAdapter, model_validator

from second_thought.application.dto import (
    ChatTurnRequest,
    Contract,
    Customer,
    EventRequest,
    LookupTool,
    NonEmpty,
    SoRRecord,
)
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.infrastructure.registry._yaml import (
    DATA_VERSION,
    DataValidationError,
    check_version,
    read_yaml,
    validate,
)

DEFAULT_SCENARIOS_DIR = Path("data/scenarios")


def _demo_offset(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(hours=3):
        raise ValueError("expected an explicit +03:00 offset")
    return value


type DemoTimestamp = Annotated[AwareDatetime, AfterValidator(_demo_offset)]


class _SeedEvent(EventRequest):
    event_id: NonEmpty
    observed_at: DemoTimestamp
    recorded_at: DemoTimestamp | None = None

    @property
    def transaction_time(self) -> datetime:
        return self.recorded_at or self.observed_at

    @model_validator(mode="after")
    def check_event(self) -> Self:
        if self.transaction_time < self.observed_at:
            raise ValueError("recorded_at precedes observed_at")
        if self.verification is None:
            raise ValueError("verification is required for seed events")
        if self.verified != (self.verification not in ("none", "not_applicable")):
            raise ValueError("verified disagrees with verification")
        return self


class DemoTurn(Contract):
    id: NonEmpty
    observed_at: DemoTimestamp
    verified: bool
    request: ChatTurnRequest


class _SoRSnapshot(Contract):
    tool: LookupTool
    subject: NonEmpty
    observed_at: DemoTimestamp
    effective_at: DemoTimestamp | None = None
    fields: dict[str, JsonValue] = Field(min_length=1)


class _ScenarioFile(Contract):
    version: Annotated[int, Field(strict=True)]
    merchant: NonEmpty
    demo_now: DemoTimestamp
    customer: Customer
    events: list[_SeedEvent] = Field(min_length=1)
    turns: list[DemoTurn] = Field(default_factory=list)
    sor_records: list[_SoRSnapshot] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ScenarioSoRRecord:
    record: SoRRecord
    observed_at: datetime
    effective_at: datetime


@dataclass(frozen=True, slots=True)
class ScenarioSet:
    version: int
    merchant: str
    demo_now: datetime
    customers: tuple[Customer, ...]
    imports: tuple[EventImport, ...]
    sor_records: tuple[ScenarioSoRRecord, ...]
    turns: tuple[DemoTurn, ...]

    @property
    def events(self) -> tuple[EventRequest, ...]:
        """Expose normal event requests without their trusted import timestamps."""
        return tuple(entry.request for entry in self.imports)


def _check_links(events: dict[str, tuple[Path, _SeedEvent]]) -> None:
    for event_id, (path, event) in events.items():
        links = [("derived_from", parent) for parent in event.derived_from]
        if event.source_ref is not None:
            links.append(("source_ref", event.source_ref))
        for key, parent in links:
            if parent not in events:
                raise DataValidationError(
                    f"{path}: events.{event_id}.{key}: unknown event {parent!r}"
                )
            if events[parent][1].transaction_time > event.transaction_time:
                raise DataValidationError(
                    f"{path}: events.{event_id}.{key}: {parent!r} was recorded later"
                )


def _imports(scenarios: list[tuple[Path, _ScenarioFile]]) -> tuple[EventImport, ...]:
    events: dict[str, tuple[Path, _SeedEvent]] = {}
    for path, scenario in scenarios:
        for event in scenario.events:
            key = f"{path}: events.{event.event_id}"
            if event.event_id in events:
                raise DataValidationError(f"{key}: duplicate event id")
            policy_subjects = {
                row.subject for row in scenario.sor_records if row.tool == LookupTool.POLICY
            }
            if event.subject not in (scenario.customer.id, None) and (
                event.channel != "policy_doc" or event.subject not in policy_subjects
            ):
                raise DataValidationError(f"{key}.subject: expected {scenario.customer.id} or null")
            events[event.event_id] = (path, event)
    _check_links(events)
    ordered = sorted(
        (event for _, event in events.values()), key=lambda e: (e.transaction_time, e.event_id)
    )
    imports = []
    for _, simultaneous in groupby(ordered, key=lambda e: e.transaction_time):
        group = {event.event_id: event for event in simultaneous}
        dependencies = {
            event_id: [
                parent
                for parent in (*event.derived_from, event.source_ref)
                if parent is not None and parent in group
            ]
            for event_id, event in group.items()
        }
        try:
            event_ids = tuple(TopologicalSorter(dependencies).static_order())
        except CycleError as error:
            raise DataValidationError("Scenario events contain circular provenance") from error
        for event_id in event_ids:
            event = group[event_id]
            request = EventRequest.model_validate(event.model_dump(exclude={"recorded_at"}))
            imports.append(EventImport(request, event.transaction_time))
    return tuple(imports)


def _sor_records(scenarios: list[tuple[Path, _ScenarioFile]]) -> tuple[ScenarioSoRRecord, ...]:
    records = [
        ScenarioSoRRecord(
            SoRRecord(
                tool=snapshot.tool, subject=snapshot.subject, attribute=attribute, value=value
            ),
            snapshot.observed_at,
            snapshot.effective_at or snapshot.observed_at,
        )
        for _, scenario in scenarios
        for snapshot in scenario.sor_records
        for attribute, value in snapshot.fields.items()
    ]
    return tuple(
        sorted(
            records,
            key=lambda row: (
                row.observed_at,
                row.effective_at,
                row.record.tool,
                row.record.subject,
                row.record.attribute,
            ),
        )
    )


def load_scenarios(directory: Path = DEFAULT_SCENARIOS_DIR) -> ScenarioSet:
    """Load YAML scenarios in transaction order, with dependencies before their copies."""
    adapter = TypeAdapter(_ScenarioFile)
    scenarios = [
        (path, validate(path, adapter, read_yaml(path)))
        for path in sorted(directory.glob("*.yaml"))
    ]
    if not scenarios:
        raise DataValidationError(f"{directory}: no scenario YAML files")

    first = scenarios[0][1]
    customers: dict[str, Customer] = {}
    turns: dict[str, DemoTurn] = {}
    for path, scenario in scenarios:
        check_version(path, scenario.version)
        if scenario.merchant != first.merchant:
            raise DataValidationError(f"{path}: merchant: expected {first.merchant!r}")
        if scenario.demo_now != first.demo_now:
            raise DataValidationError(f"{path}: demo_now: expected {first.demo_now.isoformat()}")
        customer = scenario.customer
        if customer.id in customers:
            raise DataValidationError(f"{path}: customer.id: duplicate customer {customer.id!r}")
        customers[customer.id] = customer
        for turn in scenario.turns:
            key = f"{path}: turns.{turn.id}"
            if turn.id in turns:
                raise DataValidationError(f"{key}: duplicate turn id")
            if turn.request.subject != customer.id:
                raise DataValidationError(f"{key}.request.subject: expected {customer.id}")
            turns[turn.id] = turn

    return ScenarioSet(
        version=DATA_VERSION,
        merchant=first.merchant,
        demo_now=first.demo_now,
        customers=tuple(customers[key] for key in sorted(customers)),
        imports=_imports(scenarios),
        sor_records=_sor_records(scenarios),
        turns=tuple(sorted(turns.values(), key=lambda turn: (turn.observed_at, turn.id))),
    )
