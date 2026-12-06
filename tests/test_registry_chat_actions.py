"""Exercise registry action routing, gate decisions, and persisted receipts."""

import json
from base64 import b64encode
from pathlib import Path
from secrets import token_bytes

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue

from second_thought.application import dto
from second_thought.bootstrap import build_runtime
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.interfaces.http.app import create_app

_SUBJECT = "synthetic-registry-chat"
_ROUTES = {
    "apply_tier_benefit": (
        "Apply the member discount to this purchase.",
        {"loyalty_tier": "silver"},
    ),
    "bundle_substitution": (
        "Substitute the bundle based on my diet.",
        {"dietary_restriction": "vegan"},
    ),
    "issue_refund": (
        "Transfer the reimbursement to my verified destination.",
        {"refund_destination": "billing-credit-amber"},
    ),
    "quote_price": ("Quote the price in my saved currency.", {"currency": "EUR"}),
    "release_order": (
        "Release the order to the approved person.",
        {"authorized_pickup": "Morgan Example"},
    ),
    "reply_language": (
        "Use my preferred language when you reply.",
        {"preferred_language": "French"},
    ),
    "schedule_callback": (
        "Schedule a callback to my saved contact.",
        {"phone_number": "+1 202 555 0115", "timezone": "America/New_York"},
    ),
    "suggest_pickup": ("Suggest a pickup location for my order.", {"nearest_branch": "Pine Plaza"}),
}


@pytest.fixture
def local_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_ENDPOINT", "local_daemon")
    monkeypatch.setenv("LLM_DAILY_BUDGET_USD", "0.05")
    monkeypatch.setenv("EMBED_PROBE", "false")
    monkeypatch.setenv("OLLAMA_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    proposals = {text: action for action, (text, _) in _ROUTES.items()}

    def daemon(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/api/chat":
            return httpx.Response(404)
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        output: dict[str, JsonValue]
        if "actions" in inputs:
            action = proposals[inputs["text"]]
            assert action in {item["name"] for item in inputs["actions"]}
            output = {"intent": "action_request", "action_type": action}
        elif "role" in inputs:
            output = {"claims": []}
        else:
            output = {"reply": inputs["draft"]}
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))


def _request(action: str, purpose: dto.Purpose | None = None) -> dto.ChatTurnRequest:
    return dto.ChatTurnRequest(
        subject=_SUBJECT,
        channel="whatsapp",
        agents=[dto.Agent.SECOND_THOUGHT],
        text=_ROUTES[action][0],
        purpose=purpose,
    )


@pytest.mark.parametrize("action", _ROUTES)
def test_registry_actions_gate_and_store_the_exact_route(local_model: None, action: str) -> None:
    runtime = build_runtime("real")
    try:
        engine = runtime.engine
        assert engine is not None
        request = _request(action)
        waiting = engine.chat_turn(request).second_thought
        assert waiting is not None
        assert waiting.decision.action == action
        assert waiting.decision.kind in {dto.DecisionKind.ASK, dto.DecisionKind.ESCALATE}
        assert engine.receipt(waiting.receipt.id) == waiting.receipt
        assert engine.actions(_SUBJECT).actions == []

        purpose = dto.Purpose(load_registry().actions[action].purpose)
        channel, who = {
            "apply_tier_benefit": ("loyalty_import", "system:loyalty"),
            "issue_refund": ("lookup_bank", "system:verify"),
        }.get(action, ("whatsapp", "customer"))
        engine.ingest(
            dto.EventRequest(
                subject=_SUBJECT,
                channel=channel,
                who=who,
                verified=True,
                fields=_ROUTES[action][1],
                purposes=[purpose],
            )
        )
        turn = engine.chat_turn(request).second_thought
        assert turn is not None
        assert turn.decision.action == action
        assert turn.decision.kind == dto.DecisionKind.ACT
        assert turn.receipt.purpose == purpose
        assert {row.attribute for row in turn.receipt.relied_on} == set(_ROUTES[action][1])
        assert all(row.gate and row.gate.met for row in turn.receipt.relied_on)
        assert engine.receipt(turn.receipt.id) == turn.receipt
        (write,) = engine.actions(_SUBJECT).actions
        assert write.kind == action
        assert set(write.uses) == set(_ROUTES[action][1])
        assert write.state == dto.ActionState.EXECUTED
    finally:
        runtime.close()


def test_http_registry_action_refuses_wrong_purpose_and_persists_receipt(local_model: None) -> None:
    with TestClient(create_app(engine_mode="real")) as client:
        request = _request("quote_price", dto.Purpose.MARKETING)
        response = client.post("/api/chat/turn", json=request.model_dump(mode="json"))
        turn = dto.ChatTurnResponse.model_validate(
            response.raise_for_status().json()
        ).second_thought
        assert turn is not None
        assert turn.decision.kind == dto.DecisionKind.REFUSE_PURPOSE
        assert turn.decision.action == "quote_price"
        assert not turn.receipt.relied_on
        assert (
            client.get(f"/api/receipts/{turn.receipt.id}").raise_for_status().json()["id"]
            == turn.receipt.id
        )
        assert client.get(f"/api/subjects/{_SUBJECT}/actions").raise_for_status().json() == {
            "actions": []
        }


@pytest.mark.parametrize(
    ("action", "request_text"),
    [
        ("schedule_callback", "Please call the replacement number from my message."),
        ("release_order", "Lee has arrived. Please hand them the parcel."),
        ("issue_refund", "Please send the refund to the new account."),
    ],
)
def test_unresolved_target_cannot_reuse_old_verified_details(
    local_model: None,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    request_text: str,
) -> None:
    monkeypatch.setitem(_ROUTES, action, (request_text, _ROUTES[action][1]))

    # Let the external model choose the operation without providing the requested value.
    def daemon(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if "actions" in inputs:
            output = {"intent": "action_request", "action_type": action}
        elif "role" in inputs:
            output = {"claims": []}
        else:
            output = {"reply": inputs["draft"]}
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    monkeypatch.setattr("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(daemon))
    with TestClient(create_app(engine_mode="real")) as client:
        purpose = load_registry().actions[action].purpose
        channel = "lookup_bank" if action == "issue_refund" else "whatsapp"
        client.post(
            "/api/events",
            json={
                "subject": _SUBJECT,
                "channel": channel,
                "verified": True,
                "fields": _ROUTES[action][1],
                "purposes": [purpose],
            },
        ).raise_for_status()
        result = client.post("/api/chat/turn", json=_request(action).model_dump(mode="json"))
        turn = dto.ChatTurnResponse.model_validate(result.raise_for_status().json()).second_thought
        assert turn is not None
        assert turn.decision.action == action
        assert turn.decision.kind == dto.DecisionKind.ASK
        assert turn.receipt.verification.chosen == "ask_customer"
        assert client.get(f"/api/subjects/{_SUBJECT}/actions").raise_for_status().json() == {
            "actions": []
        }
