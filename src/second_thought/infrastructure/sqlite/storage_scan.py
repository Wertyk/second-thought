"""Scan persisted bytes and logical text for terms from an erasure request."""

import json
from base64 import b64decode
from collections.abc import Iterator, Sequence
from io import BytesIO
from sqlite3 import Connection
from typing import BinaryIO

from second_thought.application.ports.storage import KeyVault
from second_thought.domain.services.leak_detection import match_restatement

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

_SCOPE = """WITH RECURSIVE
    subject_events(id) AS (
        SELECT event_id FROM events WHERE subject_id = :subject
        UNION SELECT child_event_id FROM event_links JOIN subject_events ON parent_event_id = id
    ),
    subject_claims(id) AS (
        SELECT claim_id FROM claims WHERE subject_id = :subject
            OR event_id IN subject_events
        UNION SELECT claim_id FROM claims JOIN subject_claims ON parent_claim_id = id
        UNION SELECT claim_id FROM claim_premises JOIN subject_claims ON premise_claim_id = id
    ),
    subject_beliefs(id) AS (SELECT belief_id FROM beliefs WHERE subject_id = :subject),
    subject_actions(id) AS (
        SELECT action_id FROM actions WHERE subject_id = :subject
        UNION SELECT action_id FROM action_uses WHERE claim_id IN subject_claims
            OR belief_id IN subject_beliefs
    ),
    subject_decisions(id) AS (
        SELECT decision_id FROM decisions WHERE turn_event_id IN subject_events
            OR reply_event_id IN subject_events
        UNION SELECT decision_id FROM decision_uses WHERE belief_id IN subject_beliefs
    ),
    subject_judgments(id) AS (
        SELECT judgment_id FROM llm_judgments WHERE subject_id = :subject
        UNION SELECT judgment_id FROM judgment_inputs WHERE event_id IN subject_events
        UNION SELECT j.judgment_id FROM claims c JOIN llm_judgments j
            ON c.judgment_hash = j.input_hash AND c.subject_id = j.subject_id
            WHERE c.claim_id IN subject_claims
    )
"""

_SUBJECT_TABLES = (
    "subject_keys",
    "deks",
    "beliefs",
    "sor_snapshots",
    "tombstones",
    "restrictions",
    "consent_requests",
    "baseline_facts",
)
_ROW_SCOPE = {
    **dict.fromkeys(_SUBJECT_TABLES, "r.subject_id = :subject"),
    "events": "r.event_id IN subject_events",
    "event_links": "r.parent_event_id IN subject_events OR r.child_event_id IN subject_events",
    "claims": "r.claim_id IN subject_claims",
    "claim_premises": "r.claim_id IN subject_claims OR r.premise_claim_id IN subject_claims",
    "claim_retirements": "r.claim_id IN subject_claims",
    "belief_resolutions": "r.claim_id IN subject_claims",
    "redacted_evidence": "r.claim_id IN subject_claims",
    "belief_events": """r.belief_id IN subject_beliefs OR r.cause_id IN subject_events
        OR r.cause_id IN subject_claims""",
    "invalidations": """r.subject_id = :subject OR r.cause_event_id IN subject_events
        OR r.cause_claim_id IN subject_claims""",
    "graph_edges": """r.src IN subject_events OR r.dst IN subject_events
        OR r.src IN subject_claims OR r.dst IN subject_claims
        OR r.src IN subject_beliefs OR r.dst IN subject_beliefs
        OR r.src IN subject_actions OR r.dst IN subject_actions""",
    "actions": "r.action_id IN subject_actions",
    "action_uses": "r.action_id IN subject_actions",
    "action_revisions": "r.subject_id = :subject OR r.action_id IN subject_actions",
    "decisions": "r.decision_id IN subject_decisions",
    "decision_uses": "r.decision_id IN subject_decisions",
    "outcomes": "r.resolved_by IN subject_events OR r.resolved_by IN subject_claims",
    "embeddings": "r.item_id IN subject_events OR r.item_id IN subject_claims",
    "cascade_processed": "r.event_id IN subject_events",
    "leak_probe_hashes": """r.receipt_id IN (SELECT receipt_id FROM tombstones
        WHERE subject_id = :subject)""",
    "blocked_writes": "r.subject_id = :subject OR r.event_id IN subject_events",
    "receipts": "json_extract(r.body_json, '$.subject') = :subject",
    "tombstone_exceptions": """r.tombstone_id IN (SELECT tombstone_id FROM tombstones
        WHERE subject_id = :subject)""",
    "baseline_documents": "r.subject_id = :subject OR r.event_id IN subject_events",
    "llm_judgments": "r.judgment_id IN subject_judgments",
    "judgment_inputs": "r.judgment_id IN subject_judgments",
    "search_claims": "r.claim_id IN subject_claims",
}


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


def count_logical_hits(
    conn: Connection, vault: KeyVault, tokens: Sequence[bytes], *, subject: str
) -> int:
    """Scan subject-owned and derived rows, including indexed and sealed text."""
    if not tokens:
        return 0
    terms = [token.decode() for token in tokens]
    hits = sum(
        len(match_restatement(text, terms).terms)
        for texts in (_sqlite_text(conn, subject), _sealed_text(conn, vault, subject))
        for text in texts
    )
    for term in terms:
        # FTS is contentless, so ask the index which documents contain each term or phrase.
        phrase = '"' + term.replace('"', '""') + '"'
        hits += int(
            conn.execute(
                _SCOPE  # noqa: S608  # The scope is a fixed SQL fragment.
                + """SELECT count(*) FROM fts_claims
                JOIN search_claims ON search_id = fts_claims.rowid
                WHERE claim_id IN subject_claims AND fts_claims MATCH :phrase""",
                {"subject": subject, "phrase": phrase},
            ).fetchone()[0]
        )
    return hits


def _sqlite_text(conn: Connection, subject: str) -> Iterator[str]:
    for table, scope in _ROW_SCOPE.items():
        rows = conn.execute(
            _SCOPE + f"SELECT r.* FROM {table} r WHERE {scope}",  # noqa: S608
            {"subject": subject},
        )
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


def _sealed_text(conn: Connection, vault: KeyVault, subject: str) -> Iterator[str]:
    for table, record_id, dek, columns in _SEALED_TEXT:
        # The schema identifiers above are fixed.
        query = f"""SELECT r.*, d.subject_id AS key_subject FROM {table} r
            JOIN deks d ON r.{dek} = d.dek_id
            WHERE d.subject_id = :subject OR ({_ROW_SCOPE[table]})"""  # noqa: S608
        rows = conn.execute(_SCOPE + query, {"subject": subject})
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
