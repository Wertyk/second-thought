"""Scan persisted bytes and logical text for terms from an erasure request."""

import json
import re
from base64 import b64decode
from collections.abc import Iterator, Sequence
from io import BytesIO
from sqlite3 import Connection
from typing import BinaryIO

from second_thought.application.ports.storage import KeyVault
from second_thought.domain.services.normalization import normalized_key

_MIN_RAW_BYTES = 6
_SCAN_CHUNK_BYTES = 1024 * 1024

# Table, record ID used for AAD, DEK reference, and sealed text fields.
_SEALED_TEXT = (
    ("events", "event_id", "payload_dek", ("payload_ct",)),
    ("claims", "claim_id", "dek_id", ("value_ct", "quote_ct")),
    ("actions", "action_id", "dek_id", ("params_ct",)),
    ("action_revisions", "revision_id", "dek_id", ("body_ct",)),
    ("decisions", "decision_id", "dek_id", ("body_ct",)),
    ("sor_snapshots", "snapshot_id", "dek_id", ("body_ct",)),
    ("llm_judgments", "judgment_id", "dek_id", ("output_ct",)),
    ("baseline_documents", "document_id", "dek_id", ("body_ct",)),
)


def count_raw_hits(data: bytes | BinaryIO, tokens: Sequence[bytes]) -> int:
    """Scan needles of at least six bytes without interpreting the file format.

    For uniform random bytes, an n-byte needle with k ASCII case variants has
    chance-hit probability at most max(S - n + 1, 0) * k / 256**n in S bytes.
    Since k <= 2**n, the worst-case bound is S / 128**n per needle.
    """
    needles = [token.lower() for token in tokens if len(token) >= _MIN_RAW_BYTES]
    if not needles:
        return 0
    stream = BytesIO(data) if isinstance(data, bytes) else data
    overlap = max(map(len, needles)) - 1
    offsets = [0] * len(needles)
    tail = b""
    hits = 0
    while True:
        chunk = stream.read(_SCAN_CHUNK_BYTES)
        window = tail + chunk.lower()
        limit = max(len(window) - overlap, 0) if chunk else len(window)
        for index, needle in enumerate(needles):
            end = offsets[index]
            while 0 <= (found := window.find(needle, end)) < limit:
                hits += 1
                end = found + len(needle)
            offsets[index] = max(end - limit, 0)
        if not chunk:
            return hits
        tail = window[limit:]


def count_short_text_hits(conn: Connection, vault: KeyVault, tokens: Sequence[bytes]) -> int:
    """Count short whole-term matches in persisted text and per FTS document."""
    terms = [token.decode() for token in tokens if len(token) < _MIN_RAW_BYTES]
    if not terms:
        return 0
    patterns = [re.compile(rf"(?<!\w){re.escape(term)}(?!\w)") for term in terms]
    hits = 0
    for texts in (_sqlite_text(conn), _sealed_text(conn, vault)):
        for text in texts:
            normalized = normalized_key(text)
            hits += sum(len(pattern.findall(normalized)) for pattern in patterns)
    for term in terms:
        # FTS is contentless, so ask the index which documents contain each term or phrase.
        phrase = '"' + term.replace('"', '""') + '"'
        hits += int(
            conn.execute(
                "SELECT count(*) FROM fts_claims WHERE fts_claims MATCH ?", (phrase,)
            ).fetchone()[0]
        )
    return hits


def _sqlite_text(conn: Connection) -> Iterator[str]:
    for (table,) in conn.execute(
        """SELECT name FROM pragma_table_list
        WHERE schema = 'main' AND type = 'table' AND name NOT GLOB 'sqlite_*'"""
    ):
        quoted = '"' + table.replace('"', '""') + '"'
        # Quote schema-derived identifiers and inspect actual TEXT values.
        rows = conn.execute(f"SELECT * FROM main.{quoted}")  # noqa: S608
        columns = [column[0] for column in rows.description or ()]
        for row in rows:
            for column, value in zip(columns, row, strict=True):
                if not isinstance(value, str):
                    continue
                if table == "receipts" and column == "signature" and _base64_size(value, 64):
                    continue
                yield from _text_fields(
                    value, receipt_body=table == "receipts" and column == "body_json"
                )


def _sealed_text(conn: Connection, vault: KeyVault) -> Iterator[str]:
    for table, record_id, dek, columns in _SEALED_TEXT:
        # The schema identifiers above are fixed.
        rows = conn.execute(f"""SELECT r.*, d.subject_id AS key_subject FROM {table} r
            JOIN deks d ON r.{dek} = d.dek_id""")  # noqa: S608
        for row in rows:
            ciphertexts = {column: row[column] for column in columns if row[column] is not None}
            if not ciphertexts:
                continue
            plaintexts = vault.open(
                row["key_subject"],
                row[dek],
                ciphertexts,
                table=table,
                record_id=str(row[record_id]),
            )
            for payload in plaintexts.values():
                yield from _text_fields(payload.decode(errors="replace"))


def _text_fields(text: str, *, receipt_body: bool = False) -> Iterator[str]:
    if not text.lstrip().startswith(("{", "[", '"')):
        yield text
        return
    try:
        value = json.loads(text)
    except ValueError, RecursionError:
        yield text
        return
    if receipt_body and isinstance(value, dict):
        # Receipt signing fields contain base64-encoded Ed25519 data.
        if _base64_size(value.get("signature"), 64):
            del value["signature"]
        signer = value.get("signer")
        if isinstance(signer, dict) and _base64_size(signer.get("public_key"), 32):
            del signer["public_key"]
    yield from _json_strings(value)


def _json_strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _json_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _json_strings(item)


def _base64_size(value: object, size: int) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return len(b64decode(value, validate=True)) == size
    except ValueError:
        return False
