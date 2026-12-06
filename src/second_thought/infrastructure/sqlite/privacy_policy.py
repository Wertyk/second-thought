"""Live tombstones, consent quarantine, and purpose restrictions."""

import json
import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from sqlite3 import Row
from typing import cast
from uuid import uuid4

from second_thought.application import dto
from second_thought.application.ports.storage import ClaimCandidate, LedgerClaim, LedgerEvent
from second_thought.application.ports.turns import ActionRevision
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.forget_plan import in_category
from second_thought.domain.services.normalization import normalize_text, normalized_key
from second_thought.domain.services.provenance import basis_for
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations, _canonical

_EXPLICIT = re.compile(r"\b(?:i(?:['\u2019]m| am| have| take| use| was diagnosed)|my)\b", re.I)


def lexicon_match(text: str, terms: Sequence[str]) -> str | None:
    normalized = normalized_key(text)
    return next(
        (
            term
            for term in terms
            if re.search(rf"(?<!\w){re.escape(normalized_key(term))}(?!\w)", normalized)
        ),
        None,
    )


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
        if target in self.registry.attributes:
            return {target}
        category = target.replace(":", ".")
        return {
            attr
            for attr, spec in self.registry.attributes.items()
            if in_category(spec.category, category)
        }

    def _matching(self, row: Row, attribute: str, value_key: bytes) -> bool:
        category = self.registry.attributes[attribute].category
        if row["scope"] != "subject" and (
            (
                row["attribute"] != attribute
                if row["attribute"] is not None
                else row["category"] is None or not in_category(category, row["category"])
            )
            or (row["value_hmac"] is not None and row["value_hmac"] != self.value_hmac(value_key))
        ):
            return False
        with self.db.connection() as conn:
            return (
                conn.execute(
                    """SELECT 1 FROM tombstone_exceptions
                    WHERE tombstone_id = ? AND attribute = ? AND value_key = ?""",
                    (row["tombstone_id"], attribute, value_key),
                ).fetchone()
                is None
            )

    def value_hmac(self, value_key: bytes) -> bytes:
        return bytes.fromhex(self.vault.reference_token("forget-value", value_key.hex()))

    def _key(self, subject: str, attribute: str, value: str) -> bytes:
        normalized = normalize_text(self.registry, attribute, value)
        return self.vault.value_key(
            subject, attribute, normalized_key(normalized, attribute=attribute).encode()
        )

    def _payload_matches(
        self, event: LedgerEvent, tombstones: Sequence[Row]
    ) -> dict[str, tuple[Row, str | None]]:
        request = event.payload()
        subject = request.subject
        if subject is None:
            return {}
        text = json.dumps([request.text, request.fields, request.meta], ensure_ascii=False)
        matches: dict[str, tuple[Row, str | None]] = {}
        for tombstone in tombstones:
            attrs = self.target_attributes(tombstone["attribute"] or tombstone["category"] or "")
            if tombstone["scope"] == "subject" and not attrs:
                matches.setdefault("*", (tombstone, None))
                continue
            for attr in attrs:
                spec = self.registry.attributes[attr]
                value = lexicon_match(
                    text, self.registry.lexicons.categories.get(spec.lexicon or "", ())
                )
                field = request.fields.get(attr)
                if isinstance(field, str):
                    value = field
                elif field is not None:
                    key = self.vault.value_key(subject, attr, _canonical(field, attr))
                    if self._matching(tombstone, attr, key):
                        matches.setdefault(attr, (tombstone, None))
                    continue
                expected = tombstone["value_hmac"]
                if value is None and expected is not None:
                    # An event-level tombstone also protects the lost value in unstructured copies.
                    words = list(re.finditer(r"\w+", request.text or ""))
                    value = next(
                        (
                            snippet
                            for i, start in enumerate(words)
                            for end in words[i : i + 32]
                            if self.value_hmac(
                                self._key(
                                    subject,
                                    attr,
                                    snippet := (request.text or "")[start.start() : end.end()],
                                )
                            )
                            == expected
                        ),
                        None,
                    )
                if value is not None and self._matching(
                    tombstone, attr, self._key(subject, attr, value)
                ):
                    matches.setdefault(attr, (tombstone, value))
        return matches

    def preflight(self, event: LedgerEvent) -> bool:
        """Keep known forbidden payloads on the local extraction path."""
        if event.subject is None:
            return False
        return bool(self._payload_matches(event, self._tombstones(event.subject))) or any(
            (parent := self.ledger.get(ref)) is not None and parent.status == "shredded"
            for ref in event.parents
        )

    def _tombstones(self, subject: str) -> list[Row]:
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT * FROM tombstones WHERE subject_id = ? AND scope <> 'event'
                ORDER BY rowid DESC""",
                (subject,),
            ).fetchall()
            return cast("list[Row]", rows)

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
                    event,
                    self._tombstones(event.subject),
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
        tombstones = self._tombstones(event.subject)
        matches = self._payload_matches(event, tombstones)
        tainted = any(
            (parent := self.ledger.get(ref)) is not None and parent.status == "shredded"
            for ref in event.parents
        )
        active: list[LedgerClaim] = []
        handled: set[str] = set()
        for claim in claims:
            attr = claim.origin.slot.attribute
            basis = claim.origin.provenance.basis
            match = next(
                (
                    row
                    for row in tombstones
                    if self._matching(row, attr, claim.origin.slot.value_key)
                ),
                None,
            )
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
        with self.db.connection() as conn:
            conn.execute("DELETE FROM event_links WHERE child_event_id = ?", (event.id,))
            self.ledger.clear_payload(
                event.id, receipt_id="privacy-screen", shredded_at=event.recorded_at
            )
            kept = [replace(claim, quote=None) for claim in active]
            self.ledger.append_claims(kept)
            conn.executemany(
                "INSERT INTO redacted_evidence VALUES (?)",
                ((claim.origin.claim_id,) for claim in kept),
            )
        self.beliefs.refresh(event.recorded_at)
        return replace(event, request=None, status="shredded"), ()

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
                AND q.status = 'pending'""",
                (subject, request_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFound("Pending consent is unavailable")
            pending = self._pending_dto(row)
            claim_id = row["claim_id"]
            if allow:
                conn.executemany(
                    "INSERT OR IGNORE INTO tombstone_exceptions VALUES (?, ?, ?)",
                    (
                        (t["tombstone_id"], pending.attribute, row["value_key"])
                        for t in self._tombstones(subject)
                        if self._matching(t, pending.attribute, row["value_key"])
                    ),
                )
                conn.execute("UPDATE claims SET status = 'active' WHERE claim_id = ?", (claim_id,))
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
            attributes = {
                attr
                for restriction in self.restrictions(row["subject_id"])
                if restriction.purpose == purpose
                for attr in self.target_attributes(restriction.attribute)
            }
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
