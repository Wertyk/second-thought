"""Copy an immutable seed pair and replace every seed record's envelope."""

import sqlite3
from contextlib import closing
from pathlib import Path

from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.sqlite.database import SQLiteDatabase

# These are the encrypted stores populated by trusted scenario imports.
_LEDGER = (
    ("events", "event_id", "payload_dek", ("payload_ct",)),
    ("claims", "claim_id", "dek_id", ("value_ct", "quote_ct")),
    ("action_revisions", "revision_id", "dek_id", ("body_ct",)),
    ("sor_snapshots", "snapshot_id", "dek_id", ("body_ct",)),
)
_BASELINE = (("baseline_documents", "document_id", "dek_id", ("body_ct",)),)

type _Envelope = tuple[str, str, str, tuple[str, ...]]


def copy_seed(source: Path, target: Path, template_key: bytes, session_key: bytes) -> None:
    stores = (
        (source, target, _LEDGER),
        (source.with_suffix(".baseline.db"), target.with_suffix(".baseline.db"), _BASELINE),
    )
    for before, after, envelopes in stores:
        with (
            closing(sqlite3.connect(f"{before.resolve().as_uri()}?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(after)) as dst,
        ):
            src.backup(dst)
        _rekey(
            SQLiteDatabase(before, initialize=False),
            SQLiteDatabase(after, initialize=False),
            envelopes,
            template_key,
            session_key,
        )


def _rekey(
    template: SQLiteDatabase,
    database: SQLiteDatabase,
    envelopes: tuple[_Envelope, ...],
    old: bytes,
    new: bytes,
) -> None:
    source = SQLiteKeyVault(template, old)
    target = SQLiteKeyVault(database, new)
    with template.snapshot() as original, database.connection() as conn:
        # The unpublished copy can be discarded on failure. Keep old wrapped keys out of a
        # disk rollback journal while replacing them and compacting the copy.
        conn.execute("PRAGMA journal_mode = MEMORY")
        conn.execute("PRAGMA secure_delete = ON")
        with database.transaction(connection=conn):
            triggers = conn.execute(
                "SELECT name, sql FROM sqlite_schema WHERE name IN "
                "('events_keep_payload', 'events_keep_payload_key') ORDER BY name"
            ).fetchall()
            for name, _ in triggers:
                conn.execute(f"DROP TRIGGER {name}")
            old_ids = {row[0] for row in conn.execute("SELECT dek_id FROM deks")}
            conn.execute("DELETE FROM subject_keys")
            # Open from the read-only template database while building fresh envelopes.
            for envelope in envelopes:
                old_ids.difference_update(_reseal(original, conn, source, target, envelope))
            if old_ids:
                raise ValueError("Template contains unexpected encrypted records")
            target.preserve_index_keys(source)
            for _, sql in triggers:
                conn.execute(sql)
        conn.execute("VACUUM")
        conn.execute("PRAGMA journal_mode = WAL")


def _reseal(
    original: sqlite3.Connection,
    conn: sqlite3.Connection,
    source: SQLiteKeyVault,
    target: SQLiteKeyVault,
    envelope: _Envelope,
) -> set[str]:
    table, row_id, key_id, columns = envelope
    fields = ", ".join(f"r.{field}" for field in columns)
    rows = original.execute(
        f"SELECT r.{row_id}, r.{key_id}, d.subject_id, {fields} FROM {table} r "  # noqa: S608
        f"LEFT JOIN deks d ON r.{key_id} = d.dek_id WHERE r.{columns[0]} IS NOT NULL"
    ).fetchall()
    replaced = set()
    for identity, ref, subject, *ciphertexts in rows:
        if subject is None:
            raise ValueError("A template record has no encryption key")
        plaintext = source.open(
            subject,
            ref,
            {
                column: value
                for column, value in zip(columns, ciphertexts, strict=True)
                if value is not None
            },
            table=table,
            record_id=str(identity),
        )
        seal = target.seal(subject, str(identity), plaintext, table=table)
        assignments = ", ".join(f"{field} = ?" for field in (*columns, key_id))
        conn.execute(
            f"UPDATE {table} SET {assignments} WHERE {row_id} = ?",  # noqa: S608
            (*(seal.ciphertexts.get(column) for column in columns), seal.dek_id, identity),
        )
        replaced.add(str(ref))
    return replaced
