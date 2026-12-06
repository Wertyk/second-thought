"""A SQLite-backed envelope vault for per-record ciphertexts."""

import hmac
from collections.abc import Mapping
from pathlib import Path
from secrets import token_bytes
from sqlite3 import Connection
from typing import override
from urllib.parse import quote
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.keywrap import aes_key_unwrap, aes_key_wrap

from second_thought.application.ports.storage import KeyVault, SealedRecord
from second_thought.infrastructure.crypto.master_key import KEY_BYTES
from second_thought.infrastructure.sqlite.database import SQLiteDatabase

_NONCE_BYTES = 12


def _derive(key: bytes, label: bytes) -> bytes:
    return HKDF(hashes.SHA256(), KEY_BYTES, salt=None, info=label).derive(key)


def _aad(table: str, row_id: str, dek_id: str) -> bytes:
    return f"{table}|{row_id}|{dek_id}".encode()


class SQLiteKeyVault(KeyVault):
    def __init__(self, database: SQLiteDatabase, master_key: bytes) -> None:
        if len(master_key) != KEY_BYTES:
            raise ValueError("The master key must contain 32 bytes")
        self._database = database
        self._master_kek = _derive(master_key, b"st/kek/v1")
        self._value_key = _derive(master_key, b"st/value-key/v1")
        self._reference_key = _derive(master_key, b"st/ledger-reference/v1")
        with database.connection() as conn:
            keys = _stored_index_keys(conn, "main", self._master_kek)
        if keys is not None:
            self._value_key, self._reference_key = keys

    def _subject_kek(self, subject: str, wrapped_seed: bytes) -> bytes:
        seed = aes_key_unwrap(self._master_kek, wrapped_seed)
        return _subject_key(subject, seed)

    @override
    def seal(
        self, subject: str, record_id: str, plaintexts: Mapping[str, bytes], *, table: str
    ) -> SealedRecord:
        dek_id = uuid4().hex
        dek = token_bytes(KEY_BYTES)
        aad = _aad(table, record_id, dek_id)
        ciphertexts = {}
        cipher = AESGCM(dek)
        for column, plaintext in plaintexts.items():
            nonce = token_bytes(_NONCE_BYTES)
            ciphertexts[column] = nonce + cipher.encrypt(
                nonce, column.encode() + b"\0" + plaintext, aad
            )

        with self._database.transaction(), self._database.connection() as connection:
            row = connection.execute(
                "SELECT wrapped FROM subject_keys WHERE subject_id = ?", (subject,)
            ).fetchone()
            if row is None:
                wrapped_seed = aes_key_wrap(self._master_kek, token_bytes(KEY_BYTES))
                connection.execute(
                    "INSERT INTO subject_keys(subject_id, wrapped, master_version)VALUES (?, ?, 1)",
                    (subject, wrapped_seed),
                )
            else:
                wrapped_seed = row["wrapped"]
            wrapped_dek = aes_key_wrap(self._subject_kek(subject, wrapped_seed), dek)
            connection.execute(
                "INSERT INTO deks(dek_id, subject_id, wrapped, kind) VALUES (?, ?, ?, ?)",
                (dek_id, subject, wrapped_dek, table),
            )
        return SealedRecord(dek_id, ciphertexts)

    @override
    def open(
        self,
        subject: str,
        ref: str,
        ciphertexts: Mapping[str, bytes],
        *,
        table: str,
        record_id: str,
    ) -> dict[str, bytes]:
        with self._database.connection() as connection:
            row = connection.execute(
                """SELECT d.wrapped AS wrapped_dek, s.wrapped AS wrapped_seed
                FROM deks d JOIN subject_keys s USING (subject_id)
                WHERE d.dek_id = ? AND d.subject_id = ?""",
                (ref, subject),
            ).fetchone()
        if row is None:
            raise KeyError("Record key is unavailable")

        dek = aes_key_unwrap(self._subject_kek(subject, row["wrapped_seed"]), row["wrapped_dek"])
        cipher = AESGCM(dek)
        aad = _aad(table, record_id, ref)
        plaintexts = {}
        for column, ciphertext in ciphertexts.items():
            nonce = ciphertext[:_NONCE_BYTES]
            if len(nonce) != _NONCE_BYTES:
                raise InvalidTag
            plaintext = cipher.decrypt(nonce, ciphertext[_NONCE_BYTES:], aad)
            # Authenticate the column name too, so ciphertexts in the same record cannot be swapped.
            marker = column.encode() + b"\0"
            if not plaintext.startswith(marker):
                raise InvalidTag
            plaintexts[column] = plaintext[len(marker) :]
        return plaintexts

    @override
    def shred(self, subject: str, ref: str) -> None:
        with self._database.connection() as connection:
            connection.execute(
                "DELETE FROM deks WHERE dek_id = ? AND subject_id = ?", (ref, subject)
            )

    @override
    def value_key(self, subject: str, attribute: str, normalized_value: bytes) -> bytes:
        material = b"|".join(
            (quote(subject, safe="").encode(), attribute.encode(), normalized_value)
        )
        return hmac.digest(self._value_key, material, "sha256")

    def reference_token(self, kind: str, value: str) -> str:
        return hmac.digest(self._reference_key, f"{kind}|{value}".encode(), "sha256").hex()

    def preserve_index_keys(self, source: SQLiteKeyVault) -> None:
        """Preserve the copied slot and reference identities across envelope changes."""
        self._value_key, self._reference_key = source._value_key, source._reference_key
        with self._database.transaction(), self._database.connection() as conn:
            _store_index_keys(
                conn, "main", self._master_kek, (self._value_key, self._reference_key)
            )


def session_master_key(master: bytes, sid: str) -> bytes:
    return _derive(master, b"st/sandbox/v1/" + sid.encode())


def _subject_key(subject: str, seed: bytes) -> bytes:
    return _derive(seed, b"st/subject-kek/v1/" + subject.encode())


_INDEX_KEY_ROW = "wrapped_index_keys"


def _stored_index_keys(
    conn: Connection,
    database: str,
    master_kek: bytes,
) -> tuple[bytes, bytes] | None:
    row = conn.execute(
        f"SELECT value FROM {database}.meta WHERE key = ?",  # noqa: S608
        (_INDEX_KEY_ROW,),
    ).fetchone()
    if row is None:
        return None
    joined = aes_key_unwrap(master_kek, bytes.fromhex(row[0]))
    return joined[:KEY_BYTES], joined[KEY_BYTES:]


def rotate_master_key(database: SQLiteDatabase, baseline_path: Path, old: bytes, new: bytes) -> int:
    """Rotate both stores offline, preserving keyed slot and idempotency identities."""
    if old == new:
        raise ValueError("The replacement master key must differ from the current key")
    if len(new) != KEY_BYTES:
        raise ValueError("The replacement master key must contain 32 bytes")
    with database.lock, database.connection() as conn:
        names = ["main"]
        if baseline_path.is_file():
            conn.execute("ATTACH DATABASE ? AS baseline", (str(baseline_path),))
            names.append("baseline")
        try:
            # SQLite's multi-file commit uses a super-journal outside WAL mode.
            for name in names:
                conn.execute(f"PRAGMA {name}.journal_mode = DELETE")
                conn.execute(f"PRAGMA {name}.synchronous = FULL")
                conn.execute(f"PRAGMA {name}.secure_delete = ON")
            conn.execute("BEGIN EXCLUSIVE")
            count = sum(_rotate_store(conn, name, old, new) for name in names)
            conn.execute("COMMIT")
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            for name in names:
                conn.execute(f"PRAGMA {name}.journal_mode = WAL")
        return count


def _rotate_store(conn: Connection, database: str, old: bytes, new: bytes) -> int:
    # SQL identifiers come exclusively from the hard-coded names in rotate_master_key.
    old_kek, new_kek = (_derive(key, b"st/kek/v1") for key in (old, new))
    keys = _stored_index_keys(conn, database, old_kek) or (
        _derive(old, b"st/value-key/v1"),
        _derive(old, b"st/ledger-reference/v1"),
    )
    count = 0
    subjects = conn.execute(f"SELECT subject_id, wrapped FROM {database}.subject_keys").fetchall()  # noqa: S608
    for subject, wrapped in subjects:
        old_subject = _subject_key(subject, aes_key_unwrap(old_kek, wrapped))
        seed = token_bytes(KEY_BYTES)
        new_subject = _subject_key(subject, seed)
        keys_in_use = conn.execute(
            f"SELECT dek_id, wrapped FROM {database}.deks WHERE subject_id = ?",  # noqa: S608
            (subject,),
        ).fetchall()
        conn.executemany(
            f"UPDATE {database}.deks SET wrapped = ? WHERE dek_id = ?",  # noqa: S608
            (
                (aes_key_wrap(new_subject, aes_key_unwrap(old_subject, data)), dek_id)
                for dek_id, data in keys_in_use
            ),
        )
        count += len(keys_in_use)
        conn.execute(
            f"""UPDATE {database}.subject_keys SET wrapped = ?, master_version = master_version + 1
            WHERE subject_id = ?""",  # noqa: S608
            (aes_key_wrap(new_kek, seed), subject),
        )
    _store_index_keys(conn, database, new_kek, keys)
    return count


def _store_index_keys(
    conn: Connection, database: str, kek: bytes, keys: tuple[bytes, bytes]
) -> None:
    conn.execute(
        f"""INSERT INTO {database}.meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE
        SET value = excluded.value""",  # noqa: S608
        (_INDEX_KEY_ROW, aes_key_wrap(kek, b"".join(keys)).hex()),
    )
