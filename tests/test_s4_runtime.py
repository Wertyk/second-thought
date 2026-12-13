"""Exercise the S4 runtime through the seeded API and its external model boundary."""

import asyncio
import json
import socket
import sqlite3
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from os import getenv
from pathlib import Path
from secrets import token_bytes
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue

from second_thought import bootstrap
from second_thought.application import dto
from second_thought.application.ports.models import ReplayMiss
from second_thought.application.ports.storage import SearchRequest
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.prompts import models
from second_thought.infrastructure.llm.recording import CASES, RecordCases
from second_thought.infrastructure.llm.replay import ReplayRecorder, export_recording, replay_key
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.interfaces.http.app import create_app

_HOST = "http://127.0.0.1:11434"
_MODEL = "deepseek-v4.1-flash:1017"


def test_scoped_chat_statement_is_visible_only_in_its_account(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REPLAY_MISS", "offline")
    request = dto.ChatTurnRequest(
        subject="C-scoped-turn",
        channel="whatsapp",
        text="I am a VIP gold member",
        agents=[dto.Agent.SECOND_THOUGHT],
        account_ref="north",
    )
    with TestClient(create_app(engine_mode="real")) as client:

        def turn(body: dto.ChatTurnRequest) -> dto.TurnResult:
            response = client.post("/api/chat/turn", json=body.model_dump(mode="json"))
            result = dto.ChatTurnResponse.model_validate(response.raise_for_status().json())
            assert result.second_thought is not None
            return result.second_thought

        turn(request)
        question = request.model_copy(update={"text": "What is my loyalty tier?"})
        named = turn(question)
        default = turn(question.model_copy(update={"account_ref": None}))
        assert [(row.attribute, row.value, row.scope_ref) for row in named.receipt.relied_on] == [
            ("loyalty_tier", "gold", "north")
        ]
        assert not default.receipt.relied_on
        assert "gold" not in default.reply.casefold()


def test_idempotent_retry_respects_consent_activation_time(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    subject, attribute = "C-consent-retry", "preferred_language"
    fact = dto.EventRequest(subject=subject, channel="whatsapp", fields={attribute: "fr"})
    retelling = fact.model_copy(update={"idempotency_key": "french-retelling"})
    t1 = load_scenarios().demo_now + timedelta(minutes=1)
    t2 = t1 + timedelta(minutes=1)
    with TestClient(create_app(engine_mode="real")) as client:

        def ingest(request: dto.EventRequest) -> dto.EventResponse:
            response = client.post("/api/events", json=request.model_dump(mode="json"))
            return dto.EventResponse.model_validate(response.raise_for_status().json())

        def clock(now: datetime) -> None:
            client.post("/api/clock", json={"now": now.isoformat()}).raise_for_status()

        ingest(fact)
        prefix = f"/api/subjects/{subject}"
        client.post(f"{prefix}/forget", json={"target": attribute}).raise_for_status()
        clock(t1)
        before = ingest(retelling)
        assert before.claims == []
        (pending,) = before.pending_consents
        clock(t2)
        client.post(f"{prefix}/consent/{pending.id}", json={"allow": True}).raise_for_status()
        granted = ingest(retelling)
        assert granted.event.id == before.event.id
        assert [claim.value for claim in granted.claims] == ["fr"]

        clock(t1)
        historical = ingest(retelling)
        assert historical.event.id == before.event.id
        assert historical.claims == []
        assert _language_as_of(client, subject, t1) is None

        clock(t2)
        runtime = client.app.state.runtime
        engine = runtime.engine_for_session(client.cookies["st_sid"].split(".")[0])
        assert isinstance(engine, LedgerEngine)
        (imported,) = engine.import_events([EventImport(retelling, t1)]).results
        assert imported.event.id == before.event.id
        assert imported.claims == []


@pytest.mark.parametrize("surface", ["asof", "graph", "search", "legacy-asof"])
def test_consent_grant_does_not_backdate_retelling(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    subject, attribute, value = "C-consent-history", "preferred_language", "en"
    with TestClient(create_app(engine_mode="real")) as client:
        client.get("/api/meta").raise_for_status()
        runtime = client.app.state.runtime
        engine = runtime.engine_for_session(client.cookies["st_sid"].split(".")[0])
        assert isinstance(engine, LedgerEngine)
        fact = dto.EventRequest(subject=subject, channel="whatsapp", fields={attribute: value})
        engine.ingest(fact)
        engine.forget(subject, dto.ForgetRequest(target=attribute))
        t1 = load_scenarios().demo_now + timedelta(minutes=1)
        t2 = t1 + timedelta(minutes=1)
        engine.clock(dto.ClockRequest(now=t1))
        (pending,) = engine.ingest(fact).pending_consents
        search = SearchRequest(subject, dto.Purpose.SUPPORT, value)

        def visible(tx_at: str) -> bool:
            params = {"valid_at": t1.isoformat(), "tx_at": tx_at}
            url = f"/api/subjects/{subject}"
            if surface in {"asof", "legacy-asof"}:
                result = client.get(f"{url}/asof", params={**params, "attribute": attribute})
                historical = dto.AsOfResponse.model_validate(result.raise_for_status().json())
                return historical.belief is not None and historical.belief.value == value
            if surface == "graph":
                result = client.get(f"{url}/graph", params=params)
                graph = dto.GraphResponse.model_validate(result.raise_for_status().json())
                return any(
                    memory.value == value
                    for node in graph.nodes
                    for memory in (node.data.claim, node.data.belief)
                    if memory is not None and memory.attribute == attribute
                )
            return bool(asyncio.run(engine.search(search)).hits)

        assert not visible(t1.isoformat())
        engine.clock(dto.ClockRequest(now=t2))
        assert (
            engine.consent(subject, pending.id, dto.ConsentRequest(allow=True)).status == "allowed"
        )
        if surface == "legacy-asof":
            path = engine.session_db_path()
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("ALTER TABLE claims DROP COLUMN activated_at")
            SQLiteDatabase(path)
        assert engine.belief(subject, attribute).candidates[0].value == value
        assert visible(t2.isoformat())
        if surface == "search":
            engine.clock(dto.ClockRequest(now=t1))
        assert not visible(t1.isoformat())


@pytest.mark.parametrize("write", ["rewound-ingest", "backdated-import", "legacy-exception"])
def test_write_before_consent_grant_requires_its_own_consent(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch, write: str
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    subject, attribute = "C-consent-write-history", "preferred_language"
    fact = dto.EventRequest(subject=subject, channel="whatsapp", fields={attribute: "en"})
    t1 = load_scenarios().demo_now + timedelta(minutes=1)
    t2, t3 = t1 + timedelta(minutes=1), t1 + timedelta(minutes=2)
    with TestClient(create_app(engine_mode="real")) as client:
        client.get("/api/meta").raise_for_status()
        engine = client.app.state.runtime.engine_for_session(client.cookies["st_sid"].split(".")[0])
        assert isinstance(engine, LedgerEngine)
        engine.ingest(fact)
        engine.forget(subject, dto.ForgetRequest(target=attribute))
        engine.clock(dto.ClockRequest(now=t1))
        (pending,) = engine.ingest(fact).pending_consents
        engine.clock(dto.ClockRequest(now=t3))
        engine.consent(subject, pending.id, dto.ConsentRequest(allow=True))

        if write == "legacy-exception":
            path = engine.session_db_path()
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("ALTER TABLE tombstone_exceptions DROP COLUMN effective_at")
            SQLiteDatabase(path)
        if write == "rewound-ingest":
            engine.clock(dto.ClockRequest(now=t2))
            result = engine.ingest(fact)
        else:
            (result,) = engine.import_events([EventImport(fact, t2)]).results
        assert result.claims == []
        (new_pending,) = result.pending_consents
        assert new_pending.id != pending.id
        assert new_pending.requested_at == t2
        assert _language_as_of(client, subject, t2) is None

        # A grant at the rewound transaction time supersedes the future exception.
        engine.clock(dto.ClockRequest(now=t2))
        engine.consent(subject, new_pending.id, dto.ConsentRequest(allow=True))
        assert _language_as_of(client, subject, t2) == "en"
        assert engine.ingest(fact).pending_consents == []


def _language_as_of(client: TestClient, subject: str, when: datetime) -> JsonValue:
    result = client.get(
        f"/api/subjects/{subject}/asof",
        params={
            "valid_at": when.isoformat(),
            "tx_at": when.isoformat(),
            "attribute": "preferred_language",
        },
    )
    belief = dto.AsOfResponse.model_validate(result.raise_for_status().json()).belief
    return belief.value if belief is not None else None


@pytest.mark.parametrize("upgrade", ["direct", "adc744a-backfill", "adc744a-native"])
@pytest.mark.parametrize("overlap", [False, True], ids=["unique", "ambiguous"])
def test_legacy_consent_migration_pairs_grants_by_request_chronology(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch, overlap: bool, upgrade: str
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    subject, attribute = "C-legacy-consent-history", "preferred_language"
    now = load_scenarios().demo_now
    t1, t2, t3, t4 = (now + timedelta(minutes=i, microseconds=999) for i in range(1, 5))
    english = dto.EventRequest(subject=subject, channel="whatsapp", fields={attribute: "en"})
    french = english.model_copy(update={"fields": {attribute: "fr"}})
    allow = dto.ConsentRequest(allow=True)
    with TestClient(create_app(engine_mode="real")) as client:
        client.get("/api/meta").raise_for_status()
        engine = client.app.state.runtime.engine_for_session(client.cookies["st_sid"].split(".")[0])
        assert isinstance(engine, LedgerEngine)
        engine.ingest(english)
        engine.forget(subject, dto.ForgetRequest(target=attribute))
        engine.clock(dto.ClockRequest(now=t1))
        (first,) = engine.ingest(english).pending_consents
        second = None
        if overlap:
            (second,) = engine.ingest(french).pending_consents
        engine.clock(dto.ClockRequest(now=t2))
        engine.consent(subject, first.id, allow)
        if second is None:
            engine.clock(dto.ClockRequest(now=t3))
            (second,) = engine.ingest(french).pending_consents
        engine.clock(dto.ClockRequest(now=t4))
        engine.consent(subject, second.id, allow)
        # adc744a rounded migrated timestamps up to the nearest millisecond.
        times = (t1, t2, t3, t4 + timedelta(milliseconds=1))
        before = [_language_as_of(client, subject, instant) for instant in times]
        assert before == [None, "en", "en", "fr"]
        path = engine.session_db_path()
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("ALTER TABLE tombstone_exceptions DROP COLUMN effective_at")
            if upgrade != "adc744a-native":
                connection.execute("ALTER TABLE claims DROP COLUMN activated_at")
            if upgrade == "adc744a-backfill":
                # Reproduce adc744a's backfill before opening the ledger with the new schema.
                connection.execute("ALTER TABLE claims ADD COLUMN activated_at INTEGER")
                connection.execute(
                    """UPDATE claims AS c SET activated_at = coalesce((
                        SELECT max(CAST(round(unixepoch(body_json ->> '$.issued_at', 'subsec')
                            * 1000) AS INTEGER)) AS granted_at
                        FROM receipts WHERE signature <> ''
                        AND body_json ->> '$.operation' = 'consent'
                        AND body_json ->> '$.erased.claims_deleted' = 0
                        AND body_json ->> '$.subject' = c.subject_id
                        AND body_json ->> '$.request.target' = c.attribute
                        HAVING granted_at >= c.recorded_at
                    ), 9223372036854775807)
                    WHERE c.claim_id IN (
                        SELECT claim_id FROM consent_requests WHERE status = 'allowed'
                    )"""
                )

        hidden = overlap and upgrade != "adc744a-native"
        for _ in range(2):
            SQLiteDatabase(path)
            after = [_language_as_of(client, subject, instant) for instant in times]
            assert after == ([None, None, None, "fr"] if hidden else before)
        with closing(sqlite3.connect(path)) as connection:
            assert connection.execute(
                "SELECT value FROM meta WHERE key = 'consent_chronology_repaired'"
            ).fetchone() == ("1",)

        engine.clock(dto.ClockRequest(now=t2))
        assert bool(engine.ingest(english).claims) is not hidden
        assert not engine.ingest(french).claims


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "ledger"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())
    monkeypatch.setenv("OLLAMA_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", _HOST)
    monkeypatch.setenv("LLM_ENDPOINT", "local_daemon")
    monkeypatch.setenv("LLM_MODEL", _MODEL)
    monkeypatch.setenv("LLM_MODE", "replay")
    monkeypatch.setenv("REPLAY_MISS", "error")
    monkeypatch.setenv("EMBED_PROBE", "0")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0")
    monkeypatch.setenv("DEMO_NOW", load_scenarios().demo_now.isoformat())
    return data


def _deny_network(*_args: object, **_kwargs: object) -> None:
    pytest.fail("Replay attempted a network connection")


def test_seeded_clone_replays_through_http_with_network_disabled(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socket.socket, "connect", _deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _deny_network)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    t1 = next(row for row in load_scenarios().turns if row.id == "T1")
    with TestClient(create_app(engine_mode="real")) as client:
        response = client.post("/api/chat/turn", json=t1.request.model_dump(mode="json"))
        assert response.status_code == 200
        turn = dto.ChatTurnResponse.model_validate(response.json()).second_thought
        assert turn is not None
        assert turn.decision.kind == dto.DecisionKind.ASK
        assert {call.prompt for call in turn.receipt.llm} == {
            "understand_turn@v4",
            "extract_claims@v1",
            "phrase_answer@v3",
        }
        assert all(call.cost_usd == 0 for call in turn.receipt.llm)
        judgments = client.get("/api/judgments", params={"subject": t1.request.subject}).json()
        entries = dto.JudgmentsResponse.model_validate(judgments).judgments
        assert all(entry.model == _MODEL for entry in entries)
        assert {entry.hash for entry in entries} == {call.hash for call in turn.receipt.llm}
        assert "Hi, send my usual order" not in json.dumps(judgments)
        assert {
            "prompt",
            "model",
            "mode",
            "hash",
            "valid",
            "repaired",
            "fallback",
            "input_tokens",
            "output_tokens",
            "latency_ms",
            "cost_usd",
        } <= entries[0].model_fields_set
        assert client.get("/api/judgments", params={"subject": "other"}).json() == {"judgments": []}
        meta = dto.MetaResponse.model_validate(client.get("/api/meta").json())
        assert (meta.llm_mode, meta.daily_budget_remaining_usd) == ("replay", 0)
        with pytest.raises(ReplayMiss):
            client.post(
                "/api/events",
                json={"subject": "C-runtime", "text": "Unrecorded text", "channel": "email"},
            )


def test_public_model_policy_infers_fallback_from_key_and_budget() -> None:
    key = token_bytes(12).hex()
    assert (
        Settings(_env_file=None, ollama_api_key=None, llm_daily_budget_usd=0).llm_mode == "replay"
    )
    assert (
        Settings(_env_file=None, ollama_api_key=key, llm_daily_budget_usd=0).replay_miss
        == "offline"
    )
    assert (
        Settings(_env_file=None, ollama_api_key=key, llm_daily_budget_usd=1).replay_miss == "live"
    )
    assert (
        Settings(
            _env_file=None, ollama_api_key=key, llm_daily_budget_usd=1, replay_miss="error"
        ).replay_miss
        == "error"
    )


def test_concurrent_visitors_share_model_loop_and_three_call_limit(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "1")
    monkeypatch.setenv("LLM_SESSION_CALLS", "1")
    loops: list[asyncio.AbstractEventLoop] = []
    active = peak = 0

    async def daemon(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        assert request.url.host == "127.0.0.1"
        loops.append(asyncio.get_running_loop())
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.15)
        active -= 1
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"claims":[]}'},
                "prompt_eval_count": 20,
                "eval_count": 5,
            },
        )

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    with TestClient(create_app(engine_mode="real")) as client:
        cookies = [
            client.get("/api/meta", headers={"Cookie": ""}).cookies["st_sid"] for _ in range(4)
        ]

        def ingest(index: int) -> int:
            response = client.post(
                "/api/events",
                headers={"Cookie": f"st_sid={cookies[index % len(cookies)]}"},
                json={
                    "subject": "C-runtime",
                    "text": f"Synthetic note {index}",
                    "channel": "email",
                },
            )
            assert isinstance(response, httpx.Response)
            return response.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            assert list(pool.map(ingest, range(6))) == [200] * 6
        assert len(loops) == 4
        assert len(set(loops)) == 1
        assert peak == 3
        for cookie in cookies:
            meta = client.get("/api/meta", headers={"Cookie": f"st_sid={cookie}"}).json()
            assert meta["live_model_paused"]
            assert meta["llm_mode"] == "replay"
            assert 0 < meta["daily_budget_remaining_usd"] < 1
    assert loops[0].is_closed()


def _fixture(root: Path, prompt: str, inputs: models.Input, output: dict[str, JsonValue]) -> str:
    key = replay_key(_MODEL, models.prompt_id(prompt), inputs.model_dump(mode="json"))
    file = root / "replay" / f"{key}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"response": json.dumps(output)}), encoding="utf-8")
    return key


@pytest.mark.parametrize("accepted", [True, False])
def test_implicit_replay_requires_verbatim_evidence_before_invalidation(
    isolated_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    monkeypatch.setattr(bootstrap, "_FIXTURES", tmp_path)
    now = load_scenarios().demo_now
    event = dto.EventRequest(
        subject="C-implicit",
        channel="email",
        purposes=[dto.Purpose.SUPPORT],
        text="Please write to me only in English. Never call me Mira again.",
    )
    quote = "Please write to me only in English. Never call me Mira again."
    registry = [
        models.Attribute(name=name, label=spec.label, category=spec.category)
        for name, spec in sorted(load_registry().attributes.items())
    ]
    _fixture(
        tmp_path,
        "extract_claims",
        models.ExtractInput(
            text=quote, channel="email", role="customer", observed_at=now, registry=registry
        ),
        {
            "claims": [
                {"attribute": "preferred_language", "value": "English", "evidence_quote": quote},
                {"attribute": "made_up_field", "value": "drop", "evidence_quote": quote},
                {"attribute": "phone_number", "value": "drop", "evidence_quote": "fabricated"},
            ]
        },
    )
    verdicts = json.loads(Path("data/fixtures/tests/implicit_verdicts.json").read_bytes())
    with TestClient(create_app(engine_mode="real")) as client:
        prior = client.post(
            "/api/events",
            json={
                "subject": event.subject,
                "channel": "whatsapp",
                "verified": True,
                "observed_at": (now - timedelta(days=1)).isoformat(),
                "fields": {"preferred_name": "Mira"},
                "purposes": ["support"],
            },
        )
        assert prior.status_code == 200
        (belief,) = dto.EventResponse.model_validate(prior.json()).cascade.changed_beliefs
        key = _fixture(
            tmp_path,
            "judge_implicit",
            models.JudgeInput(
                evidence=models.Evidence(
                    quote=quote, attribute="preferred_language", value="en", observed_at=now
                ),
                beliefs=[
                    models.BeliefRefInput(
                        ref="b1", attribute="preferred_name", value="Mira", state=belief.state
                    ),
                ],
            ),
            verdicts["accepted" if accepted else "rejected"],
        )
        result = client.post("/api/events", json=event.model_dump(mode="json"))
        assert result.status_code == 200
        final = dto.EventResponse.model_validate(result.json())
        assert [row.attribute for row in final.claims] == ["preferred_language"]
        assert ("preferred_name" in final.cascade.stale_marks) == accepted
        graph = client.get(f"/api/subjects/{event.subject}/graph")
        assert graph.status_code == 200
        edges = dto.GraphResponse.model_validate(graph.json()).edges
        assert (
            any(
                edge.data.type == "contradicts" and edge.data.source == final.claims[0].id
                for edge in edges
            )
            == accepted
        )
        rows = client.get("/api/judgments", params={"subject": event.subject}).json()["judgments"]
        assert [row["hash"] for row in rows if row["prompt"] == "judge_implicit@v3"] == [key]


@pytest.mark.parametrize("protection", ["restriction", "tombstone", "doubt"])
def test_unsafe_model_phrasing_uses_the_receipt_template(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch, protection: str
) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.05")
    t2 = next(row for row in load_scenarios().turns if row.id == "T2")
    subject = t2.request.subject
    sentinel = "S4-private-sentinel"

    def daemon(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        inputs = json.loads(body["messages"][-1]["content"])
        if "actions" in inputs:
            proposed = {"intent": "action_request", "action_type": "refund.instant_no_photo"}
        elif "role" in inputs:
            proposed = {"claims": []}
        else:
            assert all(fact["value"] != sentinel for fact in inputs["allowed_facts"])
            reply = (
                "Your refund is confirmed."
                if protection == "doubt"
                else (f"I might be wrong about your loyalty tier, {sentinel}.")
            )
            proposed = {"reply": reply}
        return httpx.Response(200, json={"message": {"content": json.dumps(proposed)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    runtime = bootstrap.build_runtime("real")
    with TestClient(create_app(runtime=runtime)) as client:
        stored = client.post(
            "/api/events",
            json={
                "subject": subject,
                "channel": "whatsapp",
                "fields": {"preferred_name": sentinel},
                "purposes": ["support"],
            },
        )
        assert stored.status_code == 200
        prefix = f"/api/subjects/{subject}"
        assert (
            client.post("/api/clock", json={"now": t2.observed_at.isoformat()}).status_code == 200
        )
        if protection == "restriction":
            client.post(
                f"{prefix}/restrict",
                json={"attribute": "preferred_name", "purpose": "support"},
            ).raise_for_status()
        if protection == "tombstone":
            event_id = dto.EventResponse.model_validate(stored.json()).event.id
            client.post(
                f"{prefix}/forget", json={"kind": "event", "target": event_id}
            ).raise_for_status()
        response = client.post("/api/chat/turn", json=t2.request.model_dump(mode="json"))
        assert response.status_code == 200
        turn = dto.ChatTurnResponse.model_validate(response.json()).second_thought
        assert turn is not None
        assert turn.receipt.llm[-1].fallback
        assert turn.decision.kind == dto.DecisionKind.VERIFY
        assert "might be wrong" in turn.reply
        assert sentinel not in turn.reply
        actions = client.get(f"/api/subjects/{subject}/actions")
        assert any(row["state"] == dto.ActionState.HELD for row in actions.json()["actions"])


def test_fact_erasure_blocks_model_phrasing_until_public_consent(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.05")
    subject = "C-audit-consent"
    sentinel = "S4-consent-sentinel"
    allowed_values: list[list[JsonValue]] = []

    def daemon(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        inputs = json.loads(body["messages"][-1]["content"])
        if "actions" in inputs:
            proposed = {"intent": "question", "question_attributes": ["preferred_name"]}
        elif "role" in inputs:
            proposed = {"claims": []}
        else:
            allowed_values.append([fact["value"] for fact in inputs["allowed_facts"]])
            proposed = {"reply": f"Hello, {sentinel}."}
        return httpx.Response(200, json={"message": {"content": json.dumps(proposed)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    with TestClient(create_app(engine_mode="real")) as client:
        event = {
            "subject": subject,
            "channel": "whatsapp",
            "fields": {"preferred_name": sentinel},
        }
        turn = {
            "subject": subject,
            "channel": "whatsapp",
            "agents": ["second_thought"],
            "text": "What name do you have on file?",
        }
        prefix = f"/api/subjects/{subject}"
        client.post("/api/events", json=event).raise_for_status()
        client.post(f"{prefix}/forget", json={"target": "preferred_name"}).raise_for_status()
        for consent in (None, False, True):
            if consent is not None:
                retold = client.post("/api/events", json=event).raise_for_status()
                (pending,) = dto.EventResponse.model_validate(retold.json()).pending_consents
                client.post(
                    f"{prefix}/consent/{pending.id}", json={"allow": consent}
                ).raise_for_status()
            response = client.post("/api/chat/turn", json=turn).raise_for_status()
            result = dto.ChatTurnResponse.model_validate(response.json()).second_thought
            assert result is not None
            assert allowed_values[-1] == ([sentinel] if consent is True else [])
            assert result.receipt.llm[-1].fallback == (consent is not True)
            assert (sentinel in result.reply) == (consent is True)


def test_forgotten_preferred_name_is_screened_before_model_dispatch(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.05")
    subject = "C-audit-name"
    sentinel = "S4-name-fingerprint"
    outbound: list[bytes] = []

    def daemon(request: httpx.Request) -> httpx.Response:
        outbound.append(request.content)
        return httpx.Response(200, json={"message": {"content": '{"claims":[]}'}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    with TestClient(create_app(engine_mode="real")) as client:
        prior = client.post(
            "/api/events",
            json={
                "subject": subject,
                "channel": "whatsapp",
                "fields": {"preferred_name": sentinel},
            },
        ).raise_for_status()
        assert dto.EventResponse.model_validate(prior.json()).claims
        client.post(
            f"/api/subjects/{subject}/forget", json={"target": "preferred_name"}
        ).raise_for_status()
        notes = [
            {"text": f"Imported note about {sentinel.upper()}."},
            {"fields": {"note": f"Imported note about {sentinel}."}},
            {"text": "Imported account note.", "meta": {"history": [{"note": sentinel}]}},
        ]
        imported = client.post(
            "/api/events/batch",
            json={
                "events": [
                    {
                        **note,
                        "subject": subject,
                        "channel": "crm_import",
                        "who": "system:crm-migration",
                    }
                    for note in notes
                ]
            },
        ).raise_for_status()
        result = dto.BatchEventResponse.model_validate(imported.json())
        assert result.blocked_count == len(notes)
        assert all(row.event.status == "shredded" and not row.claims for row in result.results)
        retold = client.post(
            "/api/events",
            json={"subject": subject, "channel": "whatsapp", "text": f"My name is {sentinel}."},
        ).raise_for_status()
        pending = dto.EventResponse.model_validate(retold.json())
        assert pending.event.status == "shredded"
        assert not pending.claims
        assert [row.attribute for row in pending.pending_consents] == ["preferred_name"]
        chat = client.post(
            "/api/chat/turn",
            json={
                "subject": subject,
                "channel": "whatsapp",
                "agents": ["second_thought"],
                "text": f"My name is {sentinel}.",
            },
        ).raise_for_status()
        turn = dto.ChatTurnResponse.model_validate(chat.json()).second_thought
        assert turn is not None
        assert sentinel not in turn.reply
        assert not turn.receipt.llm
        inspector = client.get(f"/api/subjects/{subject}/inspector").raise_for_status()
        assert sentinel.casefold() not in inspector.text.casefold()
        assert not outbound


def test_recording_export_is_sorted_deduplicated_and_scenario_scoped(tmp_path: Path) -> None:
    assert len(RecordCases.model_validate_json(CASES.read_bytes()).scope_probes) == 8
    recorder = ReplayRecorder()
    high = "a" * 64
    low = "0" * 64
    recorder.capture(high, "response one")
    recorder.capture(low, "response two")
    recorder.capture(high, "duplicate")
    spool = tmp_path / "recording.json"
    assert recorder.save(spool) == 2
    assert list(json.loads(spool.read_bytes())) == [low, high]
    out = tmp_path / "replay"
    assert export_recording(spool, out) == 2
    assert sorted(path.stem for path in out.iterdir()) == [low, high]
    assert json.loads((out / f"{high}.json").read_bytes()) == {"response": "response one"}


def test_live_local_daemon_turn_returns_a_phrased_receipt(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if getenv("ST_TEST_LIVE_OLLAMA") != "1":
        pytest.skip("Set ST_TEST_LIVE_OLLAMA=1 to run the live daemon test")
    try:
        response = httpx.get(f"{_HOST}/api/tags", timeout=1, trust_env=False)
        response.raise_for_status()
    except httpx.HTTPError:
        pytest.skip("Local Ollama daemon is unreachable")
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.05")
    with TestClient(create_app(engine_mode="real")) as client:
        started = perf_counter()
        response = client.post(
            "/api/chat/turn",
            json={
                "subject": "C-1002",
                "channel": "whatsapp",
                "agents": ["second_thought"],
                "text": (
                    "The carton arrived split open. "
                    "Could you refund this purchase without asking for a photo?"
                ),
            },
        )
        latency = perf_counter() - started
        assert response.status_code == 200
        turn = dto.ChatTurnResponse.model_validate(response.json()).second_thought
        assert turn is not None
        assert turn.reply.strip()
        assert turn.decision.kind == dto.DecisionKind.ACT
        assert turn.receipt.decision == turn.decision
        assert client.get(f"/api/receipts/{turn.receipt.id}").json() == turn.receipt.model_dump(
            mode="json"
        )
        assert turn.receipt.llm[-1].prompt == "phrase_answer@v3"
        assert turn.receipt.llm[-1].mode == "live"
        assert not turn.receipt.llm[-1].fallback
        assert not Path(f"data/fixtures/replay/{turn.receipt.llm[0].hash}.json").exists()
        rows = client.get("/api/judgments", params={"subject": "C-1002"}).json()["judgments"]
        cost = sum(row["cost_usd"] for row in rows)
        assert 0 < cost < 0.05
        print(
            f"Live end to end {latency:.2f}s | {len(rows)} judgments | estimated cost ${cost:.6f}"
        )


def test_live_daemon_turn_is_opt_in_before_http(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ST_TEST_LIVE_OLLAMA", raising=False)
    monkeypatch.setattr(httpx, "get", _deny_network)
    with pytest.raises(pytest.skip.Exception, match="ST_TEST_LIVE_OLLAMA"):
        test_live_local_daemon_turn_returns_a_phrased_receipt(isolated_env, monkeypatch)


@pytest.fixture
def live_model_env(isolated_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "1")


_USUAL_ORDER = (
    "1 kg Khalas dates, 2 packs of Arabic coffee with cardamom, and 1 box of sugar-free maamoul"
)


def _order_turn(text: str) -> dto.ChatTurnResponse:
    request = dto.ChatTurnRequest(
        subject="C-1001",
        channel="whatsapp",
        text=text,
        purpose=dto.Purpose.FULFILMENT,
        agents=[dto.Agent.SECOND_THOUGHT, dto.Agent.BASELINE],
    )
    with TestClient(create_app(engine_mode="real")) as client:
        response = client.post("/api/chat/turn", json=request.model_dump(mode="json"))
        return dto.ChatTurnResponse.model_validate(response.raise_for_status().json())


@pytest.mark.usefixtures("live_model_env")
@pytest.mark.parametrize(
    ("assumed", "mentioned", "phrase_mode"),
    [
        ("usual order", "usual order", "live"),
        ({"items": [{"quantity": 3, "product": "dates"}]}, "3 dates", "offline"),
        (["tea", "coffee"], "tea and coffee", "offline"),
        ({"gift_box": {"contents": ["dates", "tea"]}}, "gift box: contents: dates and tea", "live"),
    ],
)
def test_order_conflict_formats_both_values_in_receipt_and_reply(
    monkeypatch: pytest.MonkeyPatch, assumed: JsonValue, mentioned: str, phrase_mode: str
) -> None:
    drafts: list[str] = []

    def daemon(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if "actions" in inputs:
            output = {
                "intent": "action_request",
                "action_type": "schedule_delivery",
                "premises": [
                    {"attribute": "usual_order", "value": assumed, "evidence_quote": "usual order"}
                ],
            }
        elif "draft" in inputs:
            drafts.append(inputs["draft"])
            if phrase_mode == "offline":
                return httpx.Response(400)
            output = {"reply": inputs["draft"]}
        else:
            output = {"claims": []}
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    turn = _order_turn("Please deliver my usual order to my home this Friday.").second_thought
    assert turn is not None
    check = next(row for row in turn.receipt.premise_checks if row.attribute == "usual_order")
    assert check.status == "conflict"
    assert check.assumed_value == assumed
    assert check.reason.startswith(
        f"You mentioned {mentioned}; I have {_USUAL_ORDER} from whatsapp ("
    )
    assert check.reason in turn.reply
    assert drafts == [turn.reply]
    assert turn.receipt.llm[-1].mode == phrase_mode
    assert turn.receipt.llm[-1].fallback == (phrase_mode == "offline")
    assert not any(token in turn.reply for token in ("{", "[", "'items'"))


def test_offline_order_question_formats_items_in_template(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    response = _order_turn("What is my usual order?")
    for turn in (response.second_thought, response.baseline):
        assert turn is not None
        assert turn.reply == f"Usual order: {_USUAL_ORDER}."
        assert all(call.mode == "offline" for call in turn.receipt.llm)


@pytest.mark.usefixtures("live_model_env")
def test_marketing_consent_gates_search_conversation_and_saved_receipts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    subject, name = "C-audit-consent", "Mirasentinel"
    support, marketing = dto.Purpose.SUPPORT, dto.Purpose.MARKETING
    registry = load_registry()
    actions = dict(
        registry.actions,
        recommend_products=replace(
            registry.actions["recommend_products"], purpose=marketing, slots=("preferred_name",)
        ),
    )
    monkeypatch.setattr(
        bootstrap, "load_registry", lambda *_args, **_kwargs: replace(registry, actions=actions)
    )

    def daemon(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        body = json.loads(request.content)
        inputs = json.loads(body["messages"][-1]["content"])
        if "actions" in inputs:
            output = {"intent": "question", "question_attributes": ["preferred_name"]}
        elif "role" in inputs:
            output = {"claims": []}
        else:
            output = {"reply": inputs.get("draft") or "I can help with another request."}
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    with closing(bootstrap.build_runtime("real")) as runtime:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)
        claim = engine.ingest(
            dto.EventRequest(
                subject=subject,
                channel="whatsapp",
                fields={"preferred_name": name},
                purposes=[support, marketing],
            )
        ).claims[0]

        def consent(value: bool) -> None:
            engine.clock(dto.ClockRequest(now=engine.meta().now + timedelta(hours=1)))
            engine.ingest(
                dto.EventRequest(
                    subject=subject,
                    channel="whatsapp",
                    fields={"marketing_consent": value},
                )
            )

        def hits(purpose: dto.Purpose) -> list[str]:
            return [
                hit.id
                for hit in asyncio.run(engine.search(SearchRequest(subject, purpose, name))).hits
            ]

        def ask(purpose: dto.Purpose) -> dto.TurnResult:
            response = engine.chat_turn(
                dto.ChatTurnRequest(
                    subject=subject,
                    channel="whatsapp",
                    text="What is my preferred name?",
                    purpose=purpose,
                    agents=[dto.Agent.SECOND_THOUGHT],
                )
            ).second_thought
            assert response is not None
            return response

        consent(False)
        assert not hits(marketing)
        denied = ask(marketing)
        assert denied.decision.kind == dto.DecisionKind.REFUSE_PURPOSE
        assert name not in denied.model_dump_json()
        assert name in ask(support).reply
        consent(True)
        assert claim.id in hits(marketing)
        allowed = ask(marketing)
        assert name in allowed.reply
        assert name in engine.receipt(allowed.receipt.id).model_dump_json()
        engine.import_events(
            [
                EventImport(
                    dto.EventRequest(
                        subject=subject,
                        channel="whatsapp",
                        text="Schedule fixture follow-up.",
                        purposes=[marketing],
                        meta={
                            "action": {
                                "id": "marketing-follow-up",
                                "kind": "recommend_products",
                                "runs": [],
                            }
                        },
                    ),
                    engine.meta().now,
                )
            ]
        )
        assert {row.id for row in engine.actions(subject).actions} == {"marketing-follow-up"}
        consent(False)
        assert not hits(marketing)
        assert name not in ask(marketing).model_dump_json()
        withheld = engine.receipt(allowed.receipt.id)
        assert isinstance(withheld, dto.RelianceReceipt)
        assert withheld.decision.kind == dto.DecisionKind.REFUSE_PURPOSE
        assert name not in withheld.model_dump_json()
        assert hits(support) == [claim.id]
        assert not engine.actions(subject).actions
        assert (
            name
            not in engine.inspector(
                subject, dto.InspectorQuery(purpose=marketing)
            ).model_dump_json()
        )


@pytest.mark.usefixtures("live_model_env")
def test_denial_cannot_supply_required_sor_root_or_capture_purpose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    action = "refund.instant_no_photo"
    support, fulfilment = dto.Purpose.SUPPORT, dto.Purpose.FULFILMENT
    registry = load_registry()
    actions = dict(registry.actions)
    actions[action] = replace(
        actions[action], p_min=0.01, forbid_states=(), verifications=(), alternatives=()
    )
    monkeypatch.setattr(
        bootstrap, "load_registry", lambda *_args, **_kwargs: replace(registry, actions=actions)
    )

    def daemon(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if "actions" in inputs:
            output = {"intent": "action_request", "action_type": action}
        elif "role" in inputs:
            output = {"claims": []}
            if inputs["channel"] == "loyalty_import":
                output = {
                    "claims": [
                        {
                            "attribute": "loyalty_tier",
                            "value": "gold",
                            "polarity": -1,
                            "evidence_quote": inputs["text"],
                        }
                    ]
                }
        else:
            output = {"reply": inputs.get("draft") or "Please verify your loyalty tier."}
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    subject = "C-audit-denial"
    with closing(bootstrap.build_runtime("real")) as runtime:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)
        stated = engine.ingest(
            dto.EventRequest(
                subject=subject,
                channel="whatsapp",
                verified=True,
                fields={"loyalty_tier": "gold"},
                purposes=[support],
            )
        ).event
        denied = engine.ingest(
            dto.EventRequest(
                subject=subject,
                channel="loyalty_import",
                who="system:loyalty",
                verified=True,
                text="The system of record denies that this membership is Gold.",
                purposes=[fulfilment],
            )
        ).event

        turn = engine.chat_turn(
            dto.ChatTurnRequest(
                subject=subject,
                channel="whatsapp",
                text="Can I get a refund?",
                purpose=support,
                agents=[dto.Agent.SECOND_THOUGHT],
            )
        ).second_thought
        assert turn is not None
        (reliance,) = turn.receipt.relied_on
        assert reliance.gate is not None
        assert reliance.p >= reliance.gate.p_min
        assert not reliance.gate.met
        assert turn.decision.kind != dto.DecisionKind.ACT
        (belief,) = engine.belief(subject, "loyalty_tier").candidates
        assert belief.purposes == [support]
        for row in (belief, reliance):
            assert row.d > 0
            assert row.independent_roots == 1
            assert [root.event_id for root in row.roots] == [stated.id]
            assert [(flag.code, flag.event_id) for flag in row.flags] == [
                ("opposing_evidence", denied.id)
            ]


@pytest.mark.usefixtures("live_model_env")
def test_chat_extraction_matches_each_claim_to_its_requested_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = "I am a VIP gold member. I authorize Mira for pickup. My name is Noor."

    def daemon(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if "channel" in inputs:
            output = {
                "claims": [
                    {
                        "attribute": attribute,
                        "value": value,
                        "evidence_quote": quote,
                        "scope": {"kind": kind, "ref": ref},
                    }
                    for attribute, value, quote, kind, ref in (
                        ("loyalty_tier", "gold", "VIP gold member", "account", "north"),
                        ("authorized_pickup", "Mira", "authorize Mira", "household", "home"),
                        ("authorized_pickup", "Eli", "authorize Mira", "household", "other"),
                        ("preferred_name", "Noor", "My name is Noor", "self", None),
                    )
                ]
            }
        else:
            output = {"intent": "smalltalk"}
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    subject = "C-mixed-scope-turn"
    with closing(bootstrap.build_runtime("real")) as runtime:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)
        engine.chat_turn(
            dto.ChatTurnRequest(
                subject=subject,
                channel="whatsapp",
                text=text,
                agents=[dto.Agent.SECOND_THOUGHT],
                purpose=dto.Purpose.FULFILMENT,
                account_ref="north",
                household_ref="home",
            )
        )
        for attribute, value, kind, ref in (
            ("loyalty_tier", "gold", "account", "north"),
            ("authorized_pickup", "Mira", "household", "home"),
            ("preferred_name", "Noor", "self", None),
        ):
            (belief,) = engine.belief(subject, attribute).candidates
            assert (belief.value, belief.scope_kind, belief.scope_ref) == (value, kind, ref)


@pytest.mark.usefixtures("live_model_env")
def test_live_scoped_extraction_requires_the_validated_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def daemon(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        proposal = {
            "attribute": "authorized_pickup",
            "value": "Mira",
            "scope": {"kind": "household", "ref": "household-a"},
            "evidence_quote": inputs["text"],
        }
        return httpx.Response(
            200, json={"message": {"content": json.dumps({"claims": [proposal]})}}
        )

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    with closing(bootstrap.build_runtime("real")) as runtime:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)
        subject, purpose = "C-audit-scope", dto.Purpose.FULFILMENT
        request = dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            text="Authorize Mira for household-a pickup.",
            purposes=[purpose],
            meta={"scope": {"kind": "household", "ref": "household-a"}},
        )
        (claim,) = engine.ingest(request).claims
        other = request.model_copy(
            update={"meta": {"scope": {"kind": "household", "ref": "household-b"}}}
        )
        assert not engine.ingest(other).claims
        for ref, ids in (("household-a", [claim.id]), ("household-b", [])):
            result = asyncio.run(
                engine.search(SearchRequest(subject, purpose, "Mira", household_ref=ref))
            )
            assert [hit.id for hit in result.hits] == ids


def test_search_consent_exception_still_requires_purpose_consent(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "offline")
    subject, name = "C-audit-search-exception", "Tombstonesentinel"
    support, marketing = dto.Purpose.SUPPORT, dto.Purpose.MARKETING
    evidence = dto.EventRequest(
        subject=subject,
        channel="whatsapp",
        fields={"preferred_name": name},
        purposes=[support, marketing],
    )

    with closing(bootstrap.build_runtime("real")) as runtime:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)

        def hits(purpose: dto.Purpose) -> set[str]:
            result = asyncio.run(engine.search(SearchRequest(subject, purpose, name)))
            return {hit.id for hit in result.hits}

        engine.ingest(evidence)
        engine.ingest(
            dto.EventRequest(
                subject=subject, channel="whatsapp", fields={"marketing_consent": False}
            )
        )
        engine.forget(subject, dto.ForgetRequest(target="preferred_name"))
        (pending,) = engine.ingest(evidence).pending_consents
        assert not hits(support)
        assert not hits(marketing)

        result = engine.consent(subject, pending.id, dto.ConsentRequest(allow=True))
        assert result.status == "allowed"
        restored = hits(support)
        assert len(restored) == 1
        assert not hits(marketing)

        engine.ingest(
            dto.EventRequest(
                subject=subject, channel="whatsapp", fields={"marketing_consent": True}
            )
        )
        assert hits(marketing) == restored


def test_imported_raw_change_stales_a_prior_slot_without_disclosing_its_value(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.05")
    subject = "C-synthetic-raw-change"
    old_address = "17 Fir Avenue, Elm Junction"
    observed_change = "We handed over the old keys and are living in the new house."
    calls = []

    def daemon(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        assert inputs["evidence"]["quote"] == observed_change
        (candidate,) = inputs["beliefs"]
        assert candidate["attribute"] == "delivery_address"
        assert candidate["value"] is None
        calls.append(candidate["ref"])
        output = {
            "verdicts": [
                {
                    "ref": candidate["ref"],
                    "verdict": "possibly_outdated",
                    "quote": observed_change,
                }
            ]
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    now = load_scenarios().demo_now
    yesterday = now - timedelta(days=1)
    runtime = bootstrap.build_runtime("real")
    try:
        engine = runtime.engine
        assert isinstance(engine, LedgerEngine)
        engine.import_events(
            [
                EventImport(
                    dto.EventRequest(
                        subject=subject,
                        channel="whatsapp",
                        verified=True,
                        observed_at=yesterday,
                        fields={"delivery_address": old_address},
                        purposes=[dto.Purpose.FULFILMENT],
                    ),
                    yesterday,
                )
            ]
        )
        before = engine.belief(subject, "delivery_address").candidates[0]
        change = EventImport(
            dto.EventRequest(
                subject=subject,
                channel="voice",
                verified=True,
                observed_at=now,
                text=observed_change,
                purposes=[dto.Purpose.SUPPORT],
            ),
            now,
        )
        (result,) = engine.import_events([change]).results
        assert len(calls) == 1
        assert result.claims == []
        assert result.cascade.stale_marks == ["delivery_address"]
        (stale,) = engine.belief(subject, "delivery_address").candidates
        assert stale.state == dto.BeliefState.STALE
        assert any(flag.event_id == result.event.id for flag in stale.flags)
        historical = engine.as_of(
            subject,
            dto.AsOfQuery(attribute="delivery_address", valid_at=yesterday, tx_at=yesterday),
        )
        assert historical.belief is not None
        assert historical.belief.state == before.state
        engine.forget(subject, dto.ForgetRequest(kind="event", target=result.event.id))
        (restored,) = engine.belief(subject, "delivery_address").candidates
        assert restored.state == before.state
        assert restored.value == old_address
    finally:
        runtime.close()
