"""A SQLite-backed envelope vault for per-record ciphertexts."""

import hmac
from collections.abc import Mapping
from secrets import token_bytes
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

    def _subject_kek(self, subject: str, wrapped_seed: bytes) -> bytes:
        seed = aes_key_unwrap(self._master_kek, wrapped_seed)
        return _derive(seed, b"st/subject-kek/v1/" + subject.encode())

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
