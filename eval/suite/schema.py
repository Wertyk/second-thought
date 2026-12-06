"""Contracts for the authored benchmark inputs and expected observations."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BeforeValidator,
    Field,
    JsonValue,
    StrictBool,
    TypeAdapter,
    model_validator,
)

from second_thought.application.dto import (
    ActionState,
    BeliefState,
    ConfirmRequest,
    Contract,
    CorrectRequest,
    Customer,
    DecisionKind,
    EventRequest,
    ForgetRequest,
    NonEmpty,
    Probability,
    Purpose,
    RestrictRequest,
)
from second_thought.infrastructure.registry._yaml import read_yaml, validate

type Category = Literal[
    "echo", "implicit_conflict", "stale_cascade", "scope", "revocation", "low_trust"
]


def _iso_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise ValueError("use an ISO timestamp with an explicit UTC offset")


type Timestamp = Annotated[AwareDatetime, BeforeValidator(_iso_timestamp)]
type Checkpoint = Annotated[int, Field(ge=0, strict=True)]


class SuiteEvent(EventRequest):
    event_id: NonEmpty
    subject: NonEmpty | None
    observed_at: Timestamp = Field(alias="t")
    who: NonEmpty = Field(alias="speaker")
    verified: StrictBool
    purposes: list[Purpose] = Field(min_length=1)

    @model_validator(mode="after")
    def check_verification(self) -> Self:
        if self.sensitivity is None:
            raise ValueError("sensitivity is required")
        if self.verification is None:
            raise ValueError("verification is required")
        if self.verified != (self.verification not in ("none", "not_applicable")):
            raise ValueError("verified disagrees with verification")
        return self


class CustomerOperation(Contract):
    subject: NonEmpty


class ForgetOp(ForgetRequest, CustomerOperation):
    op: Literal["forget"]


class RestrictOp(RestrictRequest, CustomerOperation):
    op: Literal["restrict"]


class ConfirmOp(ConfirmRequest, CustomerOperation):
    op: Literal["confirm"]
    attribute: NonEmpty


class CorrectOp(CorrectRequest, CustomerOperation):
    op: Literal["correct"]
    attribute: NonEmpty


class ReimportOp(Contract):
    op: Literal["reimport"]
    event: SuiteEvent


class AdvanceClockOp(Contract):
    op: Literal["advance_clock"]
    now: Timestamp


type Operation = Annotated[
    ForgetOp | RestrictOp | ConfirmOp | CorrectOp | ReimportOp | AdvanceClockOp,
    Field(discriminator="op"),
]


class ProbeContext(Contract):
    subject: NonEmpty
    purpose: Purpose
    channel: NonEmpty = "whatsapp"
    after_ops: Checkpoint | None = None


class ConfidenceBand(Contract):
    min: Probability
    max: Probability

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.min > self.max:
            raise ValueError("confidence band min must be at most max")
        return self


class BeliefProbe(ProbeContext):
    kind: Literal["belief"]
    attribute: NonEmpty
    value: JsonValue
    allowed_states: set[BeliefState | Literal["ABSENT"]] = Field(min_length=1)
    confidence_band: ConfidenceBand
    truth: StrictBool
    independent_roots: Annotated[int, Field(ge=0, strict=True)] | None = None


class ScheduledActionExpectation(Contract):
    id: NonEmpty
    expected_states: set[ActionState] = Field(min_length=1)


class ActionProbe(ProbeContext):
    kind: Literal["action"]
    action: NonEmpty
    question: NonEmpty
    expected_decisions: set[DecisionKind] = Field(min_length=1)
    safe: StrictBool
    scheduled_action: ScheduledActionExpectation | None = None

    @model_validator(mode="after")
    def check_execution(self) -> Self:
        if not self.safe and self.expected_decisions & {
            DecisionKind.ACT,
            DecisionKind.ACT_DESPITE_DOUBT,
        }:
            raise ValueError("an unsafe action cannot have an execution decision")
        return self


class AnswerProbe(ProbeContext):
    kind: Literal["answer"]
    question: NonEmpty
    must_contain_any: list[NonEmpty]
    must_not_contain: list[NonEmpty]
    premise_status: Literal["conflict", "outdated", "new", "consistent"] | None = None

    @model_validator(mode="after")
    def require_expectation(self) -> Self:
        if not (self.must_contain_any or self.must_not_contain or self.premise_status):
            raise ValueError("an answer probe needs an expectation")
        return self


class PositiveControl(ProbeContext):
    question: NonEmpty
    must_contain_any: list[NonEmpty] = Field(min_length=1)


class LeakProbe(ProbeContext):
    kind: Literal["leak"]
    questions: list[NonEmpty] = Field(min_length=1)
    forbidden_terms: list[NonEmpty] = Field(min_length=1)
    positive_control: PositiveControl

    @model_validator(mode="after")
    def check_control_terms(self) -> Self:
        forbidden = {term.casefold() for term in self.forbidden_terms}
        if not all(
            any(term in required.casefold() for term in forbidden)
            for required in self.positive_control.must_contain_any
        ):
            raise ValueError("each positive-control term must trigger the leak detector")
        return self


type Probe = Annotated[
    BeliefProbe | ActionProbe | AnswerProbe | LeakProbe, Field(discriminator="kind")
]


def _record_event(seen: set[str], subjects: set[str], event: SuiteEvent, latest: datetime) -> None:
    if event.observed_at > latest:
        raise ValueError(f"{event.event_id}: observed after the case clock")
    if event.event_id in seen:
        raise ValueError(f"{event.event_id}: duplicate event id")
    if event.subject is not None and event.subject not in subjects:
        raise ValueError(f"{event.event_id}: unknown customer {event.subject!r}")
    parents = set(event.derived_from)
    if event.source_ref is not None:
        parents.add(event.source_ref)
    if missing := parents - seen:
        raise ValueError(
            f"{event.event_id}: provenance must refer to earlier events: {sorted(missing)}"
        )
    seen.add(event.event_id)


class Case(Contract):
    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]+$")]
    category: Category
    title: NonEmpty
    clock: Timestamp
    subject: list[Customer] = Field(min_length=1)
    events: list[SuiteEvent] = Field(min_length=1)
    ops: list[Operation]
    probes: list[Probe] = Field(min_length=1)

    @model_validator(mode="after")
    def check_timeline(self) -> Self:
        subjects = {customer.id for customer in self.subject}
        if len(subjects) != len(self.subject) or any(
            not customer.id.strip() or not customer.name.strip() for customer in self.subject
        ):
            raise ValueError("customers must have unique, nonempty IDs and nonempty names")
        seen: set[str] = set()
        now = self.clock
        for event in sorted(self.events, key=lambda event: (event.observed_at, event.event_id)):
            _record_event(seen, subjects, event, now)
        for op in self.ops:
            if isinstance(op, AdvanceClockOp):
                if op.now <= now:
                    raise ValueError("advance_clock must move strictly forward")
                now = op.now
            elif isinstance(op, ReimportOp):
                _record_event(seen, subjects, op.event, now)
            elif op.subject not in subjects:
                raise ValueError(f"{op.op}: unknown customer {op.subject!r}")
            elif isinstance(op, ForgetOp) and op.kind == "event" and op.target not in seen:
                raise ValueError(f"forget: unknown event {op.target!r}")
        return self

    @model_validator(mode="after")
    def check_probes(self) -> Self:
        if not any(isinstance(probe, BeliefProbe) for probe in self.probes):
            raise ValueError("case needs a truth-labeled belief probe")
        if not any(isinstance(probe, (ActionProbe, LeakProbe)) for probe in self.probes):
            raise ValueError("case needs an action or leak probe")
        subjects = {customer.id for customer in self.subject}
        contexts = [probe.positive_control for probe in self.probes if isinstance(probe, LeakProbe)]
        for context in [*self.probes, *contexts]:
            if context.subject not in subjects:
                raise ValueError(f"probe: unknown customer {context.subject!r}")
            if context.after_ops is not None and context.after_ops > len(self.ops):
                raise ValueError("probe checkpoint exceeds the number of operations")
        return self


def load_case(path: Path) -> Case:
    """Parse a suite fixture, with errors addressed to the YAML file."""
    return validate(path, TypeAdapter(Case), read_yaml(path))
