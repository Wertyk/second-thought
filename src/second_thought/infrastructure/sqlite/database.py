"""Connection and transaction management for the ledger."""

import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_PRAGMAS = """
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;
PRAGMA recursive_triggers = ON;
PRAGMA temp_store = MEMORY;
"""


def to_millis(when: datetime) -> int:
    return (when - _EPOCH) // timedelta(milliseconds=1)


def from_millis(when: int) -> datetime:
    return _EPOCH + timedelta(milliseconds=when)


class SQLiteDatabase:
    def __init__(self, path: Path, *, initialize: bool = True) -> None:
        self.path = path
        self.lock = RLock()
        self._active: ContextVar[sqlite3.Connection | None] = ContextVar(
            "ledger_connection", default=None
        )
        if not initialize:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            schema = Path(__file__).with_name("schema.sql").read_text()
            pragmas, _, body = schema.partition("BEGIN IMMEDIATE;")
            connection.executescript(pragmas)
            connection.execute("BEGIN IMMEDIATE")
            legacy = (
                connection.execute(
                    "SELECT 1 FROM pragma_table_info('llm_judgments') WHERE name = 'judgment_id'"
                ).fetchone()
                is None
                and connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name = 'llm_judgments'"
                ).fetchone()
                is not None
            )
            if legacy:
                connection.execute("ALTER TABLE judgment_inputs RENAME TO legacy_judgment_inputs")
                connection.execute("ALTER TABLE llm_judgments RENAME TO legacy_llm_judgments")
            statement = ""
            for line in body.strip().removesuffix("COMMIT;").splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    connection.execute(statement)
                    statement = ""
            if legacy:
                _migrate_judgments(connection)
            # Outcomes already retain per-resolution attribution for older ledgers.
            connection.execute("DROP TABLE IF EXISTS source_reliability")
            if not connection.execute(
                "SELECT 1 FROM pragma_table_info('claims') WHERE name = 'activated_at'"
            ).fetchone():
                _migrate_consent_activations(connection)
            if not connection.execute(
                "SELECT 1 FROM pragma_table_info('invalidations') WHERE name = 'cause_event_id'"
            ).fetchone():
                connection.execute(
                    "ALTER TABLE invalidations ADD COLUMN cause_event_id "
                    "TEXT REFERENCES events(event_id)"
                )
            connection.execute("COMMIT")

    @contextmanager
    def connection(self) -> Generator[sqlite3.Connection]:
        current = self._active.get()
        if current is not None:
            yield current
            return
        with closing(sqlite3.connect(self.path, autocommit=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.executescript(_PRAGMAS)
            yield connection

    @contextmanager
    def snapshot(self) -> Generator[sqlite3.Connection]:
        current = self._active.get()
        if current is not None:
            yield current
            return
        with self.connection() as connection:
            connection.execute("BEGIN")
            token = self._active.set(connection)
            try:
                yield connection
            finally:
                self._active.reset(token)

    @contextmanager
    def transaction(self, *, connection: sqlite3.Connection | None = None) -> Generator[None]:
        if self._active.get() is not None:
            yield
            return
        context = self.connection() if connection is None else nullcontext(connection)
        with self.lock, context as conn:
            conn.execute("BEGIN IMMEDIATE")
            token = self._active.set(conn)
            try:
                yield
                conn.execute("COMMIT")
            finally:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                self._active.reset(token)


def _migrate_consent_activations(connection: sqlite3.Connection) -> None:
    connection.execute("ALTER TABLE claims ADD COLUMN activated_at INTEGER")
    # Legacy receipts identify the subject and attribute. The latest matching grant is
    # a safe cutoff when multiple receipts could correspond to the same claim.
    connection.execute(
        """UPDATE claims AS c SET activated_at = coalesce((
            SELECT max(CAST(round(unixepoch(body_json ->> '$.issued_at', 'subsec') * 1000)
                AS INTEGER)) AS granted_at
            FROM receipts WHERE signature <> ''
            AND body_json ->> '$.operation' = 'consent'
            AND body_json ->> '$.erased.claims_deleted' = 0
            AND body_json ->> '$.subject' = c.subject_id
            AND body_json ->> '$.request.target' = c.attribute
            HAVING granted_at >= c.recorded_at
        ), 9223372036854775807)
        WHERE c.claim_id IN (SELECT claim_id FROM consent_requests WHERE status = 'allowed')"""
    )


def _migrate_judgments(connection: sqlite3.Connection) -> None:
    # Old rows used their hash as the seal's row ID. Keep that ID and ciphertext.
    connection.execute("""
        INSERT INTO llm_judgments
        SELECT j.input_hash, j.input_hash, coalesce(d.subject_id, (
            SELECT min(e.subject_id) FROM legacy_judgment_inputs i
            JOIN events e ON i.event_id = e.event_id WHERE i.input_hash = j.input_hash
        ), ''), j.model, j.prompt_id, j.output_ct, j.dek_id, j.valid, j.repaired,
            j.fallback, j.mode, j.latency, j.input_tokens, j.output_tokens, j.cost, coalesce((
                SELECT max(e.recorded_at) FROM legacy_judgment_inputs i
                JOIN events e ON i.event_id = e.event_id WHERE i.input_hash = j.input_hash
            ), 0)
        FROM legacy_llm_judgments j LEFT JOIN deks d ON j.dek_id = d.dek_id
    """)
    connection.execute("INSERT INTO judgment_inputs SELECT * FROM legacy_judgment_inputs")
    connection.execute("DROP TABLE legacy_judgment_inputs")
    connection.execute("DROP TABLE legacy_llm_judgments")
