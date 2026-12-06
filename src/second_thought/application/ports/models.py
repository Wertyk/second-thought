"""Model and spending boundaries."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from pydantic import JsonValue

from second_thought.application import dto


class ChatModelRequest(dto.Contract):
    prompt: str
    model: str
    input: dict[str, JsonValue]
    max_output_tokens: int


class ChatModelResult(dto.Contract):
    output: JsonValue
    trace: dto.LlmCall
    input_tokens: dto.Count
    output_tokens: dto.Count
    valid: bool
    repaired: bool


class ChatModel(Protocol):
    async def complete(self, request: ChatModelRequest) -> ChatModelResult: ...


class Embedder(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def dim(self) -> int: ...

    async def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...
    async def embed_query(self, text: str) -> Sequence[float]: ...


class BudgetGuard(Protocol):
    """Reserve spending before a call and settle it with the actual cost (zero on failure)."""

    def reserve(self, session_id: str, estimated_usd: Decimal, *, now: datetime) -> str | None: ...

    def settle(self, reservation_id: str, actual_usd: Decimal) -> None: ...
    def remaining(self, session_id: str, *, now: datetime) -> Decimal: ...
