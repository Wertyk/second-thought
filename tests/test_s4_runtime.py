"""Exercise the S4 runtime through the seeded API and its external model boundary."""

import asyncio
import json
import socket
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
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
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.prompts import models
from second_thought.infrastructure.llm.recording import CASES, RecordCases
from second_thought.infrastructure.llm.replay import ReplayRecorder, export_recording, replay_key
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.interfaces.http.app import create_app

_HOST = "http://127.0.0.1:11434"
_MODEL = "deepseek-v4.1-flash:1017"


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
            "understand_turn@v1",
            "extract_claims@v1",
            "phrase_answer@v1",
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
    key = replay_key(_MODEL, f"{prompt}@v1", inputs.model_dump(mode="json"))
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
        assert [row["hash"] for row in rows if row["prompt"] == "judge_implicit@v1"] == [key]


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
        assert turn.receipt.llm[-1].prompt == "phrase_answer@v1"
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
