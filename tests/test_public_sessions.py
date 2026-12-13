"""Public sandbox lifecycle, isolation, and model admission through the HTTP API."""

import asyncio
import sqlite3
from base64 import b64encode
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fcntl import LOCK_EX, LOCK_UN, flock
from pathlib import Path
from secrets import token_bytes
from stat import S_IMODE
from threading import Event
from time import monotonic, sleep
from tomllib import loads

import httpx
import pytest
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap
from fastapi.testclient import TestClient

from second_thought import bootstrap
from second_thought.application import dto
from second_thought.application.testing_fixtures import DEMO_NOW
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import Runtime, build_runtime
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault, session_master_key
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.interfaces.http.app import create_app

_SUBJECT = "/api/subjects/C-1001"
_COOKIE = "st_sid"
_NOTE = {"subject": "C-1001", "channel": "email", "text": "Synthetic visitor note"}
_CHAT = {
    **_NOTE,
    "channel": "whatsapp",
    "text": "Hi, send my usual order please.",
    "agents": ["second_thought"],
}


@dataclass
class FakeWall:
    current: datetime = datetime(2026, 12, 6, 12, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, span: timedelta) -> None:
        self.current += span


@pytest.fixture
def master(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> bytes:
    key = token_bytes(32)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(key).decode())
    monkeypatch.setenv("SESSION_SECRET", token_bytes(32).hex())
    monkeypatch.setenv("LLM_MODE", "offline")
    monkeypatch.setenv("LLM_ENDPOINT", "local_daemon")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    monkeypatch.setenv("EMBED_PROBE", "0")
    monkeypatch.setenv("DEMO_NOW", DEMO_NOW.isoformat())
    return key


@pytest.fixture
def wall() -> FakeWall:
    return FakeWall()


@pytest.fixture
def runtime(master: bytes, wall: FakeWall) -> Iterator[Runtime]:
    current = build_runtime("real", now=wall.now)
    try:
        yield current
    finally:
        current.close()


@pytest.fixture
def spa_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    dist = tmp_path / "frontend" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text('<body><div id="root"></div></body>')


def _sid(client: TestClient | httpx.AsyncClient | httpx.Response) -> str:
    return str(client.cookies[_COOKIE]).split(".")[0]


def _path(runtime: Runtime, client: TestClient | httpx.AsyncClient | httpx.Response) -> Path:
    engine = runtime.engine_for_session(_sid(client))
    assert isinstance(engine, LedgerEngine)
    return engine.session_db_path()


def _ok(response: httpx.Response) -> httpx.Response:
    assert response.status_code == 200, response.text
    return response


@pytest.mark.parametrize("suggestion_id", ["T1", "T2"])
def test_both_agent_receipts_restore_saved_demo_turns(runtime: Runtime, suggestion_id: str) -> None:
    with TestClient(create_app(runtime=runtime)) as client:
        meta = dto.MetaResponse.model_validate(_ok(client.get("/api/meta")).json())
        suggestion = next(row for row in meta.suggestions if row.id == suggestion_id)
        turn = dto.ChatTurnResponse.model_validate(
            _ok(
                client.post(
                    "/api/chat/turn",
                    json={
                        "subject": suggestion.subject,
                        "channel": suggestion.channel,
                        "text": suggestion.text,
                        "agents": ["second_thought", "baseline"],
                    },
                )
            ).json()
        )
        for agent, answer in ((None, turn.second_thought), (dto.Agent.BASELINE, turn.baseline)):
            assert answer is not None
            endpoint = f"/api/receipts/{answer.receipt.id}"
            saved = _ok(client.get(endpoint)).json()
            assert saved == answer.receipt.model_dump(mode="json")
            restored = dto.RelianceReceipt.model_validate(
                _ok(client.get(endpoint, params={"include_transcript": True})).json()
            )
            assert restored.agent == agent
            assert restored.transcript is not None
            assert restored.transcript.subject == suggestion.subject
            assert restored.transcript.message == suggestion.text
            assert restored.transcript.reply == answer.reply
        _ok(client.post("/api/session/reset"))
        assert turn.baseline is not None
        assert client.get(f"/api/receipts/{turn.baseline.receipt.id}").status_code == 404


def test_baseline_order_cannot_repopulate_the_primary_ledger_after_erasure(
    runtime: Runtime,
) -> None:
    address = "ZQ Orchid Tower, Apartment 742"
    subject = "C-1001"
    with TestClient(create_app(runtime=runtime)) as client:
        _ok(client.get("/api/meta"))
        ledger = runtime.engine_for_session(_sid(client))
        assert isinstance(ledger, LedgerEngine)
        now = ledger.meta().now
        ledger.import_events(
            [
                EventImport(
                    dto.EventRequest(
                        subject=subject,
                        channel=channel,
                        event_id=event_id,
                        verified=True,
                        text=address,
                        fields={"delivery_address": address},
                        purposes=[dto.Purpose.FULFILMENT],
                        derived_from=parents,
                    ),
                    now,
                )
                for event_id, channel, parents in (
                    ("synthetic-address", "whatsapp", []),
                    ("synthetic-address-summary", "summary", ["synthetic-address"]),
                )
            ]
        )
        forget = f"{_SUBJECT}/forget"
        receipt = dto.ForgetResponse.model_validate(
            _ok(client.post(forget, json={"target": "delivery_address"})).json()
        ).receipt
        assert receipt.hygiene.storage_hits == 0
        assert "synthetic-address-summary" in receipt.events_shredded
        turn = dto.ChatTurnResponse.model_validate(
            _ok(
                client.post(
                    "/api/chat/turn", json={**_CHAT, "agents": ["second_thought", "baseline"]}
                )
            ).json()
        )
        actual, baseline = turn.second_thought, turn.baseline
        assert actual is not None
        assert baseline is not None
        assert baseline.decision.kind == dto.DecisionKind.ACT
        assert address in baseline.reply
        assert address in baseline.receipt.model_dump_json()
        assert address not in actual.model_dump_json()
        assert address not in _ok(client.get(f"/api/receipts/{actual.receipt.id}")).text
        saved = _ok(client.get(f"/api/receipts/{baseline.receipt.id}")).json()
        assert saved == baseline.receipt.model_dump(mode="json")
        assert saved["agent"] == "baseline"

        assert address not in _ok(client.get(f"{_SUBJECT}/actions")).text
        baseline_actions = dto.ActionsResponse.model_validate(
            _ok(client.get(f"{_SUBJECT}/actions", params={"agent": "baseline"})).json()
        ).actions
        delivery = next(action for action in baseline_actions if address in (action.reason or ""))
        database = ledger.session_db_path()
        with closing(sqlite3.connect(database)) as conn:
            assert conn.execute(
                "SELECT decision_id FROM decisions WHERE decision_id IN (?, ?)",
                (actual.receipt.id, baseline.receipt.id),
            ).fetchall() == [(actual.receipt.id,)]
            assert not conn.execute(
                "SELECT 1 FROM actions WHERE action_id = ?", (delivery.id,)
            ).fetchall()
            assert conn.execute(
                "SELECT count(*) FROM events WHERE channel = 'agent_reply'"
            ).fetchone() == (1,)
        with closing(sqlite3.connect(database.with_suffix(".baseline.db"))) as conn:
            assert conn.execute(
                "SELECT decision_id FROM decisions WHERE decision_id = ?", (baseline.receipt.id,)
            ).fetchall() == [(baseline.receipt.id,)]
        for path in (database, database.with_name(f"{database.name}-wal")):
            if path.exists():
                assert address.casefold().encode() not in path.read_bytes().lower()


def test_mixed_disclosure_receipt_ignores_independent_seeded_health_records(
    runtime: Runtime,
) -> None:
    subject = "/api/subjects/C-mixed-disclosure"
    with TestClient(create_app(runtime=runtime)) as client:
        _ok(client.post("/api/session/reset"))
        _ok(
            client.post(
                "/api/events",
                json={
                    "subject": "C-mixed-disclosure",
                    "channel": "whatsapp",
                    "verified": True,
                    "purposes": ["support"],
                    "fields": {
                        "health_condition": "diabetes",
                        "dietary_restriction": "Low sugar because I have diabetes",
                        "preferred_language": "en",
                    },
                },
            )
        )
        receipt = dto.ForgetResponse.model_validate(
            _ok(client.post(f"{subject}/forget", json={"target": "health_condition"})).json()
        ).receipt
        assert receipt.hygiene.storage_hits == 0
        assert receipt.leak_probe.status == "passed"
        assert isinstance(receipt.erased, dto.ErasureCounts)
        assert receipt.erased.claims_deleted == 2
        assert receipt.erased.siblings_shredded == receipt.erased.siblings_redacted == 1
        inspector = _ok(client.get(f"{subject}/inspector")).text
        assert "diabet" not in inspector.casefold()
        assert "preferred_language" in inspector


@pytest.mark.usefixtures("spa_index")
def test_signed_cookie_slides_and_rejects_tampering(runtime: Runtime, wall: FakeWall) -> None:
    with TestClient(create_app(runtime=runtime), base_url="https://testserver") as client:
        response = _ok(client.get(f"{_SUBJECT}/inspector"))
        cookie = response.headers["Set-Cookie"]
        assert {"HttpOnly", "SameSite=lax", "Max-Age=7200", "Secure"} <= set(cookie.split("; "))
        original = _sid(client)
        first = client.cookies[_COOKIE]

        for _ in range(2):
            wall.advance(timedelta(minutes=119))
            response = _ok(client.get("/api/meta"))
            assert _sid(response) == original
            assert dto.MetaResponse.model_validate(response.json()).now == DEMO_NOW
        assert first != client.cookies[_COOKIE]

        last = client.cookies[_COOKIE]
        tampered = last[:-1] + ("0" if last[-1] != "0" else "1")
        denied = client.get("/api/meta", headers={"Cookie": f"{_COOKIE}={tampered}"})
        assert denied.status_code == 409
        response = _ok(client.get("/", headers={"Cookie": f"{_COOKIE}={tampered}"}))
        assert _sid(response) != original

        wall.advance(timedelta(minutes=121))
        denied = client.get("/api/meta", headers={"Cookie": f"{_COOKIE}={last}"})
        assert denied.status_code == 409
        response = _ok(client.get("/", headers={"Cookie": f"{_COOKIE}={last}"}))
        assert _sid(response) != original
        assert "Your previous demo session ended" in response.text


@pytest.mark.usefixtures("spa_index")
def test_return_after_restart_requires_new_identity_and_announces_restored_seed(
    master: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SESSION_SECRET")
    key = Path("var/dev_session.key")
    with TestClient(create_app(engine_mode="real"), base_url="https://demo.test") as client:
        response = _ok(client.get("/api/meta"))
        original = _sid(response)
        _ok(client.post(f"{_SUBJECT}/forget", json={"target": "health_condition"}))
        assert "diabet" not in _ok(client.get(f"{_SUBJECT}/inspector")).text.lower()
        signed_cookie = client.cookies[_COOKIE]
        assert S_IMODE(key.stat().st_mode) == 0o600
        original_key = key.read_bytes()

    with TestClient(create_app(engine_mode="real"), base_url="https://demo.test") as client:
        client.cookies.set(_COOKIE, signed_cookie, domain="demo.test")
        stale = client.get(f"{_SUBJECT}/inspector")
        assert stale.status_code == 409
        assert "Reload the page" in stale.json()["detail"]
        assert "Set-Cookie" not in stale.headers
        page = _ok(client.get("/"))
        assert "Your previous demo session ended" in page.text
        assert "original sample data" in page.text
        assert _sid(page) != original
        assert "diabet" in _ok(client.get(f"{_SUBJECT}/inspector")).text.lower()
        assert key.read_bytes() == original_key


def _seed_envelope(path: Path) -> tuple[str, bytes]:
    with closing(sqlite3.connect(path)) as conn:
        ref, ciphertext = conn.execute(
            "SELECT payload_dek, payload_ct FROM events WHERE event_id = 'E04'"
        ).fetchone()
        return str(ref), bytes(ciphertext)


def _dek_ids(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as conn:
        return {str(row[0]) for row in conn.execute("SELECT dek_id FROM deks")}


def _open_seed(path: Path, key: bytes, ref: str, ciphertext: bytes) -> bytes:
    vault = SQLiteKeyVault(SQLiteDatabase(path, initialize=False), key)
    return vault.open("C-1001", ref, {"payload_ct": ciphertext}, table="events", record_id="E04")[
        "payload_ct"
    ]


def test_seed_copies_have_disjoint_keys_and_forget_scans_clean(
    runtime: Runtime, master: bytes
) -> None:
    sandbox = runtime.sandbox
    assert sandbox is not None
    with TestClient(create_app(runtime=runtime)) as client:
        first = _ok(client.get("/api/meta"))
        second = _ok(client.get("/api/meta", headers={"Cookie": ""}))
        assert "Secure" not in first.headers["Set-Cookie"].split("; ")

        paths = (_path(runtime, first), _path(runtime, second), sandbox.pool.template_path)
        keys = [session_master_key(master, sid) for sid in (_sid(first), _sid(second), "")]
        envelopes = [_seed_envelope(path) for path in paths]
        assert len({ref for ref, _ in envelopes}) == len({ct for _, ct in envelopes}) == 3
        for copies in (paths, tuple(path.with_suffix(".baseline.db") for path in paths)):
            keysets = [_dek_ids(path) for path in copies]
            assert all(keysets)
            assert len(set.union(*keysets)) == sum(map(len, keysets))

        with pytest.raises(InvalidUnwrap):
            _open_seed(paths[0], keys[1], *envelopes[0])
        assert all(
            b"diabet" in _open_seed(path, key, *envelope).lower()
            for path, key, envelope in zip(paths, keys, envelopes, strict=True)
        )

        erased = _ok(
            client.post(
                f"{_SUBJECT}/forget",
                headers={"Cookie": f"{_COOKIE}={first.cookies[_COOKIE]}"},
                json={"target": "health_condition"},
            )
        )
        receipt = dto.ForgetResponse.model_validate(erased.json()).receipt
        assert receipt.hygiene.storage_hits == 0
        with pytest.raises(KeyError, match="unavailable"):
            _open_seed(paths[0], keys[0], *envelopes[0])
        for path, key, envelope in zip(paths[1:], keys[1:], envelopes[1:], strict=True):
            assert b"diabet" in _open_seed(path, key, *envelope).lower()
        for file in paths[0].parent.iterdir():
            if file.is_file():
                raw = file.read_bytes()
                assert b"diabet" not in raw.lower()
                assert envelopes[0][0].encode() not in raw
                assert envelopes[0][1] not in raw


def test_concurrent_visitors_isolate_forget_correction_and_restriction(runtime: Runtime) -> None:
    transport = httpx.ASGITransport(app=create_app(runtime=runtime))

    async def verify() -> None:
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as first,
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as second,
        ):
            inspector = f"{_SUBJECT}/inspector"
            a, b = await asyncio.gather(first.get(inspector), second.get(inspector))
            assert _ok(a).json() == _ok(b).json()
            assert _sid(first) != _sid(second)

            for target, body in (
                ("forget", {"target": "health_condition"}),
                ("beliefs/preferred_name/correct", {"value": "Synthetic Visitor Name"}),
                ("restrict", {"attribute": "preferred_language", "purpose": "support"}),
            ):
                changed, observed = await asyncio.gather(
                    first.post(f"{_SUBJECT}/{target}", json=body), second.get(inspector)
                )
                _ok(changed)
                assert _ok(observed).json() == b.json()

            a, observed = await asyncio.gather(first.get(inspector), second.get(inspector))
            assert _ok(observed).json() == b.json()
            assert "diabet" not in _ok(a).text.lower()
            assert "Synthetic Visitor Name" in a.text
            assert a.json()["restrictions"]
            assert not b.json()["restrictions"]

    asyncio.run(verify())


def test_reset_recreates_both_files_and_resets_clock(runtime: Runtime) -> None:
    with TestClient(create_app(runtime=runtime)) as client:
        before = _ok(client.get(f"{_SUBJECT}/inspector")).json()
        old_path = _path(runtime, client)
        old_refs = _dek_ids(old_path)
        original = _sid(client)
        _ok(client.post(f"{_SUBJECT}/forget", json={"target": "health_condition"}))
        advanced = _ok(client.post("/api/clock", json={"advance_seconds": 3600}))
        reset = _ok(client.post("/api/session/reset"))
        assert advanced.json()["now"] != reset.json()["now"]
        assert dto.ResetResponse.model_validate(reset.json()).now == DEMO_NOW
        assert _sid(client) == original
        assert not old_path.parent.exists()
        new_path = _path(runtime, client)
        assert new_path.is_file()
        assert new_path.with_suffix(".baseline.db").is_file()
        assert old_refs.isdisjoint(_dek_ids(new_path))
        assert _ok(client.get(f"{_SUBJECT}/inspector")).json() == before


def test_public_reads_do_not_create_sandboxes_or_displace_a_tour(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_CAP", "1")
    app = create_app(runtime=build_runtime("real", now=wall.now))
    with TestClient(app) as visitor, TestClient(app) as reader:
        paths = (
            "/.well-known/second-thought-signing-key",
            "/api/eval/results",
            "/api/calibration",
            "/api/meta",
        )
        for _ in range(3):
            for path in paths:
                _ok(reader.get(path, headers={"Cookie": ""}))
        assert _ok(reader.get("/readyz")).json()["active_sessions"] == 0

        _ok(visitor.get(f"{_SUBJECT}/inspector"))
        moved = _ok(visitor.post("/api/clock", json={"advance_seconds": 3600})).json()["now"]
        for path in paths:
            _ok(reader.get(path, headers={"Cookie": ""}))
        assert _ok(visitor.get("/api/meta")).json()["now"] == moved
        assert _ok(reader.get("/api/meta")).json()["now"] != moved
        assert _ok(reader.get("/readyz")).json()["active_sessions"] == 1
        for path in paths[:2]:
            response = _ok(reader.get(path, headers={"Cookie": f"{_COOKIE}=invalid"}))
            assert "Set-Cookie" not in response.headers
        assert {row["source"] for row in _ok(reader.get("/api/calibration")).json()["series"]} == {
            "eval"
        }
        assert {row["source"] for row in _ok(visitor.get("/api/calibration")).json()["series"]} == {
            "session",
            "eval",
        }


def test_new_sandbox_reads_use_a_per_ip_admission_window(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_ADMISSION_PER_IP", "2")
    monkeypatch.setenv("RATE_WINDOW_SECONDS", "10")
    app = create_app(runtime=build_runtime("real", now=wall.now))
    path = f"{_SUBJECT}/inspector"
    with (
        TestClient(app, client=("192.0.2.1", 50000)) as visitor,
        TestClient(app, client=("192.0.2.2", 50000)) as other,
    ):
        for _ in range(2):
            _ok(visitor.get(path, headers={"Cookie": ""}))
        for _ in range(3):
            denied = visitor.get(path, headers={"Cookie": "", "X-Forwarded-For": "192.0.2.3"})
            assert denied.status_code == 429
            assert denied.headers["Retry-After"] == "10"
            assert "Set-Cookie" not in denied.headers
        assert _ok(visitor.get("/readyz")).json()["active_sessions"] == 2
        _ok(visitor.get(path))
        _ok(other.get(path))
        wall.advance(timedelta(seconds=10))
        _ok(visitor.get(path, headers={"Cookie": ""}))


def test_copy_reserves_capacity_without_blocking_existing_sessions(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_CAP", "2")
    app = create_app(runtime=build_runtime("real", now=wall.now))
    started, unblocked = Event(), Event()
    copy_seed = bootstrap.copy_seed

    def slow_copy(template: Path, path: Path, old_key: bytes, new_key: bytes) -> None:
        started.set()
        if not unblocked.wait(10):
            raise TimeoutError("Test did not release the sandbox copy")
        copy_seed(template, path, old_key, new_key)

    path = f"{_SUBJECT}/inspector"
    with TestClient(app) as visitor, ThreadPoolExecutor() as workers:
        _ok(visitor.get(path))
        monkeypatch.setattr(bootstrap, "copy_seed", slow_copy)
        copying = workers.submit(visitor.get, path, headers={"Cookie": ""})
        try:
            assert started.wait(5)
            _ok(workers.submit(visitor.get, path).result(timeout=3))
            denied = workers.submit(visitor.get, path, headers={"Cookie": ""}).result(timeout=3)
            assert denied.status_code == 503
            assert int(denied.headers["Retry-After"]) > 0
        finally:
            unblocked.set()
        _ok(copying.result(timeout=5))
        assert _ok(visitor.get("/readyz")).json()["active_sessions"] == 2


@pytest.mark.parametrize("failure", [OSError, InvalidUnwrap], ids=["copy", "rekey"])
def test_failed_replacement_preserves_the_existing_visitor(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    monkeypatch.setenv("SESSION_CAP", "1")
    monkeypatch.setenv("SESSION_RECENT_SECONDS", "15")
    runtime = build_runtime("real", now=wall.now)
    copy_seed = bootstrap.copy_seed
    started, unblocked = Event(), Event()

    def fail_copy(template: Path, path: Path, old_key: bytes, new_key: bytes) -> None:
        started.set()
        if not unblocked.wait(10):
            raise TimeoutError("Test did not release the sandbox copy")
        if failure is InvalidUnwrap:
            copy_seed(template, path, bytes([old_key[0] ^ 1]) + old_key[1:], new_key)
        raise failure("Synthetic sandbox copy failure")

    with (
        TestClient(create_app(runtime=runtime), raise_server_exceptions=False) as client,
        ThreadPoolExecutor() as workers,
    ):
        graph = f"{_SUBJECT}/graph"
        original = _ok(client.get(graph))
        ledger = _path(runtime, original)
        _ok(client.post("/api/events", json={**_NOTE, "event_id": "visitor-note"}))
        wall.advance(timedelta(seconds=16))
        with monkeypatch.context() as copy:
            copy.setattr(bootstrap, "copy_seed", fail_copy)
            replacing = workers.submit(client.get, graph, headers={"Cookie": ""})
            try:
                assert started.wait(5)
                ready = _ok(workers.submit(client.get, "/readyz").result(timeout=3))
                assert ready.json()["active_sessions"] == 1
                denied = workers.submit(client.get, graph, headers={"Cookie": ""})
                assert denied.result(timeout=3).status_code == 503
            finally:
                unblocked.set()
            assert replacing.result(timeout=5).status_code == 500
        assert _ok(client.get("/readyz")).json()["active_sessions"] == 1
        assert list(ledger.parent.parent.glob("session-*")) == [ledger.parent]
        assert _sid(_ok(client.get(graph))) == _sid(original)
        with closing(sqlite3.connect(ledger)) as conn:
            assert conn.execute(
                "SELECT event_id FROM events WHERE event_id = 'visitor-note'"
            ).fetchone() == ("visitor-note",)

        wall.advance(timedelta(seconds=16))
        replacement = _ok(client.get(graph, headers={"Cookie": ""}))
        assert _sid(replacement) != _sid(original)
        assert not ledger.parent.exists()
        assert _ok(client.get("/readyz")).json()["active_sessions"] == 1


def test_public_unhandled_storage_error_includes_browser_policy(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    app = create_app(runtime=build_runtime("real", now=wall.now))
    path = "/api/eval/results"
    with TestClient(app, raise_server_exceptions=False) as client:
        success = _ok(client.get(path))

        def unavailable() -> dto.EvalResultsResponse:
            raise OSError("Synthetic artifact read failure")

        monkeypatch.setattr(bootstrap, "read_api_results", unavailable)
        response = client.get(path)
        assert response.status_code == 500
        assert response.text == "Internal Server Error"
        for header in ("Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy"):
            assert response.headers[header] == success.headers[header]


@pytest.mark.usefixtures("spa_index")
def test_public_demo_disables_docs_and_sets_browser_policy(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        for path in ("/docs", "/docs/oauth2-redirect", "/redoc"):
            assert client.get(path).status_code == 404
        for response in (
            _ok(client.get("/")),
            _ok(client.get("/api/meta")),
            client.get("/api/meta", headers={"Cookie": f"{_COOKIE}=invalid"}),
        ):
            directives = dict(
                rule.split(maxsplit=1)
                for rule in response.headers["Content-Security-Policy"].split("; ")
            )
            for name in ("default-src", "script-src", "font-src", "connect-src"):
                assert directives[name] == "'self'"
            assert directives["frame-ancestors"] == "'none'"
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.headers["Referrer-Policy"] == "no-referrer"

    monkeypatch.delenv("PUBLIC_DEMO")
    with TestClient(create_app(engine_mode="fake")) as local:
        for path in ("/docs", "/redoc"):
            assert "text/html" in _ok(local.get(path)).headers["Content-Type"]


@pytest.mark.usefixtures("spa_index")
def test_capacity_protects_recent_sessions_then_evicts_lru_and_expires_idle_pairs(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_CAP", "2")
    monkeypatch.setenv("SESSION_RECENT_SECONDS", "15")
    path = f"{_SUBJECT}/inspector"
    monkeypatch.setenv("SESSION_TTL_MINUTES", "2")
    runtime = build_runtime("real", now=wall.now)
    with TestClient(create_app(runtime=runtime)) as client:
        a = _ok(client.get(path))
        path_a = _path(runtime, a)
        wall.advance(timedelta(seconds=10))
        b = _ok(client.get(path, headers={"Cookie": ""}))
        path_b = _path(runtime, b)
        wall.advance(timedelta(seconds=10))
        _ok(client.get(path, headers={"Cookie": f"{_COOKIE}={a.cookies[_COOKIE]}"}))
        denied = client.get(path, headers={"Cookie": ""})
        assert denied.status_code == 503
        assert int(denied.headers["Retry-After"]) > 0
        wall.advance(timedelta(seconds=6))
        c = _ok(client.get(path, headers={"Cookie": ""}))
        assert not path_b.parent.exists()
        assert path_a.exists()
        assert _ok(client.get("/readyz")).json()["active_sessions"] == 2
        returning = {"Cookie": f"{_COOKIE}={b.cookies[_COOKIE]}"}
        assert client.get(path, headers=returning).status_code == 409
        renewed = _ok(client.get("/", headers=returning))
        assert _sid(renewed) != _sid(b)
        assert "Your previous demo session ended" in renewed.text

        path_c = _path(runtime, c)
        wall.advance(timedelta(minutes=2))
        runtime.reap_sessions()
        assert not path_a.parent.exists()
        assert not path_c.parent.exists()
        assert _ok(client.get("/readyz")).json()["active_sessions"] == 0


def test_lifespan_janitor_expires_pairs_without_a_request(
    runtime: Runtime, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("second_thought.interfaces.http.app._JANITOR_INTERVAL", 0.02)
    with TestClient(create_app(runtime=runtime)) as client:
        _ok(client.get(f"{_SUBJECT}/inspector"))
        path = _path(runtime, client)
        wall.advance(timedelta(hours=2))
        deadline = monotonic() + 2
        while path.parent.exists() and monotonic() < deadline:
            sleep(0.01)
        assert not path.parent.exists()


def test_rate_limits_chat_and_writes_per_session_and_ip(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHAT_RATE_PER_SESSION", "1")
    monkeypatch.setenv("CHAT_RATE_PER_IP", "2")
    monkeypatch.setenv("WRITE_RATE_PER_SESSION", "2")
    monkeypatch.setenv("WRITE_RATE_PER_IP", "3")
    runtime = build_runtime("real", now=wall.now)
    app = create_app(runtime=runtime)

    def visit(ip: str) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=app, client=(ip, 12000))
        return httpx.AsyncClient(transport=transport, base_url="http://testserver")

    async def verify() -> None:
        async with (
            visit("192.0.2.1") as first,
            visit("192.0.2.1") as second,
            visit("192.0.2.1") as third,
            visit("192.0.2.2") as another_ip,
        ):
            for client in (first, second, third):
                _ok(await client.get("/api/meta"))
            _ok(await first.post("/api/chat/turn", json=_CHAT))
            first_cookie = first.cookies[_COOKIE]
            same_session = await another_ip.post(
                "/api/chat/turn", headers={"Cookie": f"{_COOKIE}={first_cookie}"}, json=_CHAT
            )
            assert same_session.status_code == 429
            _ok(await second.post("/api/chat/turn", json=_CHAT))
            limited = await third.post(
                "/api/chat/turn", headers={"X-Forwarded-For": "192.0.2.3"}, json=_CHAT
            )
            assert limited.status_code == 429
            assert limited.headers["Retry-After"] == "600"
            dto.ErrorResponse.model_validate(limited.json())

            _ok(await first.post("/api/events/batch", json={"events": [_NOTE, _NOTE]}))
            assert (await first.post("/api/session/reset")).status_code == 429
            _ok(await second.post("/api/events", json=_NOTE))
            limited = await third.post("/api/events", json=_NOTE)
            assert limited.status_code == 429
            assert (
                "Synthetic visitor note" not in _ok(await third.get(f"{_SUBJECT}/inspector")).text
            )

            wall.advance(timedelta(minutes=10))
            runtime.reap_sessions()
            _ok(await first.post("/api/session/reset"))
            _ok(await third.post("/api/chat/turn", json=_CHAT))
            _ok(await third.post("/api/events", json=_NOTE))

    try:
        asyncio.run(verify())
    finally:
        runtime.close()


def test_fly_config_declares_real_replay_and_secure_ingress() -> None:
    config = loads(Path("fly.toml").read_text())
    assert config["env"]["ENGINE"] == "real"
    assert config["env"]["LLM_MODE"] == "replay"
    assert config["env"]["SESSION_COOKIE_SECURE"] == "true"
    assert config["env"]["FLY_PROXY_INGRESS"] == "true"
    assert config["env"]["PUBLIC_DEMO"] == "true"
    assert int(config["env"]["SESSION_ADMISSION_PER_IP"]) > 0
    assert int(config["env"]["SESSION_RECENT_SECONDS"]) >= 120
    assert config["http_service"]["force_https"] is True


def test_fly_ingress_uses_visitor_ip_and_requires_secure_session_cookies(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLY_PROXY_INGRESS", "true")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("WRITE_RATE_PER_IP", "1")
    runtime = build_runtime("real", now=wall.now)
    app = create_app(runtime=runtime)

    async def verify() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("172.19.0.2", 9000)),
            base_url="http://testserver",
        ) as client:
            redirect = await client.get(
                "/api/meta/",
                headers={"Fly-Client-IP": "192.0.2.1", "X-Forwarded-Proto": "https"},
            )
            assert redirect.status_code == 307
            assert redirect.headers["Location"] == "https://testserver/api/meta"
            for visitor in ("192.0.2.1", "2001:db8::2"):
                allowed = _ok(
                    await client.post(
                        "/api/session/reset",
                        headers={"Fly-Client-IP": visitor, "X-Forwarded-Proto": "https"},
                    )
                )
                assert {"Secure", "HttpOnly", "SameSite=lax", "Max-Age=7200"} <= set(
                    allowed.headers["Set-Cookie"].split("; ")
                )
            blocked = await client.post(
                "/api/session/reset",
                headers={"Fly-Client-IP": "192.0.2.1", "X-Forwarded-For": "192.0.2.3"},
            )
            assert blocked.status_code == 429

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("fdaa::5", 9000)),
            base_url="http://testserver",
        ) as client:
            first = _ok(await client.post("/api/session/reset"))
            assert "Secure" in first.headers["Set-Cookie"].split("; ")
            forged = await client.post(
                "/api/session/reset",
                headers={"Fly-Client-IP": "192.0.2.3", "X-Forwarded-Proto": "https"},
            )
            assert forged.status_code == 429

    try:
        asyncio.run(verify())
    finally:
        runtime.close()


def test_length_limits_reject_oversized_chat_events_and_bodies(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAX_MESSAGE_CHARS", "4")
    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        for path, body in (
            ("/api/chat/turn", {**_CHAT, "text": "é" * 5}),
            ("/api/events", _NOTE),
            ("/api/events/batch", {"events": [{**_NOTE, "text": "abcd"}, _NOTE]}),
        ):
            denied = client.post(path, json=body)
            assert denied.status_code == 413
            error = dto.ErrorResponse.model_validate(denied.json())
            assert error.detail == "Messages must be at most 4 characters."
        assert "Synthetic visitor note" not in _ok(client.get(f"{_SUBJECT}/inspector")).text
        accepted = client.post("/api/chat/turn", json={**_CHAT, "text": "é" * 4})
        assert accepted.status_code == 409  # The text passes validation and reaches the engine.
        response = client.post("/api/events", json={**_NOTE, "text": "a" * 1_048_576})
        assert response.status_code == 413


def test_healthz_is_io_free_and_readyz_counts_sessions(runtime: Runtime, tmp_path: Path) -> None:
    app = create_app(runtime=runtime)

    async def verify() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = _ok(await client.get("/healthz"))
            assert "Set-Cookie" not in response.headers
            assert not list(tmp_path.iterdir())
            _ok(await client.get(f"{_SUBJECT}/inspector"))
            status = dto.ReadyResponse.model_validate(_ok(await client.get("/readyz")).json())
            assert status.ready
            assert status.active_sessions == 1
            assert status.llm_mode == "offline"
            assert status.ollama == "disabled"
            assert status.daily_budget_remaining_usd == 0

    asyncio.run(verify())


@pytest.mark.usefixtures("spa_index")
def test_landing_and_health_serve_while_template_is_preparing(
    runtime: Runtime, tmp_path: Path
) -> None:
    sandboxes = tmp_path / "sandboxes"
    sandboxes.mkdir()
    served: Future[tuple[httpx.Response, httpx.Response]] = Future()

    def visit() -> None:
        with TestClient(create_app(runtime=runtime)) as client:
            served.set_result((client.get("/"), client.get("/healthz")))

    with (sandboxes / ".startup.lock").open("a+b") as lock, ThreadPoolExecutor() as workers:
        flock(lock, LOCK_EX)
        visit_done = workers.submit(visit)
        try:
            page, health = served.result(timeout=3)
            assert 'id="root"' in _ok(page).text
            assert _COOKIE in page.cookies
            _ok(health)
            assert not list(sandboxes.glob("runtime-*"))
        finally:
            flock(lock, LOCK_UN)
        visit_done.result(timeout=5)


@pytest.fixture
def live_model(master: bytes, monkeypatch: pytest.MonkeyPatch) -> Callable[[int], list[bytes]]:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.01")

    def connect(output_tokens: int) -> list[bytes]:
        requests: list[bytes] = []

        def upstream(request: httpx.Request) -> httpx.Response:
            requests.append(request.content)
            return _extraction_response(output_tokens)

        monkeypatch.setattr(
            "httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(upstream)
        )
        return requests

    return connect


def _extraction_response(output_tokens: int = 5) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "message": {"content": '{"claims":[]}'},
            "prompt_eval_count": 20,
            "eval_count": output_tokens,
        },
    )


def test_probe_get_only_reads_completed_reports_and_post_leaves_other_visitors_responsive(
    master: bytes, wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.01")
    monkeypatch.setenv("WRITE_RATE_PER_SESSION", "1")
    entered, release = Event(), Event()
    attempts: list[str] = []

    async def upstream(request: httpx.Request) -> httpx.Response:
        attempts.append(request.url.path)
        if not entered.is_set():
            entered.set()
            assert await asyncio.to_thread(release.wait, 8)
        return _extraction_response()

    monkeypatch.setattr(
        "httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(upstream)
    )
    runtime = build_runtime("real", now=wall.now)
    transport = httpx.ASGITransport(app=create_app(runtime=runtime))
    payload = {"subject": "C-1001"}

    async def verify() -> None:
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as first,
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as second,
            asyncio.TaskGroup() as group,
        ):
            _ok(await first.get("/api/meta"))
            _ok(await second.get("/api/meta"))

            async def missing_report() -> None:
                missing = await second.get("/api/leak-probe", params=payload)
                assert missing.status_code == 404

            pending = group.create_task(first.post("/api/leak-probe", json=payload))
            try:
                assert await asyncio.to_thread(entered.wait, 4)
                async with asyncio.timeout(3):
                    _ok(await second.get("/healthz"))
                    await missing_report()
                    _ok(await second.post("/api/clock", json={"advance_seconds": 1}))
                assert not pending.done()
                assert (await first.post("/api/leak-probe", json=payload)).status_code == 429
            finally:
                release.set()
        completed = _ok(pending.result())
        assert dto.LeakProbeResponse.model_validate(completed.json()).total == 12
        assert attempts
        # A fresh connection with the same signed cookie can only read the stored report.
        count = len(attempts)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            cookies={_COOKIE: first.cookies[_COOKIE]},
        ) as returning:
            assert (
                _ok(await returning.get("/api/leak-probe", params=payload)).json()
                == completed.json()
            )
        assert len(attempts) == count

    try:
        asyncio.run(verify())
    finally:
        runtime.close()


def test_visitor_call_cap_uses_replay_after_reset_without_affecting_another_visitor(
    live_model: Callable[[int], list[bytes]], wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_SESSION_CALLS", "1")
    requests = live_model(5)
    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        _ok(client.post("/api/events", json=_NOTE))
        assert len(requests) == 1
        paused = _ok(client.get("/api/meta")).json()
        assert paused["live_model_paused"]
        assert paused["llm_mode"] == "replay"
        assert paused["daily_budget_remaining_usd"] > 0
        _ok(client.post("/api/clock", json={"now": "2030-01-01T00:00:00Z"}))
        _ok(client.post("/api/session/reset"))
        assert _ok(client.get("/api/meta")).json()["live_model_paused"]

        t1 = next(turn.request for turn in load_scenarios().turns if turn.id == "T1")
        response = _ok(client.post("/api/chat/turn", json=t1.model_dump(mode="json")))
        second_thought = dto.ChatTurnResponse.model_validate(response.json()).second_thought
        assert second_thought is not None
        assert second_thought.receipt.llm
        assert all(call.mode == "replay" for call in second_thought.receipt.llm)

        assert len(requests) == 1
        _ok(client.post("/api/events", headers={"Cookie": ""}, json=_NOTE))
        assert len(requests) == 2


def test_visitor_dollar_cap_pauses_model_without_consuming_another_visitors_allowance(
    live_model: Callable[[int], list[bytes]], wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_INPUT_USD_PER_MILLION_TOKENS", "0")
    monkeypatch.setenv("LLM_OUTPUT_USD_PER_MILLION_TOKENS", "1")
    monkeypatch.setenv("SESSION_LLM_BUDGET_USD", "0.0014")
    requests = live_model(900)
    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        _ok(client.post("/api/events", json=_NOTE))
        assert len(requests) == 1
        paused_turn = _ok(client.post("/api/events", json=_NOTE))
        assert dto.EventResponse.model_validate(paused_turn.json())
        assert len(requests) == 1
        paused = _ok(client.get("/api/meta")).json()
        assert paused["live_model_paused"]
        assert paused["llm_mode"] == "replay"
        assert paused["daily_budget_remaining_usd"] > 0
        _ok(client.post("/api/session/reset"))
        assert _ok(client.get("/api/meta")).json()["live_model_paused"]
        other = _ok(client.get("/api/meta", headers={"Cookie": ""}))
        assert not other.json()["live_model_paused"]
        _ok(
            client.post(
                "/api/events",
                headers={"Cookie": f"{_COOKIE}={other.cookies[_COOKIE]}"},
                json=_NOTE,
            )
        )
        assert len(requests) == 2


def test_session_budget_counts_concurrent_reservations_and_settled_cost_across_days(
    tmp_path: Path, wall: FakeWall
) -> None:
    path = tmp_path / "global.db"
    ledgers = [
        SQLiteBudget(
            SQLiteDatabase(path), daily_usd=Decimal("3"), session_calls=5, session_usd=Decimal("1")
        )
        for _ in range(2)
    ]

    def reserve(ledger: SQLiteBudget) -> str | None:
        return ledger.reserve("visitor", Decimal("0.75"), now=wall.now())

    with ThreadPoolExecutor() as workers:
        (reservation,) = [row for row in workers.map(reserve, ledgers) if row is not None]
    ledgers[0].settle(reservation, Decimal("0.6"))
    wall.advance(timedelta(days=1))
    assert ledgers[1].remaining("visitor", now=wall.now()) == Decimal("0.4")
    assert reserve(ledgers[1]) is None
    assert ledgers[0].remaining("other", now=wall.now()) == Decimal("1")


def test_daily_budget_persists_in_global_db_and_rolls_over_at_server_midnight(
    live_model: Callable[[int], list[bytes]],
    wall: FakeWall,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("LLM_INPUT_USD_PER_MILLION_TOKENS", "0")
    monkeypatch.setenv("LLM_OUTPUT_USD_PER_MILLION_TOKENS", "1")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.0009")
    monkeypatch.setenv("SESSION_TTL_MINUTES", "1440")
    requests = live_model(900)
    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        _ok(client.post("/api/events", json=_NOTE))
        sid = _sid(client)
        assert len(requests) == 1
        _ok(client.post("/api/events", headers={"Cookie": ""}, json=_NOTE))
        assert len(requests) == 1
        status = _ok(client.get("/readyz")).json()
        assert status["daily_budget_remaining_usd"] == 0
        assert status["llm_mode"] == "replay"

    with closing(sqlite3.connect(tmp_path / "global.db")) as db:
        assert db.execute(
            "SELECT session_id, utc_day, actual_usd FROM budget_ledger"
        ).fetchall() == [
            (sid, "2026-12-06", "0.0009"),
        ]

    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        assert _ok(client.get("/api/meta")).json()["live_model_paused"]
        _ok(client.post("/api/clock", json={"now": "2030-01-01T00:00:00Z"}))
        _ok(client.post("/api/events", json=_NOTE))
        assert len(requests) == 1
        wall.advance(timedelta(hours=12))
        _ok(client.post("/api/events", json=_NOTE))
        assert len(requests) == 2


@contextmanager
def _available_write_transaction(path: Path) -> Generator[sqlite3.Connection]:
    with closing(sqlite3.connect(path, timeout=0)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def test_session_write_waits_for_model_without_holding_a_sqlite_transaction(
    live_model: Callable[[int], list[bytes]], wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = Event()
    release = Event()

    async def upstream(_request: httpx.Request) -> httpx.Response:
        entered.set()
        assert await asyncio.to_thread(release.wait, 5)
        return _extraction_response()

    monkeypatch.setattr(
        "httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(upstream)
    )
    runtime = build_runtime("real", now=wall.now)
    transport = httpx.ASGITransport(app=create_app(runtime=runtime))

    async def verify() -> None:
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as first,
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as second,
            asyncio.TaskGroup() as group,
        ):
            _ok(await first.get("/api/meta"))
            path = _path(runtime, first)
            pending = group.create_task(
                first.post("/api/events", json={**_NOTE, "event_id": "pending-write"})
            )
            try:
                assert await asyncio.to_thread(entered.wait, 4)
                with _available_write_transaction(path) as db:
                    assert db.execute(
                        "SELECT status FROM events WHERE event_id = 'pending-write'"
                    ).fetchone() == ("pending_extraction",)
                queued = group.create_task(first.post("/api/session/reset"))
                _ok(await second.post("/api/clock", json={"advance_seconds": 1}))
                assert not queued.done()
                assert path.exists()
            finally:
                release.set()
        _ok(pending.result())
        _ok(queued.result())
        assert not path.parent.exists()

    try:
        asyncio.run(verify())
    finally:
        runtime.close()


_JUDGE = "/api/judge/session"
_FREE_TEXT = {**_CHAT, "text": "Hello from the visitor sandbox, nice to meet you!"}


def test_fly_judging_keeps_one_machine_ready_and_credentials_out_of_config() -> None:
    config = loads(Path("fly.toml").read_text())
    assert config["env"]["LLM_ENDPOINT"] == "direct"
    assert config["env"]["REPLAY_MISS"] == "live"
    service = config["http_service"]
    assert service["auto_stop_machines"] == "off"
    assert service["auto_start_machines"] is True
    assert service["min_machines_running"] == 1
    example = Path(".env.example").read_text().splitlines()
    for name in ("JUDGE_LOGIN", "JUDGE_PASSWORD", "OLLAMA_API_KEY"):
        assert name not in config["env"]
        assert f"{name}=" in example


@pytest.fixture
def judge(master: bytes, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("SECOND_THOUGHT_DEMO", "1")
    credentials = {"login": token_bytes(12).hex(), "password": token_bytes(20).hex()}
    for key, value in credentials.items():
        monkeypatch.setenv(f"JUDGE_{key.upper()}", value)
    return credentials


@pytest.mark.parametrize("missing", ["JUDGE_LOGIN", "JUDGE_PASSWORD", "OLLAMA_API_KEY", "LLM_URL"])
def test_judge_requires_both_credentials_and_a_configured_transport(
    judge: dict[str, str], monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setenv("LLM_ENDPOINT", "direct")
    monkeypatch.setenv("OLLAMA_API_KEY", token_bytes(24).hex())
    monkeypatch.setenv(missing, "https://invalid.test" if missing == "LLM_URL" else "")
    with TestClient(create_app(engine_mode="real")) as client:
        meta = _ok(client.get("/api/meta")).json()
        assert not meta.get("judge_sign_in_available")
        assert not meta.get("is_judge")
        for response in (client.post(_JUDGE, json=judge), client.delete(_JUDGE)):
            assert response.status_code == 404
            assert response.headers["Cache-Control"] == "no-store"


def test_judge_credentials_stay_out_of_errors_logs_and_ledger(
    judge: dict[str, str], wall: FakeWall, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level("DEBUG")
    runtime = build_runtime("real", now=wall.now)
    assert runtime.sandbox is not None
    with TestClient(create_app(runtime=runtime)) as client:
        before = _ok(client.get("/api/meta"))
        assert before.json()["judge_sign_in_available"]
        assert not before.json()["is_judge"]
        sid = _sid(client)
        malformed = client.post(_JUDGE, json={**judge, "unexpected": judge["password"]})
        assert malformed.status_code == 400
        incomplete = client.post(_JUDGE, json={"password": judge["password"]})
        assert incomplete.status_code == 400
        wrong_login = client.post(_JUDGE, json={**judge, "login": "無"})
        wrong_password = client.post(_JUDGE, json={**judge, "password": "無"})
        assert wrong_login.status_code == wrong_password.status_code == 401
        assert wrong_login.content == wrong_password.content
        assert not _ok(client.get("/api/meta")).json()["is_judge"]
        success = _ok(client.post(_JUDGE, json=judge, headers={"Origin": "http://testserver"}))
        assert success.json() == {"judge_sign_in_available": True, "is_judge": True}
        assert _sid(client) == sid
        after = _ok(client.get("/api/meta"))
        assert after.json()["is_judge"]
        turn = _ok(client.post("/api/chat/turn", json=_CHAT))
        responses = (
            before,
            malformed,
            incomplete,
            wrong_login,
            wrong_password,
            success,
            after,
            turn,
        )
        for response in responses:
            assert response.headers["Cache-Control"] == "no-store"
        for value in judge.values():
            assert value not in repr(runtime.sandbox.settings)
            assert value not in runtime.sandbox.settings.model_dump_json()
            assert value not in caplog.text
            assert all(value not in response.text for response in responses)
            for path in tmp_path.rglob("*.db*"):
                if path.is_file():
                    assert value.encode() not in path.read_bytes()


def test_judge_writes_require_session_same_origin_and_json(judge: dict[str, str]) -> None:
    with TestClient(create_app(engine_mode="real")) as client:
        assert client.post(_JUDGE, json=judge).status_code == 403
        _ok(client.get("/api/meta"))
        foreign = {"Origin": "https://other.test"}
        assert client.post(_JUDGE, json=judge, headers=foreign).status_code == 403
        assert client.post(_JUDGE, data=judge).status_code == 415
        malformed = client.post(_JUDGE, content=b"{", headers={"Content-Type": "application/json"})
        assert malformed.status_code == 400
        oversized = client.post(_JUDGE, json={**judge, "login": "x" * 1_048_576})
        assert oversized.status_code == 413
        dto.ErrorResponse.model_validate(oversized.json())
        assert oversized.headers["Cache-Control"] == "no-store"
        invalid = client.post(_JUDGE, headers={"Cookie": "st_sid=invalid"}, json=judge)
        assert invalid.status_code == 409
        assert not _ok(client.get("/api/meta")).json()["is_judge"]
        _ok(client.post(_JUDGE, json=judge))
        assert client.delete(_JUDGE, headers=foreign).status_code == 403
        assert client.delete(_JUDGE, headers={"Content-Type": "text/plain"}).status_code == 415
        assert _ok(client.get("/api/meta")).json()["is_judge"]
        signed_out = _ok(client.delete(_JUDGE))
        assert signed_out.headers["Cache-Control"] == "no-store"
        assert not signed_out.json()["is_judge"]


def test_judge_failure_window_follows_fly_ip_across_sessions_and_successes(
    judge: dict[str, str], wall: FakeWall, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLY_PROXY_INGRESS", "true")
    monkeypatch.setenv("RATE_WINDOW_SECONDS", "15")
    app = create_app(runtime=build_runtime("real", now=wall.now))
    with TestClient(app, client=("172.19.0.2", 9000), base_url="https://testserver") as client:
        client.headers.update({"Fly-Client-IP": "192.0.2.1", "X-Forwarded-Proto": "https"})
        _ok(client.get("/api/meta"))
        wrong = {**judge, "login": ""}
        assert client.post(_JUDGE, json=wrong).status_code == 401
        _ok(client.post(_JUDGE, json=judge))
        _ok(client.delete(_JUDGE))
        wall.advance(timedelta(minutes=1))
        client.cookies.clear()
        _ok(client.get("/api/meta"))
        for _ in range(4):
            assert client.post(_JUDGE, json=wrong).status_code == 401
        client.headers["X-Forwarded-For"] = "192.0.2.2"
        for body in (wrong, judge):
            limited = client.post(_JUDGE, json=body)
            assert limited.status_code == 429
            assert limited.headers["Retry-After"] == "540"
            assert limited.headers["Cache-Control"] == "no-store"
        assert not _ok(client.get("/api/meta")).json()["is_judge"]
        other_ip = {"Fly-Client-IP": "2001:db8::2"}
        _ok(client.post(_JUDGE, json=judge, headers=other_ip))
        _ok(client.delete(_JUDGE, headers=other_ip))
        wall.advance(timedelta(seconds=539))
        assert client.post(_JUDGE, json=judge).status_code == 429
        wall.advance(timedelta(seconds=1))
        _ok(client.post(_JUDGE, json=judge))


@pytest.mark.parametrize("policy", [("live", "live"), ("replay", "live"), ("offline", "error")])
def test_judge_gate_records_anonymous_turns_without_spending(
    judge: dict[str, str],
    live_model: Callable[[int], list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    policy: tuple[str, str],
    tmp_path: Path,
) -> None:
    requests = live_model(5)
    mode, miss = policy
    monkeypatch.setenv("LLM_MODE", mode)
    monkeypatch.setenv("REPLAY_MISS", miss)
    monkeypatch.setenv("LLM_ENDPOINT", "direct")
    monkeypatch.setenv("OLLAMA_API_KEY", token_bytes(24).hex())
    with TestClient(create_app(engine_mode="real")) as client:
        status = _ok(client.get("/api/meta")).json()
        assert status["judge_sign_in_available"]
        assert not status["is_judge"]
        assert status["daily_budget_remaining_usd"] > 0
        assert (status["llm_mode"], status["replay_miss"]) == ("replay", "offline")
        assert not status["live_model_paused"]
        _ok(client.post("/api/events", json=_NOTE))
        turn = _ok(client.post("/api/chat/turn", json=_FREE_TEXT)).json()["second_thought"]
        assert any(call["mode"] == "offline" for call in turn["receipt"]["llm"])
        assert not requests
        with closing(sqlite3.connect(tmp_path / "global.db")) as db:
            assert db.execute("SELECT count(*) FROM budget_ledger").fetchone() == (0,)
        _ok(client.post(_JUDGE, json=judge))
        _ok(client.post("/api/events", json={**_NOTE, "text": "Another synthetic visitor note"}))
        assert len(requests) == 1


@pytest.mark.parametrize("public_demo", ["true", "false"])
def test_judge_replays_tour_and_settles_live_misses_with_all_caps_at_zero(
    judge: dict[str, str],
    wall: FakeWall,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    public_demo: str,
) -> None:
    monkeypatch.setenv("PUBLIC_DEMO", public_demo)
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0")
    monkeypatch.setenv("LLM_SESSION_CALLS", "0")
    monkeypatch.setenv("SESSION_LLM_BUDGET_USD", "0")
    monkeypatch.setenv("REPLAY_MISS", "error")
    requests: list[bytes] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request.content)
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"intent":"smalltalk"}'},
                "prompt_eval_count": 20,
                "eval_count": 5,
            },
        )

    monkeypatch.setattr(
        "httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(upstream)
    )
    with TestClient(create_app(runtime=build_runtime("real", now=wall.now))) as client:
        _ok(client.get("/api/meta"))
        sid = _sid(client)
        _ok(client.post(_JUDGE, json=judge))
        status = _ok(client.get("/api/meta")).json()
        assert status["is_judge"]
        assert not status["live_model_paused"]
        assert (status["llm_mode"], status["replay_miss"]) == ("replay", "live")
        t1 = next(turn.request for turn in load_scenarios().turns if turn.id == "T1")
        tour = _ok(client.post("/api/chat/turn", json=t1.model_dump(mode="json")))
        calls = tour.json()["second_thought"]["receipt"]["llm"]
        assert calls
        assert all(call["mode"] == "replay" for call in calls)
        assert not requests
        _ok(client.post("/api/session/reset"))
        assert _ok(client.get("/api/meta")).json()["is_judge"]
        turn = _ok(client.post("/api/chat/turn", json=_FREE_TEXT)).json()["second_thought"]
        assert turn["receipt"]["llm"][0]["mode"] == "live"
        assert requests
        with closing(sqlite3.connect(tmp_path / "global.db")) as db:
            rows = db.execute(
                "SELECT session_id, utc_day, reserved_usd, actual_usd FROM budget_ledger"
            ).fetchall()
            assert len(rows) == len(requests)
            for visitor, day, reserved, actual in rows:
                assert (visitor, day) == (sid, "2026-12-06")
                assert Decimal(reserved) > Decimal(actual) == Decimal("0.000012")


def test_judge_isolated_until_sign_out_or_expiry(
    judge: dict[str, str],
    live_model: Callable[[int], list[bytes]],
    wall: FakeWall,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = live_model(5)
    monkeypatch.setenv("SESSION_TTL_MINUTES", "1")
    runtime = build_runtime("real", now=wall.now)
    with TestClient(create_app(runtime=runtime)) as client:
        visitor = _ok(client.get("/api/meta"))
        anonymous = {"Cookie": f"st_sid={visitor.cookies[_COOKIE]}; is_judge=true"}
        client.cookies.clear()
        _ok(client.get("/api/meta"))
        signed_in = _ok(client.post(_JUDGE, json=judge))
        signed = {"Cookie": f"st_sid={signed_in.cookies[_COOKIE]}"}
        assert not _ok(client.get("/api/meta", headers=anonymous)).json()["is_judge"]
        _ok(client.post("/api/events", headers=anonymous, json=_NOTE))
        assert not requests
        _ok(client.post("/api/events", headers=signed, json=_NOTE))
        assert len(requests) == 1
        _ok(client.delete(_JUDGE))
        status = _ok(client.get("/api/meta")).json()
        assert not status["is_judge"]
        assert status["replay_miss"] == "offline"
        _ok(client.post("/api/events", json={**_NOTE, "text": "After sign-out"}))
        assert len(requests) == 1
        _ok(client.post(_JUDGE, json=judge))
        wall.advance(timedelta(minutes=1))
        runtime.reap_sessions()
        assert client.get("/api/meta").status_code == 409
        client.cookies.clear()
        assert not _ok(client.get("/api/meta")).json()["is_judge"]
        _ok(client.post("/api/events", json=_NOTE))
        assert len(requests) == 1


def test_judge_keeps_chat_and_write_rate_limits(
    judge: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WRITE_RATE_PER_SESSION", "2")
    monkeypatch.setenv("CHAT_RATE_PER_SESSION", "1")
    with TestClient(create_app(engine_mode="real")) as client:
        _ok(client.get("/api/meta"))
        _ok(client.post(_JUDGE, json=judge))
        _ok(client.post("/api/session/reset"))
        assert client.post("/api/session/reset").status_code == 429
        _ok(client.post("/api/chat/turn", json=_CHAT))
        assert client.post("/api/chat/turn", json=_CHAT).status_code == 429


@pytest.mark.parametrize(
    "policy",
    [
        ("JUDGE_LOGIN", "replay", "live", "1"),
        ("JUDGE_PASSWORD", "replay", "live", "1"),
        ("OLLAMA_API_KEY", "replay", "live", "1"),
        ("LLM_URL", "live", "live", "1"),
        ("JUDGE_LOGIN", "live", "offline", "1"),
        ("JUDGE_PASSWORD", "offline", "error", "1"),
        ("JUDGE_PASSWORD", "replay", "error", "1"),
        ("JUDGE_PASSWORD", "replay", "live", "0"),
    ],
)
@pytest.mark.usefixtures("judge")
def test_public_demo_without_judge_access_never_spends(
    live_model: Callable[[int], list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    policy: tuple[str, str, str, str],
) -> None:
    requests = live_model(5)
    missing, mode, miss, daily = policy
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("LLM_MODE", mode)
    monkeypatch.setenv("REPLAY_MISS", miss)
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", daily)
    monkeypatch.setenv("LLM_ENDPOINT", "direct")
    monkeypatch.setenv("OLLAMA_API_KEY", token_bytes(24).hex())
    monkeypatch.setenv(missing, "https://invalid.test" if missing == "LLM_URL" else "")
    with TestClient(create_app(engine_mode="real")) as client:
        ready = _ok(client.get("/readyz")).json()
        assert ready["daily_budget_remaining_usd"] == float(daily)
        assert ready["llm_mode"] == "replay"
        assert _ok(client.get("/healthz")).json()["llm_mode"] == "replay"
        sessions: set[str] = set()
        for _ in range(2):
            client.cookies.clear()
            initial = _ok(client.get("/api/meta")).json()
            sessions.add(_sid(client))
            _ok(client.post("/api/events", json=_NOTE))
            turn = _ok(client.post("/api/chat/turn", json=_FREE_TEXT)).json()["second_thought"]
            calls = turn["receipt"]["llm"]
            assert any(call["mode"] == "offline" for call in calls)
            assert all(call["mode"] != "live" for call in calls)
            for meta in (initial, _ok(client.get("/api/meta")).json()):
                assert not meta.get("judge_sign_in_available")
                assert (meta["llm_mode"], meta["replay_miss"]) == ("replay", "offline")
                assert not meta["live_model_paused"]
        assert len(sessions) == 2
        assert not requests
        with closing(sqlite3.connect(tmp_path / "global.db")) as db:
            assert db.execute("SELECT count(*) FROM budget_ledger").fetchone() == (0,)


def test_local_development_without_judge_password_preserves_budgeted_live_misses(
    judge: dict[str, str], live_model: Callable[[int], list[bytes]], monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = live_model(5)
    monkeypatch.setenv("PUBLIC_DEMO", "false")
    monkeypatch.setenv("LLM_MODE", "replay")
    monkeypatch.setenv("REPLAY_MISS", "live")
    monkeypatch.setenv("LLM_SESSION_CALLS", "1")
    monkeypatch.delenv("JUDGE_PASSWORD")
    with TestClient(create_app(engine_mode="real")) as client:
        assert client.post(_JUDGE, json=judge).status_code == 404
        _ok(client.post("/api/events", json=_NOTE))
        status = _ok(client.get("/api/meta")).json()
        assert "judge_sign_in_available" not in status
        assert "is_judge" not in status
        assert status["live_model_paused"]
        _ok(client.post("/api/events", json={**_NOTE, "text": "After pause"}))
        assert len(requests) == 1
