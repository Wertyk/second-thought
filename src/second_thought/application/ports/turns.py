"""Boundaries for template turns and their operational records."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from pydantic import JsonValue

from second_thought.application import dto


@dataclass(frozen=True, slots=True)
class TurnIntent:
    kind: Literal[
        "order", "refund", "return", "address", "question", "smalltalk", "action", "guidance"
    ]
    premises: dict[str, JsonValue] = field(default_factory=dict)
    order_id: str | None = None
    confirmation: bool = False
    attributes: tuple[str, ...] = ()
    action: str | None = None
    foreign_premises: tuple[str, ...] = ()
    unresolved_slots: tuple[str, ...] = ()


class TurnUnderstanding(Protocol):
    def understand(self, text: str) -> TurnIntent | None: ...


@dataclass(frozen=True, slots=True)
class RecordSnapshot:
    record: dto.SoRRecord
    observed_at: datetime
    effective_at: datetime
    version: str = ""


class RecordSimulator(Protocol):
    def lookup(
        self, tool: dto.LookupTool, subject: str, attribute: str | None, now: datetime
    ) -> RecordSnapshot | None: ...

    def list(self) -> Sequence[RecordSnapshot]: ...
    def upsert(self, snapshot: RecordSnapshot) -> None: ...


@dataclass(frozen=True, slots=True)
class ActionRevision:
    action: dto.Action
    agent: dto.Agent
    values: dict[str, JsonValue] = field(default_factory=dict)


class Operations(Protocol):
    def actions(
        self, subject: str, agent: dto.Agent, *, valid_at: datetime, tx_at: datetime
    ) -> list[ActionRevision]: ...

    def save_action(
        self, revision: ActionRevision, *, observed_at: datetime, recorded_at: datetime
    ) -> None: ...

    def save_receipt(
        self, receipt: dto.RelianceReceipt, turn_id: str, reply_id: str, beliefs: Sequence[str]
    ) -> None: ...

    def receipt(self, receipt_id: str) -> dto.RelianceReceipt: ...
    def calibration(self, now: datetime) -> dto.CalibrationResponse: ...
    def announced_area(self, event_id: str) -> str | None: ...

    def order(self, subject: str, order_id: str, now: datetime) -> tuple[datetime, str] | None: ...


@dataclass(frozen=True, slots=True)
class InterpretedTurn:
    intent: TurnIntent | None
    trace: dto.LlmCall


class TurnModels(Protocol):
    def interpret(
        self, request: dto.ChatTurnRequest, now: datetime, event_id: str | None = None
    ) -> InterpretedTurn: ...
    def phrase(
        self,
        request: dto.ChatTurnRequest,
        event_id: str,
        receipt: dto.RelianceReceipt,
        draft: str,
        *,
        read_only: bool = False,
    ) -> tuple[str, dto.LlmCall]: ...
    def allows(self, subject: str, purpose: dto.Purpose, belief: dto.Belief) -> bool: ...
