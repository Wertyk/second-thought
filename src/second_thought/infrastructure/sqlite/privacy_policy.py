"""Live tombstones, consent quarantine, and purpose restrictions."""

import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from sqlite3 import Connection, Row
from typing import Protocol, cast
from uuid import uuid4

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import (
    ClaimCandidate,
    KeyVault,
    LedgerClaim,
    LedgerEvent,
)
from second_thought.application.ports.turns import ActionRevision
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.forget_plan import in_category
from second_thought.domain.services.leak_detection import lexicon_match, match_restatement
from second_thought.domain.services.normalization import normalize_text
from second_thought.domain.services.provenance import basis_for
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations, _canonical

_EXPLICIT = re.compile(r"\b(?:i(?:['\u2019]m| am| have| take| use| was diagnosed)|my)\b", re.I)

_NGRAM_TOKENS = re.compile(r"\w+|[^\w\s]")


class FingerprintVault(KeyVault, Protocol):
    def reference_token(self, kind: str, value: str) -> str: ...


def value_key(
    vault: KeyVault, registry: Registry, subject: str, attribute: str, value: JsonValue
) -> bytes:
    if isinstance(value, str):
        value = normalize_text(registry, attribute, value)
    return vault.value_key(subject, attribute, _canonical(value, attribute))


def value_hmac(vault: FingerprintVault, key: bytes) -> bytes:
    return bytes.fromhex(vault.reference_token("forget-value", key.hex()))


def _text_values(text: str, kind: str) -> Iterator[JsonValue]:
    tokens = list(_NGRAM_TOKENS.finditer(text))
    for index, first in enumerate(tokens):
        if kind == "object" and first.group() != "{":
            continue
        for last in tokens[index:]:
            if kind == "object" and last.group() != "}":
                continue
            snippet = text[first.start() : last.end()]
            try:
                value = json.loads(snippet)
            except ValueError, RecursionError:
                continue
            if (kind, type(value)) in {("object", dict), ("integer", int), ("boolean", bool)}:
                yield cast("JsonValue", value)


def text_fingerprint_match(  # noqa: PLR0913
    vault: FingerprintVault,
    registry: Registry,
    subject: str,
    attribute: str,
    text: str,
    *,
    digests: set[bytes],
) -> JsonValue:
    kind = registry.attributes[attribute].value_type

    def matches(value: JsonValue) -> bool:
        return value_hmac(vault, value_key(vault, registry, subject, attribute, value)) in digests

    if kind == "string":
        return match_restatement(text, fingerprint_matches=matches).fingerprint
    return next((value for value in _text_values(text, kind) if matches(value)), None)


@dataclass(frozen=True)
class Tombstones:
    rows: Sequence[Row]
    exceptions: set[tuple[str, str, bytes]]

    def applies(self, row: Row, attribute: str, digest: bytes) -> bool:
        return (row["tombstone_id"], attribute, digest) not in self.exceptions

    def matches(self, row: Row, attribute: str, category: str, digest: bytes) -> bool:
        return bool(
            (
                row["scope"] == "subject"
                or (
                    row["attribute"] == attribute
                    if row["attribute"] is not None
                    else row["category"] is not None and in_category(category, row["category"])
                )
            )
            and (row["value_hmac"] is None or row["value_hmac"] == digest)
            and self.applies(row, attribute, digest)
        )

    def matching(self, attribute: str, category: str, digest: bytes) -> Row | None:
        return next(
            (row for row in self.rows if self.matches(row, attribute, category, digest)), None
        )


def read_tombstones(
    conn: Connection, vault: FingerprintVault, subject: str, *, tx_at: datetime | None = None
) -> Tombstones:
    cutoff = to_millis(tx_at) if tx_at is not None else None
    return Tombstones(
        conn.execute(
            """SELECT * FROM tombstones
            WHERE subject_id = ? AND scope <> 'event' ORDER BY rowid DESC""",
            (subject,),
        ).fetchall(),
        {
            (row["tombstone_id"], row["attribute"], value_hmac(vault, row["value_key"]))
            for row in conn.execute(
                """SELECT x.* FROM tombstone_exceptions x JOIN tombstones t USING (tombstone_id)
                WHERE t.subject_id = ? AND x.effective_at IS NOT NULL
                AND (? IS NULL OR x.effective_at <= ?)""",
                (subject, cutoff, cutoff),
            )
        },
    )


def restricted_attributes(
    conn: Connection,
    registry: Registry,
    subject: str,
    purpose: dto.Purpose,
    *,
    lifted_after: int | None = None,
) -> set[str]:
    return {
        attribute
        for (target,) in conn.execute(
            """SELECT category FROM restrictions WHERE subject_id = ? AND purpose = ?
            AND (lifted_at IS NULL OR lifted_at > ?)""",
            (subject, purpose, lifted_after),
        )
        for attribute in _target_attributes(registry, target)
    }


def _target_attributes(registry: Registry, target: str) -> set[str]:
    if target in registry.attributes:
        return {target}
    return {
        attr
        for attr, spec in registry.attributes.items()
        if in_category(spec.category, target.replace(":", "."))
    }


def payload_parts(value: JsonValue) -> Iterator[JsonValue]:
    yield value
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from payload_parts(child)
    elif isinstance(value, list):
        for child in value:
            yield from payload_parts(child)


def restriction_dto(row: Row) -> dto.Restriction:
    return dto.Restriction(
        id=row["restriction_id"],
        subject=row["subject_id"],
        attribute=row["category"],
        purpose=row["purpose"],
        applied_at=from_millis(row["recorded_at"]),
    )


class SQLitePrivacyPolicy:
    def __init__(  # noqa: PLR0913, PLR0917
        self,
        database: SQLiteDatabase,
        ledger: SQLiteLedger,
        vault: SQLiteKeyVault,
        registry: Registry,
        beliefs: SQLiteBeliefs,
        operations: SQLiteOperations,
    ) -> None:
        self.db = database
        self.ledger = ledger
        self.vault = vault
        self.registry = registry
        self.beliefs = beliefs
        self.operations = operations

    def target_attributes(self, target: str) -> set[str]:
        return _target_attributes(self.registry, target)

    def value_hmac(self, key: bytes) -> bytes:
        return value_hmac(self.vault, key)

    def _key(self, subject: str, attribute: str, value: JsonValue) -> bytes:
        return value_key(self.vault, self.registry, subject, attribute, value)

    def _match(self, tombstones: Tombstones, attribute: str, key: bytes) -> Row | None:
        return tombstones.matching(
            attribute, self.registry.attributes[attribute].category, self.value_hmac(key)
        )

    def _protected_attributes(self, tombstones: Tombstones) -> set[str]:
        return {
            attribute
            for row in tombstones.rows
            if row["scope"] != "subject"
            for attribute in self.target_attributes(row["attribute"] or row["category"] or "")
        }

    def _payload_matches(
        self, request: dto.EventRequest, tombstones: Tombstones
    ) -> dict[str, tuple[Row, JsonValue]]:
        subject = request.subject
        if subject is None or not tombstones.rows:
            return {}
        matches: dict[str, tuple[Row, JsonValue]] = {}
        for row in tombstones.rows:
            if row["scope"] == "subject":
                matches.setdefault("*", (row, None))
        other_payload = list(payload_parts([request.fields, request.meta]))
        for attribute in sorted(self._protected_attributes(tombstones)):
            match = self._payload_match(
                subject,
                attribute,
                tombstones,
                (request.fields.get(attribute), request.text or ""),
                other_payload,
            )
            if match is not None:
                matches[attribute] = match
        return matches

    def _payload_match(
        self,
        subject: str,
        attribute: str,
        tombstones: Tombstones,
        explicit: tuple[JsonValue, str],
        other_payload: Sequence[JsonValue],
    ) -> tuple[Row, JsonValue] | None:
        provided, text = explicit
        if (
            provided is not None
            and (
                match := self._match(tombstones, attribute, self._key(subject, attribute, provided))
            )
            is not None
        ):
            return match, provided

        spec = self.registry.attributes[attribute]
        lexicon = self.registry.lexicons.categories.get(spec.lexicon or "", ())
        digests = {
            row["value_hmac"]
            for row in tombstones.rows
            if row["attribute"] == attribute
            and row["value_hmac"] is not None
            and tombstones.applies(row, attribute, row["value_hmac"])
        }
        for index, part in enumerate((text, *other_payload)):
            if isinstance(part, str):
                for term in dict.fromkeys(match_restatement(part, lexicon).terms):
                    key = self._key(subject, attribute, term)
                    if (match := self._match(tombstones, attribute, key)) is not None:
                        return match, term if index == 0 else None
            if not digests:
                continue
            value = (
                text_fingerprint_match(
                    self.vault, self.registry, subject, attribute, part, digests=digests
                )
                if isinstance(part, str)
                else part
            )
            if value is not None:
                key = self._key(subject, attribute, value)
                if (
                    self.value_hmac(key) in digests
                    and (match := self._match(tombstones, attribute, key)) is not None
                ):
                    return match, value if index == 0 else None
        return None

    def preflight(self, event: LedgerEvent) -> bool:
        """Keep known forbidden payloads on the local extraction path."""
        if event.subject is None:
            return False
        return bool(
            self._payload_matches(
                event.payload(), self._tombstones(event.subject, event.recorded_at)
            )
        ) or any(
            (parent := self.ledger.get(ref)) is not None and parent.status == "shredded"
            for ref in event.parents
        )

    def erased_payload(self, request: dto.EventRequest) -> bool:
        """Filter scenario text even if a fresh statement has since received consent."""
        if request.subject is None:
            return False
        tombstones = self._tombstones(request.subject)
        return bool(self._payload_matches(request, Tombstones(tombstones.rows, set())))

    def _tombstones(self, subject: str, tx_at: datetime | None = None) -> Tombstones:
        with self.db.snapshot() as conn:
            return read_tombstones(conn, self.vault, subject, tx_at=tx_at)

    def permits(self, subject: str, attribute: str, value: JsonValue, purpose: dto.Purpose) -> bool:
        spec = self.registry.attributes.get(attribute)
        if spec is None or purpose not in spec.allowed_purposes:
            return False
        with self.db.snapshot() as conn:
            return attribute not in restricted_attributes(
                conn, self.registry, subject, purpose
            ) and (
                self._match(
                    self._tombstones(subject), attribute, self._key(subject, attribute, value)
                )
                is None
            )

    def protected_digests(self, subject: str, purpose: dto.Purpose) -> set[tuple[str, bytes]]:
        with self.db.snapshot() as conn:
            tombstones = self._tombstones(subject)
            restricted = restricted_attributes(conn, self.registry, subject, purpose)
            erased = {
                (row["attribute"], row["value_hmac"])
                for row in tombstones.rows
                if row["value_hmac"] is not None and row["attribute"] is not None
            }
            recorded = {
                (row["attribute"], self.value_hmac(row["value_key"]))
                for row in conn.execute(
                    "SELECT DISTINCT attribute, value_key FROM claims WHERE subject_id = ?",
                    (subject,),
                )
            }
            return {
                (attribute, digest)
                for attribute, digest in erased | recorded
                if (spec := self.registry.attributes.get(attribute)) is not None
                and (
                    attribute in restricted
                    or purpose not in spec.allowed_purposes
                    or tombstones.matching(attribute, spec.category, digest) is not None
                )
            }

    def explicit_candidates(
        self,
        event: LedgerEvent,
        candidates: Sequence[ClaimCandidate],
    ) -> Sequence[ClaimCandidate]:
        if event.subject is None or event.source.role != "customer":
            return candidates
        proposed = {candidate.attribute for candidate in candidates}
        return (
            *candidates,
            *(
                ClaimCandidate(attr, value)
                for attr, (_, value) in self._payload_matches(
                    event.payload(),
                    self._tombstones(event.subject, event.recorded_at),
                ).items()
                if value is not None and attr not in proposed and self._explicit(event, attr)
            ),
        )

    def screen(
        self,
        event: LedgerEvent,
        claims: Sequence[LedgerClaim],
    ) -> tuple[LedgerEvent, Sequence[LedgerClaim]]:
        if event.subject is None:
            return event, claims
        tombstones = self._tombstones(event.subject, event.recorded_at)
        matches = self._payload_matches(event.payload(), tombstones)
        tainted = any(
            (parent := self.ledger.get(ref)) is not None and parent.status == "shredded"
            for ref in event.parents
        )
        active: list[LedgerClaim] = []
        handled: set[str] = set()
        for claim in claims:
            attr = claim.origin.slot.attribute
            basis = claim.origin.provenance.basis
            match = self._match(tombstones, attr, claim.origin.slot.value_key)
            if match is None:
                if not tainted or not claim.origin.provenance.relay_chain:
                    active.append(claim)
                continue
            handled.add(attr)
            matches.pop(attr, None)
            if basis == "stated" and self._explicit(event, attr):
                self._pending_claim(event, match, replace(claim, quote=None))
            else:
                self._blocked(event, attr, basis, match)
        for attr, (match, _) in matches.items():
            basis = basis_for(event.source, "stated", linked=bool(event.parents))
            self._blocked(event, attr, basis, match)

        if not (handled or matches or tainted):
            return event, claims
        kept = [
            replace(claim, quote=None)
            for claim in active
            if not self._claim_restates(event.subject, claim, tombstones)
        ]
        with self.db.connection() as conn:
            conn.execute("DELETE FROM event_links WHERE child_event_id = ?", (event.id,))
            self.ledger.clear_payload(
                event.id, receipt_id="privacy-screen", shredded_at=event.recorded_at
            )
            self.ledger.append_claims(kept)
            conn.executemany(
                "INSERT INTO redacted_evidence VALUES (?)",
                ((claim.origin.claim_id,) for claim in kept),
            )
        self.beliefs.refresh(event.recorded_at)
        return replace(event, request=None, status="shredded"), ()

    def _claim_restates(self, subject: str, claim: LedgerClaim, tombstones: Tombstones) -> bool:
        parts = list(payload_parts(claim.value))
        return any(
            self._payload_match(subject, attribute, tombstones, (None, ""), parts) is not None
            for attribute in self._protected_attributes(tombstones)
        )

    @staticmethod
    def _explicit(event: LedgerEvent, attribute: str) -> bool:
        request = event.payload()
        text = request.text or ""
        return event.source.role == "customer" and (
            attribute in request.fields or ("?" not in text and bool(_EXPLICIT.search(text)))
        )

    def _pending_claim(self, event: LedgerEvent, tombstone: Row, claim: LedgerClaim) -> None:
        self.ledger.append_claims([claim], status="pending_consent")
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO consent_requests VALUES (?, ?, ?, ?, 'pending', ?)",
                (
                    uuid4().hex,
                    event.subject,
                    claim.origin.claim_id,
                    tombstone["tombstone_id"],
                    to_millis(event.recorded_at),
                ),
            )

    def _blocked(self, event: LedgerEvent, attribute: str, basis: str, tombstone: Row) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """INSERT INTO blocked_writes(event_id, subject_id, attribute, basis,
                tombstone_id, recorded_at) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    event.id,
                    event.subject,
                    attribute,
                    basis,
                    tombstone["tombstone_id"],
                    to_millis(event.recorded_at),
                ),
            )

    def blocked_count(self, event_id: str) -> int:
        with self.db.connection() as conn:
            return int(
                conn.execute(
                    "SELECT count(*) FROM blocked_writes WHERE event_id = ?", (event_id,)
                ).fetchone()[0]
            )

    def pending_for(self, event_id: str) -> list[dto.PendingConsent]:
        with self.db.connection() as conn:
            return [
                self._pending_dto(row)
                for row in conn.execute(
                    """SELECT q.*, c.attribute FROM consent_requests q
                    JOIN claims c USING (claim_id)
                    WHERE c.event_id = ? AND q.status = 'pending' ORDER BY q.rowid""",
                    (event_id,),
                )
            ]

    def restrictions(self, subject: str) -> list[dto.Restriction]:
        with self.db.connection() as conn:
            return [
                restriction_dto(row)
                for row in conn.execute(
                    """SELECT * FROM restrictions WHERE subject_id = ? AND lifted_at IS NULL
                    ORDER BY rowid""",
                    (subject,),
                )
            ]

    def revoked(self, subject: str) -> list[dto.RevokedMemory]:
        with self.db.connection() as conn:
            receipts = list(
                conn.execute(
                    """SELECT DISTINCT r.body_json FROM tombstones t
                    JOIN receipts r USING (receipt_id)
                WHERE t.subject_id = ? AND r.kind = 'forget' ORDER BY r.rowid""",
                    (subject,),
                )
            )
        result = []
        for row in receipts:
            receipt = dto.ForgetReceipt.model_validate_json(row[0])
            result.append(
                dto.RevokedMemory(
                    attribute=receipt.request.target or "*",
                    receipt_id=receipt.id,
                    forgotten_at=receipt.issued_at,
                    category=receipt.tombstone.category,
                )
            )
        return result

    def pending(self, subject: str) -> list[dto.PendingConsent]:
        with self.db.connection() as conn:
            return [
                self._pending_dto(row)
                for row in conn.execute(
                    """SELECT q.*, c.attribute FROM consent_requests q
                    JOIN claims c USING (claim_id)
                    WHERE q.subject_id = ? AND q.status = 'pending' ORDER BY q.rowid""",
                    (subject,),
                )
            ]

    @staticmethod
    def _pending_dto(row: Row) -> dto.PendingConsent:
        return dto.PendingConsent(
            id=row["request_id"],
            attribute=row["attribute"],
            requested_at=from_millis(row["recorded_at"]),
            prompt="You previously asked me to forget this. Should I remember it now?",
        )

    def consent(
        self, subject: str, request_id: str, *, allow: bool, now: datetime
    ) -> dto.ConsentResponse:
        with self.db.connection() as conn:
            row = conn.execute(
                """SELECT q.*, c.attribute, c.value_key, c.dek_id FROM consent_requests q
                JOIN claims c USING (claim_id) WHERE q.subject_id = ? AND q.request_id = ?
                AND q.status = 'pending' AND q.recorded_at <= ?""",
                (subject, request_id, to_millis(now)),
            ).fetchone()
            if row is None:
                raise ResourceNotFound("Pending consent is unavailable")
            pending = self._pending_dto(row)
            claim_id = row["claim_id"]
            if allow:
                tombstones = self._tombstones(subject, now)
                conn.executemany(
                    """INSERT INTO tombstone_exceptions
                    (tombstone_id, attribute, value_key, effective_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT (tombstone_id, attribute, value_key) DO UPDATE
                    SET effective_at = excluded.effective_at
                    WHERE effective_at IS NULL OR excluded.effective_at < effective_at""",
                    (
                        (t["tombstone_id"], pending.attribute, row["value_key"], to_millis(now))
                        for t in tombstones.rows
                        if tombstones.matches(
                            t,
                            pending.attribute,
                            self.registry.attributes[pending.attribute].category,
                            self.value_hmac(row["value_key"]),
                        )
                    ),
                )
                conn.execute(
                    "UPDATE claims SET status = 'active', activated_at = ? WHERE claim_id = ?",
                    (to_millis(now), claim_id),
                )
                conn.execute("INSERT INTO redacted_evidence VALUES (?)", (claim_id,))
                changed = self.beliefs.current(subject, now, pending.attribute)
            else:
                self.vault.shred(subject, row["dek_id"])
                conn.execute("DELETE FROM claims WHERE claim_id = ?", (claim_id,))
                changed = []
            conn.execute(
                "UPDATE consent_requests SET status = ? WHERE request_id = ?",
                ("allowed" if allow else "denied", request_id),
            )
        return dto.ConsentResponse(
            request=pending,
            status="allowed" if allow else "denied",
            graph_delta=dto.GraphDelta(changed_beliefs=changed),
        )

    def _actions_for_restriction(
        self, subject: str, attrs: set[str], purpose: dto.Purpose, now: datetime
    ) -> list[ActionRevision]:
        result = []
        for row in self.operations.actions(
            subject,
            dto.Agent.SECOND_THOUGHT,
            valid_at=now,
            tx_at=now,
        ):
            action = row.action
            spec = self.registry.actions.get(action.kind)
            if (
                action.purpose == purpose
                and action.state in {dto.ActionState.ACTIVE, dto.ActionState.HELD}
                and (attrs.intersection(row.values) or (spec and attrs.intersection(spec.slots)))
            ):
                result.append(row)
        return result

    def restrict(
        self, subject: str, request: dto.RestrictRequest, now: datetime
    ) -> dto.RestrictionResponse:
        target = request.attribute.replace(":", ".")
        attrs = self.target_attributes(target)
        if not attrs:
            raise ResourceNotFound("Unknown restriction attribute or category")
        current = next(
            (
                row
                for row in self.restrictions(subject)
                if row.attribute == target and row.purpose == request.purpose
            ),
            None,
        )
        if current:
            return dto.RestrictionResponse(
                restriction=current, active=True, graph_delta=dto.GraphDelta()
            )
        current = dto.Restriction(
            id=uuid4().hex,
            subject=subject,
            attribute=target,
            purpose=request.purpose,
            applied_at=now,
        )
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO restrictions VALUES (?, ?, ?, ?, ?, NULL)",
                (current.id, subject, target, request.purpose, to_millis(now)),
            )
        affected = self._actions_for_restriction(subject, attrs, request.purpose, now)
        for row in affected:
            self.operations.save_action(
                self.operations.paused(row, "A required purpose was restricted."),
                observed_at=now,
                recorded_at=now,
            )
        paused = [row.action.id for row in affected]
        return dto.RestrictionResponse(
            restriction=current, active=True, graph_delta=dto.GraphDelta(paused_actions=paused)
        )

    def lift(self, subject: str, restriction_id: str, now: datetime) -> dto.RestrictionResponse:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM restrictions WHERE subject_id = ? AND restriction_id = ?",
                (subject, restriction_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFound("Restriction is unavailable")
            conn.execute(
                """UPDATE restrictions SET lifted_at = ? WHERE restriction_id = ?
                AND lifted_at IS NULL""",
                (to_millis(now), restriction_id),
            )
        return dto.RestrictionResponse(
            restriction=restriction_dto(row), active=False, graph_delta=dto.GraphDelta()
        )

    def event_visible(self, event_id: str, purpose: dto.Purpose) -> bool:
        with self.db.connection() as conn:
            ancestors = conn.execute(
                """WITH RECURSIVE sources(id) AS (
                    SELECT ? UNION SELECT parent_event_id FROM event_links
                    JOIN sources ON child_event_id = id
                ) SELECT e.* FROM events e JOIN sources ON event_id = id""",
                (event_id,),
            ).fetchall()
            return all(self._source_visible(row, purpose) for row in ancestors)

    def _source_visible(self, row: Row, purpose: dto.Purpose) -> bool:
        if row["status"] in {"shredded", "pending_extraction"} or purpose not in json.loads(
            row["capture_purposes"]
        ):
            return False
        with self.db.connection() as conn:
            attributes = restricted_attributes(conn, self.registry, row["subject_id"], purpose)
            event_id = row["event_id"]
            recorded = {
                item[0]
                for item in conn.execute(
                    """SELECT attribute FROM claims WHERE event_id = ?
                    UNION SELECT b.attribute FROM decisions d
                    JOIN decision_uses u USING(decision_id)
                    JOIN beliefs b USING(belief_id) WHERE d.reply_event_id = ?""",
                    (event_id, event_id),
                )
            }
        event = self.ledger.get(event_id)
        if event is None or event.request is None:
            return False
        text = json.dumps(
            [event.request.text, event.request.fields, event.request.meta], ensure_ascii=False
        )
        for attr, spec in self.registry.attributes.items():
            if attr not in attributes and purpose in spec.allowed_purposes:
                continue
            if (
                attr in recorded
                or attr in event.request.fields
                or lexicon_match(
                    text, self.registry.lexicons.categories.get(spec.lexicon or "", ())
                )
                is not None
            ):
                return False
        return True
