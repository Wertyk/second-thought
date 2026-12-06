"""Probe the SQLite capabilities required by the runtime."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass

import sqlite_vec

MINIMUM_SQLITE = (3, 47, 0)


@dataclass(frozen=True, slots=True)
class SQLiteCapabilities:
    version: str
    error: str | None
    sqlite_vec_loaded: bool


def check_sqlite() -> SQLiteCapabilities:
    version = sqlite3.sqlite_version
    try:
        with closing(sqlite3.connect(":memory:")) as connection:
            sqlite_vec_loaded = _check_sqlite_vec(connection)
            if sqlite3.sqlite_version_info < MINIMUM_SQLITE:
                return SQLiteCapabilities(
                    version, "SQLite 3.47 or newer is required", sqlite_vec_loaded
                )

            try:
                _check_fts5(connection)
            except sqlite3.Error as error:
                return SQLiteCapabilities(version, f"FTS5 probe failed: {error}", sqlite_vec_loaded)
    except sqlite3.Error as error:
        return SQLiteCapabilities(version, f"SQLite connection failed: {error}", False)

    return SQLiteCapabilities(version, None, sqlite_vec_loaded)


def _check_fts5(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE VIRTUAL TABLE probe USING fts5(body, content='', contentless_delete=1)"
    )
    connection.execute("INSERT INTO probe(probe, rank) VALUES ('secure-delete', 1)")
    connection.execute("INSERT INTO probe(rowid, body) VALUES (1, 'selfcheck')")
    connection.commit()
    connection.execute("DELETE FROM probe WHERE rowid = 1")
    if connection.execute("SELECT rowid FROM probe WHERE probe MATCH 'selfcheck'").fetchone():
        raise sqlite3.OperationalError("deleted row is still searchable")


def _check_sqlite_vec(connection: sqlite3.Connection) -> bool:
    try:
        connection.enable_load_extension(True)
        try:
            sqlite_vec.load(connection)
        finally:
            connection.enable_load_extension(False)
        connection.execute("SELECT vec_version()").fetchone()
    except AttributeError, OSError, sqlite3.Error:
        return False
    return True
