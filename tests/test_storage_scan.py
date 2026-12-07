import json
from io import BytesIO
from pathlib import Path
from random import Random
from secrets import token_bytes
from typing import override

from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.storage_scan import count_logical_hits, count_raw_hits


def test_long_needles_do_not_hit_random_database_sized_buffers() -> None:
    random = Random(23)  # noqa: S311  # Reproducible sample of random-looking pages.
    tokens = (b"diabet", b"metformin", b"blood sugar", b"insulin", b"synthetic-erasure-sentinel")
    assert all(count_raw_hits(random.randbytes(1024 * 1024), tokens) == 0 for _ in range(200))


def test_raw_scan_checks_the_minimum_length_and_ignores_short_needles() -> None:
    assert count_raw_hits(b"\0T2D\0DiaBET\0", (b"t2d", b"diabet")) == 1


def test_short_scan_checks_fts_and_decoded_receipt_text(tmp_path: Path) -> None:
    database = SQLiteDatabase(tmp_path / "session.db")
    vault = SQLiteKeyVault(database, token_bytes(32))
    # These valid binary encodings also contain an apparent whole-word match.
    signature = "A+T2D/" + "A" * 80 + "=="
    public_key = "A+T2D/" + "A" * 37 + "="
    body = json.dumps(
        {"request": {"target": "T2D"}, "signature": signature, "signer": {"public_key": public_key}}
    ).replace('"target": "T2D"', r'"target": "T\u0032D"')
    with database.connection() as conn:
        conn.execute("INSERT INTO fts_claims(body) VALUES ('synthetic T2D document'), ('T2DX')")
        conn.execute(
            "INSERT INTO receipts VALUES (?, ?, ?, ?, ?, NULL)",
            (
                "synthetic-id",
                "forget",
                body,
                signature,
                "synthetic-key",
            ),
        )
        assert count_logical_hits(conn, vault, (b"t2d",)) == 2


def test_logical_scan_finds_a_five_word_phrase_in_contentless_fts(tmp_path: Path) -> None:
    database = SQLiteDatabase(tmp_path / "session.db")
    vault = SQLiteKeyVault(database, token_bytes(32))
    phrase = b"synthetic alpha beta gamma syndrome"
    with database.connection() as conn:
        conn.executemany(
            "INSERT INTO fts_claims(body) VALUES (?)",
            [(f"Notes containing {phrase.decode()}",), ("synthetic alpha beta gamma",)],
        )
        assert count_logical_hits(conn, vault, (phrase,)) == 1


def test_logical_scan_counts_a_five_word_phrase_in_sqlite_text(tmp_path: Path) -> None:
    database = SQLiteDatabase(tmp_path / "session.db")
    vault = SQLiteKeyVault(database, token_bytes(32))
    phrase = b"synthetic alpha beta gamma syndrome"
    with database.connection() as conn:
        conn.execute("INSERT INTO meta VALUES (?, ?)", ("synthetic-note", phrase.decode()))
        assert count_logical_hits(conn, vault, (phrase,)) == 1


def test_raw_scan_streams_boundary_spanning_matches_without_double_counting() -> None:
    class ShortReads(BytesIO):
        @override
        def read(self, size: int | None = -1, /) -> bytes:
            assert size is not None
            assert size > 0
            return super().read(min(size, 5))

    raw = b"___AAaaaaaAAAAA_BoUnDaRy_boundary___"
    tokens = (b"aaaaaa", b"boundary", b"short")
    with ShortReads(raw) as stream:
        assert count_raw_hits(stream, tokens) == count_raw_hits(raw, tokens) == 4
