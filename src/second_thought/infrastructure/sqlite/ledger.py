"""Persist immutable event metadata and separately sealed evidence."""

import json
from collections.abc import Sequence
from datetime import datetime
from sqlite3 import Connection, Row
from typing import override
from uuid import uuid4

from pydantic import JsonValue, TypeAdapter

from second_thought.application import dto
from second_thought.application.ports.storage import EventStore, KeyVault, LedgerClaim, LedgerEvent
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.provenance import ClaimOrigin, ClaimSlot, Provenance
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis

_JSON_VALUE = TypeAdapter(JsonValue)


def _optional_millis(when: datetime | None) -> int | None:
    return to_millis(when) if when is not None else None


def _optional_datetime(when: int | None) -> datetime | None:
    return from_millis(when) if when is not None else None


def claim_origin(row: Row) -> ClaimOrigin:
    return ClaimOrigin(
        row["claim_id"],
        ClaimSlot(
            row["attribute"], row["value_key"], row["scope_kind"], row["polarity"], row["scope_ref"]
        ),
        Provenance(
            row["root_id"],
            row["root_kind"],
            row["basis"],
            row["source_type"],
            from_millis(row["observed_at"]),
            tuple(json.loads(row["relay_chain"])),
            row["parent_claim_id"],
        ),
        row["hedge"],
        _optional_datetime(row["valid_from"]),
        _optional_datetime(row["valid_from_hi"]),
        _optional_datetime(row["valid_to"]),
    )


def purpose_consent_allows(  # noqa: PLR0913
    conn: Connection,
    registry: Registry,
    vault: KeyVault,
    subject: str,
    purpose: str,
    *,
    valid_at: datetime,
    tx_at: datetime,
) -> bool:
    """Apply the latest visible explicit consent signal for every gate on the purpose."""
    for attribute, spec in registry.attributes.items():
        if spec.gates_purpose != purpose:
            continue
        row = conn.execute(
            """SELECT c.value_key, c.polarity FROM claims c
            JOIN deks d USING (dek_id) JOIN events e ON e.event_id = c.event_id
            WHERE c.subject_id = ? AND c.attribute = ? AND c.status = 'active'
            AND (e.status = 'extracted' OR EXISTS (
                SELECT 1 FROM redacted_evidence r WHERE r.claim_id = c.claim_id
            ))
            AND c.scope_kind = 'self' AND (c.scope_ref IS NULL OR c.scope_ref = c.subject_id)
            AND c.root_kind IN ('self', 'verify') AND c.basis IN ('stated', 'verified')
            AND c.parent_claim_id IS NULL AND c.observed_at <= ? AND c.recorded_at <= ?
            AND coalesce(c.activated_at, c.recorded_at) <= ?
            AND e.observed_at <= ? AND e.recorded_at <= ?
            AND (c.valid_from IS NULL OR c.valid_from <= ?)
            AND (c.valid_to IS NULL OR c.valid_to > ?)
            AND NOT EXISTS (
                SELECT 1 FROM claim_retirements r WHERE r.claim_id = c.claim_id
                AND r.valid_to <= ? AND r.valid_to <= ?
            )
            ORDER BY c.observed_at DESC, c.recorded_at DESC, e.rowid DESC, c.polarity
            LIMIT 1""",
            (
                subject,
                attribute,
                to_millis(valid_at),
                to_millis(tx_at),
                to_millis(tx_at),
                to_millis(valid_at),
                to_millis(tx_at),
                to_millis(valid_at),
                to_millis(valid_at),
                to_millis(valid_at),
                to_millis(tx_at),
            ),
        ).fetchone()
        if row is not None:
            expected = b"true" if row["polarity"] == 1 else b"false"
            if row["value_key"] != vault.value_key(subject, attribute, expected):
                return False
    return True


class SQLiteLedger(EventStore):
    def __init__(self, database: SQLiteDatabase, vault: SQLiteKeyVault) -> None:
        self._database = database
        self._vault = vault

    def purpose_allowed(
        self, registry: Registry, subject: str, purpose: str, *, valid_at: datetime, tx_at: datetime
    ) -> bool:
        with self._database.connection() as conn:
            return purpose_consent_allows(
                conn, registry, self._vault, subject, purpose, valid_at=valid_at, tx_at=tx_at
            )

    @override
    def append(self, event: LedgerEvent) -> None:
        request = event.request
        if request is None:
            raise ValueError("A new event must have a payload")
        source = event.source
        key = request.idempotency_key
        with self._database.transaction(), self._database.connection() as connection:
            sealed = self._vault.seal(
                event.subject or "",
                event.id,
                {"payload_ct": request.model_dump_json().encode()},
                table="events",
            )
            connection.execute(
                """INSERT INTO events (
                    event_id, subject_id, channel, speaker_role, speaker_ref, verification,
                    observed_at, recorded_at, capture_purposes, payload_ct, payload_dek,
                    status, idempotency_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.id,
                    event.subject,
                    source.channel,
                    source.role,
                    self._vault.reference_token("speaker", request.who),
                    source.verification,
                    to_millis(event.observed_at),
                    to_millis(event.recorded_at),
                    json.dumps(request.purposes),
                    sealed.ciphertexts["payload_ct"],
                    sealed.dek_id,
                    event.status,
                    self._vault.reference_token("idempotency", key) if key is not None else None,
                ),
            )
            connection.executemany(
                "INSERT INTO event_links(child_event_id, parent_event_id, rel) VALUES (?, ?, ?)",
                ((event.id, parent, source.relation) for parent in event.parents),
            )

    @override
    def get(self, event_id: str) -> LedgerEvent | None:
        with self._database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM events WHERE event_id = ?", (event_id,)
            ).fetchone()
            return self._event(row) if row is not None else None

    @override
    def by_idempotency_key(self, key: str) -> LedgerEvent | None:
        with self._database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM events WHERE idempotency_key = ?",
                (self._vault.reference_token("idempotency", key),),
            ).fetchone()
            return self._event(row) if row is not None else None

    @override
    def pending(self, subject: str, channel: str) -> list[LedgerEvent]:
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT * FROM events WHERE subject_id = ? AND channel = ?
                AND status = 'pending_extraction' ORDER BY rowid""",
                (subject, channel),
            )
            return [self._event(row) for row in rows]

    def _event(self, row: Row) -> LedgerEvent:
        request = None
        status = row["status"]
        if row["payload_ct"] is not None:
            try:
                payload = self._vault.open(
                    row["subject_id"] or "",
                    row["payload_dek"],
                    {"payload_ct": row["payload_ct"]},
                    table="events",
                    record_id=row["event_id"],
                )
            except KeyError:
                status = "shredded"
            else:
                request = dto.EventRequest.model_validate_json(payload["payload_ct"])
        return LedgerEvent(
            row["event_id"],
            row["subject_id"],
            from_millis(row["observed_at"]),
            from_millis(row["recorded_at"]),
            status,
            request,
        )

    @override
    def finish_extraction(self, event_id: str, *, succeeded: bool) -> None:
        with self._database.connection() as connection:
            connection.execute(
                """UPDATE events SET status = ?
                WHERE event_id = ? AND status = 'pending_extraction'""",
                ("extracted" if succeeded else "extraction_failed", event_id),
            )

    @override
    def append_claims(self, claims: Sequence[LedgerClaim], *, status: str = "active") -> None:
        with self._database.transaction(), self._database.connection() as connection:
            for claim in claims:
                origin = claim.origin
                slot = origin.slot
                provenance = origin.provenance
                plaintexts = {"value_ct": _JSON_VALUE.dump_json(claim.value)}
                if claim.quote is not None:
                    plaintexts["quote_ct"] = claim.quote.encode()
                sealed = self._vault.seal(
                    claim.subject, origin.claim_id, plaintexts, table="claims"
                )
                connection.execute(
                    """INSERT INTO claims (
                        claim_id, event_id, subject_id, scope_kind, scope_ref, attribute, value_key,
                        value_ct, quote_ct, dek_id, polarity, basis, hedge, attributed_to,
                        source_type, relay_chain, root_id, root_kind, parent_claim_id,
                        valid_from, valid_from_hi, valid_to, future_dated, observed_at,
                        recorded_at, status, extractor
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?)""",
                    (
                        origin.claim_id,
                        claim.event_id,
                        claim.subject,
                        slot.scope_kind,
                        slot.scope_ref,
                        slot.attribute,
                        slot.value_key,
                        sealed.ciphertexts["value_ct"],
                        sealed.ciphertexts.get("quote_ct"),
                        sealed.dek_id,
                        slot.polarity,
                        provenance.basis,
                        origin.hedge,
                        claim.subject if provenance.root_kind == "self" else None,
                        provenance.source_type,
                        json.dumps(provenance.relay_chain),
                        provenance.root_id,
                        provenance.root_kind,
                        provenance.parent_claim_id,
                        _optional_millis(origin.valid_from),
                        _optional_millis(origin.valid_from_hi),
                        _optional_millis(origin.valid_to),
                        int(
                            origin.valid_from is not None
                            and origin.valid_from > provenance.observed_at
                        ),
                        to_millis(provenance.observed_at),
                        to_millis(claim.recorded_at),
                        status,
                        claim.extractor,
                    ),
                )
                connection.executemany(
                    "INSERT INTO claim_premises(claim_id, premise_claim_id) VALUES (?, ?)",
                    ((origin.claim_id, premise_id) for premise_id in claim.premises),
                )
                if provenance.relay_chain[-1:] == ("crm_sync_relay",):
                    connection.execute(
                        """INSERT INTO event_links(child_event_id, parent_event_id, rel)
                        SELECT ?, event_id, 'writeback_of' FROM claims WHERE claim_id = ?
                        ON CONFLICT(child_event_id, parent_event_id, rel) DO NOTHING""",
                        (claim.event_id, provenance.parent_claim_id),
                    )

    @override
    def claims_for(self, event_id: str, *, tx_at: datetime | None = None) -> list[dto.Claim]:
        cutoff = to_millis(tx_at) if tx_at is not None else None
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT c.* FROM claims c JOIN deks d ON c.dek_id = d.dek_id
                WHERE c.event_id = ? AND c.status = 'active'
                AND (? IS NULL OR (
                    c.recorded_at <= ? AND coalesce(c.activated_at, c.recorded_at) <= ?
                ))
                ORDER BY c.attribute, c.claim_id""",
                (event_id, cutoff, cutoff, cutoff),
            )
            return [self.read_claim(row) for row in rows]

    def read_claim(self, row: Row) -> dto.Claim:
        payload = self._vault.open(
            row["subject_id"],
            row["dek_id"],
            {"value_ct": row["value_ct"]},
            table="claims",
            record_id=row["claim_id"],
        )
        return dto.Claim(
            id=row["claim_id"],
            event_id=row["event_id"],
            subject=row["subject_id"],
            attribute=row["attribute"],
            value=_JSON_VALUE.validate_json(payload["value_ct"]),
            basis=row["basis"],
            root_id=row["root_id"],
            observed_at=from_millis(row["observed_at"]),
            recorded_at=from_millis(row["recorded_at"]),
            root_kind=row["root_kind"],
            valid_from=_optional_datetime(row["valid_from"]),
        )

    def subject_events(
        self, subject: str, tx_at: datetime, attribute: str | None = None
    ) -> list[LedgerEvent]:
        cutoff = to_millis(tx_at)
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT e.* FROM events e WHERE e.subject_id = ? AND e.recorded_at <= ?
                AND e.status <> 'pending_extraction'
                AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM claims c JOIN deks d ON d.dek_id = c.dek_id
                    WHERE c.event_id = e.event_id AND c.attribute = ? AND c.status = 'active'
                    AND c.recorded_at <= ? AND coalesce(c.activated_at, c.recorded_at) <= ?
                )) ORDER BY e.observed_at, e.recorded_at, e.rowid""",
                (subject, cutoff, attribute, attribute, cutoff, cutoff),
            )
            return [self._event(row) for row in rows]

    @override
    def parent_claims(self, event: LedgerEvent) -> list[ClaimOrigin]:
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT DISTINCT c.* FROM event_links l
                JOIN claims c ON c.event_id = l.parent_event_id
                JOIN deks d ON c.dek_id = d.dek_id
                WHERE l.child_event_id = ? AND c.subject_id = ? AND c.status = 'active'
                AND (c.activated_at IS NULL OR c.activated_at <= ?)""",
                (event.id, event.subject, to_millis(event.recorded_at)),
            )
            return [claim_origin(row) for row in rows]

    @override
    def writeback_claims(
        self, event: LedgerEvent, slot: ClaimSlot, action_id: str | None
    ) -> list[ClaimOrigin]:
        observed_at = to_millis(event.observed_at)
        with self._database.connection() as connection:
            rows = connection.execute(
                """SELECT DISTINCT c.* FROM actions a
                JOIN action_uses u ON u.action_id = a.action_id
                JOIN claims c ON c.claim_id = u.claim_id AND c.subject_id = a.subject_id
                JOIN deks d ON c.dek_id = d.dek_id
                WHERE a.subject_id = ? AND a.type = 'crm_writeback' AND a.status = 'executed'
                    AND ((? IS NULL AND a.executed_at = ?) OR
                         (a.action_id = ? AND a.executed_at <= ?))
                    AND u.value_key = ? AND c.value_key = u.value_key
                    AND c.attribute = ? AND c.scope_kind = ? AND c.scope_ref IS ? AND c.polarity = ?
                    AND c.status = 'active' AND (c.activated_at IS NULL OR c.activated_at <= ?)""",
                (
                    event.subject,
                    action_id,
                    observed_at,
                    action_id,
                    observed_at,
                    slot.value_key,
                    slot.attribute,
                    slot.scope_kind,
                    slot.scope_ref,
                    slot.polarity,
                    to_millis(event.recorded_at),
                ),
            )
            return [claim_origin(row) for row in rows]

    def redact_evidence(self, claim_id: str, receipt_id: str, now: datetime) -> None:
        """Preserve an independent claim under a new key and a content-free origin."""
        with self._database.connection() as conn:
            row = conn.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,)).fetchone()
            if row is None:
                return
            subject = row["subject_id"]
            value = self._vault.open(
                subject,
                row["dek_id"],
                {"value_ct": row["value_ct"]},
                table="claims",
                record_id=claim_id,
            )
            retained = self._vault.seal(subject, claim_id, value, table="claims")
            anchor = uuid4().hex
            conn.execute(
                """INSERT INTO events(event_id, subject_id, channel, speaker_role, speaker_ref,
                verification, observed_at, recorded_at, capture_purposes, payload_ct, payload_dek,
                status, shredded_at, shred_receipt_id)
                SELECT ?, subject_id, 'redacted', speaker_role, speaker_ref, verification,
                observed_at, recorded_at, capture_purposes, NULL, '', 'shredded', ?, ?
                FROM events WHERE event_id = ?""",
                (anchor, to_millis(now), receipt_id, row["event_id"]),
            )
            conn.execute(
                "UPDATE claims SET event_id = ?, dek_id = ?, value_ct = ?, quote_ct = NULL "
                "WHERE claim_id = ?",
                (anchor, retained.dek_id, retained.ciphertexts["value_ct"], claim_id),
            )
            conn.execute("INSERT OR IGNORE INTO redacted_evidence VALUES (?)", (claim_id,))
            self._vault.shred(subject, row["dek_id"])

    @override
    def clear_payload(self, event_id: str, *, receipt_id: str, shredded_at: datetime) -> None:
        with self._database.transaction(), self._database.connection() as connection:
            row = connection.execute(
                """SELECT subject_id, payload_dek FROM events
                WHERE event_id = ? AND status <> 'shredded'""",
                (event_id,),
            ).fetchone()
            if row is not None:
                self._vault.shred(row["subject_id"] or "", row["payload_dek"])
                connection.execute(
                    """UPDATE events SET payload_ct = NULL, payload_dek = '',
                        status = 'shredded', shredded_at = ?,
                        shred_receipt_id = ? WHERE event_id = ?""",
                    (to_millis(shredded_at), receipt_id, event_id),
                )
