"""Model and spending boundaries."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import Field, JsonValue, PositiveInt

from second_thought.application import dto

type EmbedPrefix = Literal["search_document", "search_query"]


class ChatModelRequest(dto.Contract):
    prompt: str
    model: str = ""
    input: dict[str, JsonValue] = Field(repr=False)
    max_output_tokens: PositiveInt | None = None


@dataclass(frozen=True, slots=True)
class ProtectedValue:
    attribute: str
    digest: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class ChatContext:
    """Trusted request metadata. None of these fields are sent to the model."""

    session_id: str
    subject: str
    event_ids: tuple[str, ...] = ()
    protected_values: tuple[ProtectedValue, ...] = ()
    template_reply: str | None = field(default=None, repr=False)
    required_phrases: tuple[str, ...] = field(default=(), repr=False)
    persist_judgment: bool = True


class ChatModelResult(dto.Contract):
    output: JsonValue = Field(repr=False)
    trace: dto.LlmCall
    input_tokens: dto.Count
    output_tokens: dto.Count
    valid: bool
    repaired: bool
    budget_exhausted: bool = False


class ReplayMiss(LookupError):
    """The configured replay policy requires a fixture for this input hash."""

    def __init__(self, key: str) -> None:
        super().__init__(f"No replay fixture for {key}")
        self.key = key


class ChatModel(Protocol):
    async def complete(
        self, request: ChatModelRequest, *, context: ChatContext
    ) -> ChatModelResult: ...


@dataclass(frozen=True, slots=True)
class EmbeddingBatch:
    model_id: str
    dim: int
    vectors: tuple[tuple[float, ...], ...] = field(repr=False)
    degraded: bool = False


class Embedder(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def dim(self) -> int: ...

    async def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...
    async def embed_query(self, text: str) -> Sequence[float]: ...
    async def embed_batch(self, texts: Sequence[str], *, prefix: EmbedPrefix) -> EmbeddingBatch: ...


class BudgetGuard(Protocol):
    """Reserve spending before a call and settle it with the actual cost (zero on failure)."""

    def reserve(self, session_id: str, estimated_usd: Decimal, *, now: datetime) -> str | None: ...

    def settle(self, reservation_id: str, actual_usd: Decimal) -> None: ...
    def remaining(self, session_id: str, *, now: datetime) -> Decimal: ...
