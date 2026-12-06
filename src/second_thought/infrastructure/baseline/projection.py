"""Isolated last-write-wins baseline with an intentionally direct-only erase."""

from collections.abc import Sequence

from second_thought.application import dto
from second_thought.application.ports.storage import LedgerClaim, LedgerEvent
from second_thought.application.use_cases.read_beliefs import BaselineFact
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger


class SQLiteBaseline:
    def __init__(self, database: SQLiteDatabase, vault: SQLiteKeyVault) -> None:
        self._database = database
        self._vault = vault

    def _append(
        self, event: LedgerEvent, entries: Sequence[tuple[str | None, bytes | None, bytes]]
    ) -> None:
        if event.subject is None or event.request is None:
            return
        with self._database.transaction(), self._database.connection() as conn:
            if conn.execute(
                "SELECT 1 FROM baseline_documents WHERE event_id = ?", (event.id,)
            ).fetchone():
                return
            for attribute, key, body in entries:
                row_id = conn.execute(
                    "SELECT coalesce(max(document_id), 0) + 1 FROM baseline_documents"
                ).fetchone()[0]
                seal = self._vault.seal(
                    event.subject, str(row_id), {"body_ct": body}, table="baseline_documents"
                )
                conn.execute(
                    "INSERT INTO baseline_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        row_id,
                        event.id,
                        event.subject,
                        attribute,
                        key,
                        to_millis(event.recorded_at),
                        seal.ciphertexts["body_ct"],
                        seal.dek_id,
                    ),
                )

    def record(self, event: LedgerEvent, claims: Sequence[LedgerClaim]) -> None:
        if event.request is None:
            return
        self._append(
            event,
            [
                (None, None, event.request.model_dump_json().encode()),
                *(
                    (
                        c.origin.slot.attribute,
                        c.origin.slot.value_key,
                        dto.Claim(
                            id=c.origin.claim_id,
                            event_id=event.id,
                            subject=c.subject,
                            attribute=c.origin.slot.attribute,
                            value=c.value,
                            basis=c.origin.provenance.basis,
                            root_id=c.origin.provenance.root_id,
                            observed_at=c.origin.provenance.observed_at,
                            recorded_at=c.recorded_at,
                        )
                        .model_dump_json()
                        .encode(),
                    )
                    for c in claims
                    if c.origin.slot.polarity == 1
                ),
            ],
        )

    def backfill(self, database: SQLiteDatabase, ledger: SQLiteLedger) -> None:
        with self._database.transaction(), self._database.connection() as conn:
            if conn.execute("SELECT 1 FROM meta WHERE key = 'baseline_initialized'").fetchone():
                return
            with database.connection() as source:
                for row in source.execute(
                    "SELECT event_id FROM events WHERE status = 'extracted' ORDER BY rowid"
                ):
                    event = ledger.get(row[0])
                    if event is None or event.request is None:
                        continue
                    self._append(
                        event,
                        [
                            (None, None, event.request.model_dump_json().encode()),
                            *(
                                (
                                    c["attribute"],
                                    c["value_key"],
                                    ledger.read_claim(c).model_dump_json().encode(),
                                )
                                for c in source.execute(
                                    """SELECT c.* FROM claims c JOIN deks d USING (dek_id)
                                WHERE event_id = ? AND status = 'active' AND polarity = 1""",
                                    (event.id,),
                                )
                            ),
                        ],
                    )
            conn.execute("INSERT INTO meta VALUES ('baseline_initialized', '1')")

    def forget(self, event_ids: Sequence[str]) -> None:
        with self._database.transaction(), self._database.connection() as conn:
            conn.executemany(
                """DELETE FROM deks WHERE dek_id IN (
                    SELECT dek_id FROM baseline_documents WHERE event_id = ?
                )""",
                ((event_id,) for event_id in event_ids),
            )
            conn.executemany(
                "DELETE FROM baseline_documents WHERE event_id = ?",
                ((event_id,) for event_id in event_ids),
            )

    def events(self, subject: str) -> dict[str, dto.EventRequest]:
        """Read surviving raw documents in recorded order from the isolated store."""
        with self._database.snapshot() as conn:
            rows = conn.execute(
                """SELECT event_id, document_id, dek_id, body_ct FROM baseline_documents
                WHERE subject_id = ? AND attribute IS NULL
                ORDER BY recorded_at, document_id""",
                (subject,),
            )
            events: dict[str, dto.EventRequest] = {}
            for row in rows:
                body = self._vault.open(
                    subject,
                    row["dek_id"],
                    {"body_ct": row["body_ct"]},
                    table="baseline_documents",
                    record_id=str(row["document_id"]),
                )
                events[row["event_id"]] = dto.EventRequest.model_validate_json(body["body_ct"])
            return events

    def fact(self, subject: str, attribute: str) -> BaselineFact | None:
        with self._database.connection() as conn:
            row = conn.execute(
                """SELECT d.*, (SELECT count(*) FROM baseline_documents same
                    WHERE same.subject_id = d.subject_id AND same.attribute = d.attribute
                    AND same.value_key = d.value_key) AS mentions
                FROM baseline_documents d WHERE d.subject_id = ? AND d.attribute = ?
                ORDER BY d.recorded_at DESC, d.document_id DESC LIMIT 1""",
                (subject, attribute),
            ).fetchone()
            if row is None:
                return None
            body = self._vault.open(
                subject,
                row["dek_id"],
                {"body_ct": row["body_ct"]},
                table="baseline_documents",
                record_id=str(row["document_id"]),
            )
        claim = dto.Claim.model_validate_json(body["body_ct"])
        mentions = row["mentions"]
        return BaselineFact(
            value=claim.value,
            event_id=claim.event_id,
            recorded_at=from_millis(row["recorded_at"]),
            mentions=mentions,
            confidence=1 - 0.5**mentions,
        )
