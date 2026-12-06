"""Storage ports used by the use-case layer."""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol

from pydantic import JsonValue

from second_thought.application import dto


class EventStore(Protocol):
    """Append-only provenance ledger with independently erasable payloads."""

    def append(
        self, event: dto.Event, *, payload_ref: str, idempotency_key: str | None
    ) -> None: ...
    def get(self, event_id: str) -> dto.Event | None: ...
    def by_idempotency_key(self, subject: str | None, key: str) -> dto.Event | None: ...
    def list(self, subject: str, *, tx_at: datetime | None = None) -> Sequence[dto.Event]: ...
    def append_claims(self, claims: Sequence[dto.Claim]) -> None: ...
    def claims(self, subject: str, *, tx_at: datetime | None = None) -> Sequence[dto.Claim]: ...
    def delete_claims(self, claim_ids: Sequence[str]) -> None: ...
    def clear_payload(self, event_id: str, receipt_id: str) -> None: ...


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


class JudgmentLog(Protocol):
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


class KeyVault(Protocol):
    """A reference identifies one sealed record and its independently shreddable key."""

    def seal(self, subject: str, record_id: str, plaintext: bytes, *, aad: bytes) -> str: ...
    def open(self, subject: str, ref: str, *, aad: bytes) -> bytes: ...
    def shred(self, subject: str, ref: str) -> None: ...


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
