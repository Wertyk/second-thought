"""Connection and transaction management for the ledger."""

import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path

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
    def __init__(self, path: Path) -> None:
        self.path = path
        self._active: ContextVar[sqlite3.Connection | None] = ContextVar(
            "ledger_connection", default=None
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript(Path(__file__).with_name("schema.sql").read_text())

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
    def transaction(self) -> Generator[None]:
        if self._active.get() is not None:
            yield
            return
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            token = self._active.set(connection)
            try:
                yield
                connection.execute("COMMIT")
            finally:
                # Closing an unfinished transaction rolls it back.
                self._active.reset(token)
