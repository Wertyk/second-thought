"""Connection and transaction management for the ledger."""

import sqlite3
from collections import defaultdict
from collections.abc import Generator, Sequence
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_UNKNOWN_ACTIVATION = 2**63 - 1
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
            _migrate_consent(connection)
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


def _migrate_consent(connection: sqlite3.Connection) -> None:
    has_activations = connection.execute(
        "SELECT 1 FROM pragma_table_info('claims') WHERE name = 'activated_at'"
    ).fetchone()
    has_effective_times = connection.execute(
        "SELECT 1 FROM pragma_table_info('tombstone_exceptions') WHERE name = 'effective_at'"
    ).fetchone()
    if has_activations and has_effective_times:
        return
    grants: dict[tuple[str, str], list[int]] = defaultdict(list)
    for subject, attribute, issued_at in connection.execute(
        """SELECT body_json ->> '$.subject', body_json ->> '$.request.target',
            body_json ->> '$.issued_at' FROM receipts WHERE signature <> ''
        AND body_json ->> '$.operation' = 'consent'
        AND body_json ->> '$.erased.claims_deleted' = 0"""
    ):
        if not isinstance(issued_at, str):
            continue
        try:
            issued = datetime.fromisoformat(issued_at)
        except ValueError:
            continue
        if issued.utcoffset() is not None:
            grants[subject, attribute].append(to_millis(issued))
    for times in grants.values():
        times.sort()
    if not has_activations:
        connection.execute("ALTER TABLE claims ADD COLUMN activated_at INTEGER")
    _migrate_consent_activations(connection, grants, unique_only=has_activations is not None)
    if not has_effective_times:
        _migrate_tombstone_exceptions(connection, grants)
    connection.execute(
        "INSERT INTO meta VALUES ('consent_chronology_repaired', '1') ON CONFLICT DO NOTHING"
    )


def _migrate_consent_activations(
    connection: sqlite3.Connection,
    grants: dict[tuple[str, str], list[int]],
    *,
    unique_only: bool,
) -> None:
    requests: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for subject, attribute, claim_id, requested_at in connection.execute(
        """SELECT c.subject_id, c.attribute, c.claim_id, q.recorded_at
        FROM consent_requests q JOIN claims c USING (claim_id)
        WHERE q.status = 'allowed' ORDER BY q.recorded_at"""
    ):
        requests[subject, attribute].append((claim_id, requested_at))
    for slot, entries in requests.items():
        connection.executemany(
            "UPDATE claims SET activated_at = ? WHERE claim_id = ?",
            _legacy_activations(entries, grants.get(slot, []), unique_only=unique_only),
        )


def _legacy_activations(
    requests: Sequence[tuple[str, int]], grants: Sequence[int], *, unique_only: bool
) -> Generator[tuple[int, str]]:
    # Erased requests can leave unmatched receipts. Delay visibility to the latest
    # possible grant, or keep the claim hidden when no qualifying receipt survives.
    latest = grants[-1] if grants else _UNKNOWN_ACTIVATION
    if len(grants) != len(requests) or any(
        requested > grant for (_, requested), grant in zip(requests, grants, strict=True)
    ):
        if not unique_only:
            for claim_id, requested in requests:
                yield (latest if latest >= requested else _UNKNOWN_ACTIVATION), claim_id
        return

    # A grant before the next request closes this group: every grant so far must
    # belong to a request already present. Within an overlapping group the receipt
    # does not name the request, so use the group's latest possible activation.
    for index in reversed(range(len(requests))):
        ends_group = index + 1 == len(requests) or grants[index] < requests[index + 1][1]
        if ends_group:
            latest = grants[index]
        # A staged ledger may also contain exact activations recorded by adc744a.
        starts_group = index == 0 or grants[index - 1] < requests[index][1]
        if not unique_only or (starts_group and ends_group):
            yield latest, requests[index][0]


def _migrate_tombstone_exceptions(
    connection: sqlite3.Connection, grants: dict[tuple[str, str], list[int]]
) -> None:
    connection.execute("ALTER TABLE tombstone_exceptions ADD COLUMN effective_at INTEGER")
    exceptions = connection.execute(
        """SELECT x.tombstone_id, x.attribute, x.value_key, t.subject_id,
            min(c.activated_at) AS known_activation
        FROM tombstone_exceptions x JOIN tombstones t USING (tombstone_id)
        JOIN tombstones same_erasure ON same_erasure.receipt_id = t.receipt_id
            AND same_erasure.subject_id = t.subject_id
        LEFT JOIN consent_requests q ON q.tombstone_id = same_erasure.tombstone_id
            AND q.status = 'allowed'
        LEFT JOIN claims c ON c.claim_id = q.claim_id AND c.attribute = x.attribute
            AND c.value_key = x.value_key AND c.activated_at < ?
        GROUP BY x.tombstone_id, x.attribute, x.value_key, t.subject_id""",
        (_UNKNOWN_ACTIVATION,),
    ).fetchall()
    # One erasure writes matching slot and value tombstones together. For older
    # erasures without a linked request, use the latest matching grant as the cutoff.
    connection.executemany(
        """UPDATE tombstone_exceptions SET effective_at = ?
        WHERE tombstone_id = ? AND attribute = ? AND value_key = ?""",
        (
            (
                activation
                if activation is not None
                else max(grants.get((subject, attr), []), default=None),
                tombstone,
                attr,
                value_key,
            )
            for tombstone, attr, value_key, subject, activation in exceptions
        ),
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
