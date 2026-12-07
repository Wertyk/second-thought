"""Versioned, session-local CRM, loyalty, policy and bank records."""

from builtins import list as List
from datetime import datetime
from sqlite3 import Row
from uuid import NAMESPACE_URL, uuid5

from second_thought.application import dto
from second_thought.application.ports.storage import KeyVault
from second_thought.application.ports.turns import RecordSnapshot
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis


class SQLiteRecordSimulator:
    def __init__(self, database: SQLiteDatabase, vault: KeyVault) -> None:
        self._db = database
        self._vault = vault

    def _snapshot(self, row: Row) -> RecordSnapshot:
        body = self._vault.open(
            row["subject_id"],
            row["dek_id"],
            {"body_ct": row["body_ct"]},
            table="sor_snapshots",
            record_id=row["snapshot_id"],
        )
        return RecordSnapshot(
            dto.SoRRecord.model_validate_json(body["body_ct"]),
            from_millis(row["observed_at"]),
            from_millis(row["effective_at"]),
            row["dek_id"],
        )

    def list(self) -> List[RecordSnapshot]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """SELECT * FROM sor_snapshots ORDER BY observed_at, effective_at, rowid"""
            )
            return [self._snapshot(row) for row in rows]

    def lookup(
        self, tool: dto.LookupTool, subject: str, attribute: str | None, now: datetime
    ) -> RecordSnapshot | None:
        when = to_millis(now)
        with self._db.connection() as connection:
            rows = connection.execute(
                """SELECT * FROM sor_snapshots
                WHERE subject_id = ? AND tool = ? AND (? IS NULL OR attribute = ?)
                    AND observed_at <= ? AND effective_at <= ?
                ORDER BY observed_at DESC, effective_at DESC, rowid DESC""",
                (subject, tool, attribute, attribute, when, when),
            )
            return next(
                (
                    snapshot
                    for row in rows
                    if (snapshot := self._snapshot(row)).record.account_ref is None
                ),
                None,
            )

    def upsert(self, snapshot: RecordSnapshot) -> None:
        record = snapshot.record
        observed = to_millis(snapshot.observed_at)
        effective = to_millis(snapshot.effective_at)
        identity = f"{record.tool}/{record.subject}/{record.attribute}/{observed}/{effective}"
        if record.account_ref is not None:
            identity += f"/account/{record.account_ref}"
        key = uuid5(NAMESPACE_URL, identity).hex
        with self._db.transaction(), self._db.connection() as connection:
            prior = connection.execute(
                "SELECT * FROM sor_snapshots WHERE snapshot_id = ?", (key,)
            ).fetchone()
            if prior is not None and self._snapshot(prior).record == record:
                return
            sealed = self._vault.seal(
                record.subject,
                key,
                {"body_ct": record.model_dump_json().encode()},
                table="sor_snapshots",
            )
            connection.execute(
                """INSERT INTO sor_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id) DO UPDATE SET body_ct = excluded.body_ct,
                    dek_id = excluded.dek_id""",
                (
                    key,
                    record.subject,
                    record.tool,
                    record.attribute,
                    observed,
                    effective,
                    sealed.ciphertexts["body_ct"],
                    sealed.dek_id,
                ),
            )
            if prior is not None:
                self._vault.shred(record.subject, prior["dek_id"])
