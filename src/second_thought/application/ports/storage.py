"""Storage ports used by the use-case layer."""

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.domain.services.provenance import (
    Basis,
    ClaimOrigin,
    ClaimSlot,
    Hedge,
    Source,
    describe_source,
)

type ExtractionStatus = Literal["pending_extraction", "extracted", "extraction_failed", "shredded"]


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    id: str
    subject: str | None
    observed_at: datetime
    recorded_at: datetime
    status: ExtractionStatus
    request: dto.EventRequest | None = field(repr=False)

    @property
    def source(self) -> Source:
        request = self.payload()
        verification = request.verification or ("channel_match" if request.verified else "none")
        return describe_source(request.channel, request.who, verification)

    def payload(self) -> dto.EventRequest:
        if self.request is None:
            raise ValueError("The event payload is unavailable")
        return self.request

    @property
    def parents(self) -> tuple[str, ...]:
        if self.request is None:
            return ()
        return tuple(
            dict.fromkeys(
                self.request.derived_from
                + ([self.request.source_ref] if self.request.source_ref is not None else [])
            )
        )


@dataclass(frozen=True, slots=True)
class ClaimCandidate:
    attribute: str
    value: JsonValue = field(repr=False)
    quote: str | None = field(default=None, repr=False)
    basis: Basis = "stated"
    hedge: Hedge = "certain"
    polarity: Literal[-1, 1] = 1
    valid_from: datetime | None = None
    valid_from_hi: datetime | None = None
    premise_mention: bool = False


@dataclass(frozen=True, slots=True)
class LedgerClaim:
    event_id: str
    subject: str
    origin: ClaimOrigin
    recorded_at: datetime
    value: JsonValue = field(repr=False)
    quote: str | None = field(repr=False)
    extractor: str
    premises: tuple[str, ...] = ()


class ClaimExtractor(Protocol):
    @property
    def name(self) -> str: ...

    def extract(self, request: dto.EventRequest) -> Sequence[ClaimCandidate]: ...


class EventStore(Protocol):
    """Append-only ledger with an extraction lifecycle and sealed claim values."""

    def append(self, event: LedgerEvent) -> None: ...
    def get(self, event_id: str) -> LedgerEvent | None: ...
    def by_idempotency_key(self, key: str) -> LedgerEvent | None: ...
    def pending(self, subject: str, channel: str) -> Sequence[LedgerEvent]: ...
    def finish_extraction(self, event_id: str, *, succeeded: bool) -> None: ...
    def append_claims(self, claims: Sequence[LedgerClaim], *, status: str = "active") -> None: ...
    def claims_for(self, event_id: str) -> Sequence[dto.Claim]: ...
    def parent_claims(self, event: LedgerEvent) -> Sequence[ClaimOrigin]: ...
    def writeback_claims(
        self, event: LedgerEvent, slot: ClaimSlot, action_id: str | None
    ) -> Sequence[ClaimOrigin]: ...
    def clear_payload(self, event_id: str, *, receipt_id: str, shredded_at: datetime) -> None: ...


class BeliefStore(Protocol):
    """Subject-scoped belief projection and its historical snapshots."""

    def candidates(
        self,
        subject: str,
        attribute: str,
        *,
        valid_at: datetime | None = None,
        tx_at: datetime | None = None,
    ) -> Sequence[dto.Belief]: ...

    def list(self, subject: str) -> Sequence[dto.Belief]: ...
    def save(self, beliefs: Sequence[dto.Belief], *, recorded_at: datetime) -> None: ...
    def revoke(self, subject: str, attribute: str, *, receipt_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class JudgmentRecord:
    judgment: dto.Judgment
    model: str
    output: bytes | None = field(repr=False)
    input_refs: tuple[str, ...] = ()


class JudgmentLog(Protocol):
    def record(self, record: JudgmentRecord) -> None: ...
    def append(self, judgment: dto.Judgment, *, input_refs: Sequence[str]) -> None: ...
    def list(self, *, subject: str | None = None) -> Sequence[dto.Judgment]: ...
    def delete_by_inputs(self, input_refs: Sequence[str]) -> None: ...


class UnitOfWork(Protocol):
    def transaction(self) -> AbstractContextManager[None]:
        """Commit on success and roll back on exception."""
        ...


class SessionStore[Session](Protocol):
    def get(self, session_id: str) -> Session | None: ...
    def create(self, session_id: str) -> Session: ...
    def reset(self, session_id: str) -> Session: ...
    def delete(self, session_id: str) -> None: ...


class SystemOfRecord(Protocol):
    async def lookup(
        self, tool: dto.LookupTool, subject: str, attribute: str | None = None
    ) -> dto.SoRRecord | None: ...

    def list(self) -> Sequence[dto.SoRRecord]: ...
    def upsert(self, record: dto.SoRRecord) -> None: ...


@dataclass(frozen=True, slots=True)
class SealedRecord:
    dek_id: str
    ciphertexts: Mapping[str, bytes] = field(repr=False)


class KeyVault(Protocol):
    """Seal one or more columns under one independently shreddable record key."""

    def seal(
        self, subject: str, record_id: str, plaintexts: Mapping[str, bytes], *, table: str
    ) -> SealedRecord: ...

    def open(
        self,
        subject: str,
        ref: str,
        ciphertexts: Mapping[str, bytes],
        *,
        table: str,
        record_id: str,
    ) -> dict[str, bytes]: ...

    def shred(self, subject: str, ref: str) -> None: ...
    def value_key(self, subject: str, attribute: str, normalized_value: bytes) -> bytes: ...


class Signer(Protocol):
    @property
    def public_key(self) -> dto.SigningKey: ...

    def sign(self, payload: bytes) -> str: ...
    def verify(self, payload: bytes, signature: str) -> bool: ...


class Clock(Protocol):
    def now(self) -> datetime: ...

    def set(self, when: datetime) -> None: ...


class SearchDocument(dto.Contract):
    id: str
    subject: str
    attribute: str
    text: str
    purposes: list[dto.Purpose]
    model_id: str
    vector: list[float]


class SearchHit(dto.Contract):
    id: str
    score: float
    metadata: dict[str, JsonValue]


class SearchIndex(Protocol):
    def upsert(self, document: SearchDocument) -> None: ...
    def delete(self, subject: str, ids: Sequence[str]) -> None: ...
    def rebuild(self, subject: str) -> None: ...

    def full_text(
        self, subject: str, purpose: dto.Purpose, query: str, *, limit: int
    ) -> Sequence[SearchHit]: ...

    def vector(
        self,
        subject: str,
        purpose: dto.Purpose,
        embedding: Sequence[float],
        *,
        model_id: str,
        limit: int,
    ) -> Sequence[SearchHit]: ...


@dataclass(frozen=True, slots=True)
class SearchRequest:
    subject: str
    purpose: dto.Purpose
    query: str = field(repr=False)
    account_ref: str | None = None
    household_ref: str | None = None
    order_ref: str | None = None
    policy_ref: str | None = None


@dataclass(frozen=True, slots=True)
class HybridSearchResult:
    hits: tuple[SearchHit, ...]
    model_id: str
    degraded: bool


class HybridSearchIndex(Protocol):
    async def search(self, request: SearchRequest) -> HybridSearchResult: ...
    async def refresh(self) -> None: ...
    def delete(self, subject: str, ids: Sequence[str]) -> None: ...


@dataclass(frozen=True, slots=True)
class ImplicitConflict:
    cause_claim_id: str | None
    target: dto.Belief
    contradicted: bool
    judgment_hash: str


class EventModels(Protocol):
    def extract(self, event: LedgerEvent) -> tuple[Sequence[ClaimCandidate], dto.LlmCall]: ...
    def judge(
        self, event: LedgerEvent, claims: Sequence[LedgerClaim]
    ) -> tuple[Sequence[ImplicitConflict], dto.LlmCall | None]: ...
    def apply(self, event: LedgerEvent, conflicts: Sequence[ImplicitConflict]) -> None: ...
