"""Store call metadata and envelope-encrypted model outputs."""

import json
from collections.abc import Sequence
from sqlite3 import Row
from typing import override

from second_thought.application import dto
from second_thought.application.ports.storage import JudgmentLog, JudgmentRecord, KeyVault
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, from_millis, to_millis


class SQLiteJudgments(JudgmentLog):
    def __init__(self, database: SQLiteDatabase, vault: KeyVault) -> None:
        self._db = database
        self._vault = vault

    @override
    def append(self, judgment: dto.Judgment, *, input_refs: Sequence[str]) -> None:
        self.record(JudgmentRecord(judgment, judgment.model, None, tuple(input_refs)))

    @override
    def record(self, record: JudgmentRecord) -> None:
        entry = record.judgment
        with self._db.transaction(), self._db.connection() as conn:
            if conn.execute(
                """SELECT 1 FROM events WHERE status = 'shredded'
                AND event_id IN (SELECT value FROM json_each(?))""",
                (json.dumps(record.input_refs),),
            ).fetchone():
                return
            if record.output is None:
                ciphertext = dek_id = None
            else:
                sealed = self._vault.seal(
                    entry.subject, entry.id, {"output_ct": record.output}, table="llm_judgments"
                )
                ciphertext, dek_id = sealed.ciphertexts["output_ct"], sealed.dek_id
            conn.execute(
                """INSERT INTO llm_judgments VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )""",
                (
                    entry.id,
                    entry.hash,
                    entry.subject,
                    record.model,
                    entry.prompt,
                    ciphertext,
                    dek_id,
                    entry.valid,
                    entry.repaired,
                    entry.fallback,
                    entry.mode,
                    entry.latency_ms,
                    entry.input_tokens,
                    entry.output_tokens,
                    entry.cost_usd,
                    to_millis(entry.recorded_at),
                ),
            )
            conn.executemany(
                "INSERT INTO judgment_inputs VALUES (?, ?)",
                ((entry.id, ref) for ref in dict.fromkeys(record.input_refs)),
            )

    @override
    def list(self, *, subject: str | None = None) -> Sequence[dto.Judgment]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """SELECT * FROM llm_judgments WHERE (? IS NULL OR subject_id = ?)
                ORDER BY recorded_at, rowid""",
                (subject, subject),
            )
            return [_metadata(row) for row in rows]

    @override
    def delete_by_inputs(self, input_refs: Sequence[str]) -> None:
        with self._db.transaction(), self._db.connection() as conn:
            refs = conn.execute(
                """SELECT DISTINCT j.judgment_id, j.subject_id, j.dek_id FROM llm_judgments j
                JOIN judgment_inputs i USING (judgment_id) WHERE i.event_id IN (
                    SELECT value FROM json_each(?)
                )""",
                (json.dumps(list(input_refs)),),
            ).fetchall()
            for row in refs:
                if row["dek_id"] is not None:
                    self._vault.shred(row["subject_id"], row["dek_id"])
            conn.executemany(
                "DELETE FROM llm_judgments WHERE judgment_id = ?",
                ((row["judgment_id"],) for row in refs),
            )


def _metadata(row: Row) -> dto.Judgment:
    return dto.Judgment(
        id=row["judgment_id"],
        model=row["model"],
        subject=row["subject_id"],
        prompt=row["prompt_id"],
        hash=row["input_hash"],
        mode=row["mode"],
        fallback=bool(row["fallback"]),
        latency_ms=row["latency"],
        cost_usd=row["cost"],
        valid=bool(row["valid"]),
        repaired=bool(row["repaired"]),
        input_tokens=row["input_tokens"],
        output_tokens=row["output_tokens"],
        recorded_at=from_millis(row["recorded_at"]),
    )
