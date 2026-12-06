import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import sqlite_vec

from second_thought.interfaces.cli.main import main


def test_installed_selfcheck_build_passes_on_supported_sqlite() -> None:
    result = subprocess.run(
        [Path(sys.executable).with_name("second-thought"), "selfcheck", "--build"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"SQLite {sqlite3.sqlite_version}" in result.stdout
    assert "FTS5 contentless_delete and secure-delete: available" in result.stdout
    assert any(
        status in result.stdout
        for status in ("sqlite-vec: loaded", "sqlite-vec: unavailable (NumPy fallback required)")
    )


def test_selfcheck_build_rejects_older_sqlite(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.46.1")
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 46, 1))

    assert main(["selfcheck", "--build"]) == 1

    output = capsys.readouterr()
    assert "SQLite 3.46.1" in output.out
    assert "SQLite 3.47 or newer is required" in output.err


def test_selfcheck_build_rejects_unavailable_fts5(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    connect = sqlite3.connect

    def authorize(action: int, *_details: str | None) -> int:
        if action == sqlite3.SQLITE_CREATE_VTABLE:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def connect_without_fts5(database: str) -> sqlite3.Connection:
        connection = connect(database)
        connection.set_authorizer(authorize)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect_without_fts5)

    assert main(["selfcheck", "--build"]) == 1
    assert "FTS5 probe failed" in capsys.readouterr().err


def test_selfcheck_build_reports_unavailable_sqlite_vec_without_failing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unavailable(_connection: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("extension unavailable")

    monkeypatch.setattr(sqlite_vec, "load", unavailable)

    assert main(["selfcheck", "--build"]) == 0
    assert "sqlite-vec: unavailable (NumPy fallback required)" in capsys.readouterr().out
