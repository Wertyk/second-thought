"""Exercise registry action routing, gate decisions, and persisted receipts."""

import json
from base64 import b64encode
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_bytes

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import JsonValue

from second_thought.application import dto
from second_thought.bootstrap import build_eval_engine, build_runtime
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
        meta: dict[str, JsonValue] = {}
        if action == "release_order":
            request = request.model_copy(update={"household_ref": "north"})
            meta = {"scope": {"kind": "household", "ref": "north"}}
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
                meta=meta,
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


def _record_scoped_evidence(
    client: TestClient, action: str, kind: str, ref: str | None, value: str
) -> None:
    spec = load_registry().actions[action]
    (attribute,) = spec.slots
    refund = action == "issue_refund"
    client.post(
        "/api/events",
        json={
            "subject": _SUBJECT,
            "channel": "lookup_bank" if refund else "whatsapp",
            "who": "system:verify" if refund else "customer",
            "verified": True,
            "fields": {attribute: value},
            "meta": {"scope": {"kind": kind, "ref": ref}} if ref is not None else {},
            "purposes": [spec.purpose],
        },
    ).raise_for_status()


def _http_turn(client: TestClient, action: str, **refs: str | None) -> dto.TurnResult:
    body = {**_request(action).model_dump(mode="json", exclude_unset=True), **refs}
    result = client.post("/api/chat/turn", json=body)
    actual = dto.ChatTurnResponse.model_validate(result.raise_for_status().json())
    assert actual.second_thought is not None
    return actual.second_thought


@pytest.mark.parametrize(
    ("action", "kind", "ref"),
    [
        ("release_order", "household", "north"),
        ("issue_refund", "account", "north"),
        ("release_order", "household", None),
    ],
)
def test_http_action_uses_available_evidence_when_scope_is_omitted(
    local_model: None, action: str, kind: str, ref: str | None
) -> None:
    with TestClient(create_app(engine_mode="real")) as client:
        empty = _http_turn(client, action)
        assert empty.decision.reason_code != f"{kind}_scope_required"
        assert empty.decision.kind not in {dto.DecisionKind.ACT, dto.DecisionKind.ACT_DESPITE_DOUBT}
        assert not empty.receipt.relied_on

        if kind == "household" and ref is not None:
            _record_scoped_evidence(client, action, kind, None, "Unscoped evidence")
        value = "Morgan Example" if kind == "household" else "billing-credit-amber"
        _record_scoped_evidence(client, action, kind, ref, value)

        actual = _http_turn(client, action)
        assert actual.decision.kind == dto.DecisionKind.ACT
        (row,) = actual.receipt.relied_on
        assert (row.scope_kind, row.scope_ref, row.value) == (kind, ref, value)
        saved = client.get(f"/api/receipts/{actual.receipt.id}").raise_for_status().json()
        assert saved["relied_on"][0].get("scope_ref") == ref


def test_http_null_account_reference_selects_the_default_account(local_model: None) -> None:
    with TestClient(create_app(engine_mode="real")) as client:
        _record_scoped_evidence(client, "issue_refund", "account", None, "default-credit")
        _record_scoped_evidence(client, "issue_refund", "account", "north", "north-credit")
        prompt = _http_turn(client, "issue_refund")
        assert prompt.scope_options == [None, "north"]
        resolved = _http_turn(client, "issue_refund", account_ref=None)
        assert resolved.decision.kind == dto.DecisionKind.ACT
        (row,) = resolved.receipt.relied_on
        assert (row.scope_kind, row.scope_ref, row.value) == ("account", None, "default-credit")


def test_newer_north_destination_cannot_shield_south_refund(
    local_model: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEMO_NOW", "2026-12-06T09:00:00+03:00")

    def south_refund(*, add_north: bool) -> tuple[dto.ReliedOn, dto.Decision]:
        monkeypatch.setenv("DATA_DIR", str(tmp_path / ("with-north" if add_north else "south")))
        with TestClient(create_app(engine_mode="real")) as client:
            evidence = [
                ("south", "payment_method", "initial-method", "2026-12-01T09:00:00+03:00"),
                ("south", "refund_destination", "south-credit", "2026-12-01T09:00:00+03:00"),
            ]
            if add_north:
                evidence.append(
                    ("north", "refund_destination", "north-credit", "2026-12-05T09:00:00+03:00")
                )
            evidence.append(
                ("south", "payment_method", "updated-method", "2026-12-03T09:00:00+03:00")
            )
            for ref, attribute, value, observed_at in evidence:
                client.post(
                    "/api/events",
                    json={
                        "subject": _SUBJECT,
                        "channel": "lookup_bank",
                        "who": "system:verify",
                        "observed_at": observed_at,
                        "verified": True,
                        "fields": {attribute: value},
                        "meta": {"scope": {"kind": "account", "ref": ref}},
                        "purposes": ["payments"],
                    },
                ).raise_for_status()
            turn = _http_turn(client, "issue_refund", account_ref="south")
            (row,) = turn.receipt.relied_on
            assert (row.scope_kind, row.scope_ref, row.value) == (
                "account",
                "south",
                "south-credit",
            )
            return row, turn.decision

    control, control_decision = south_refund(add_north=False)
    assert control.state == dto.BeliefState.STALE
    assert control_decision.kind == dto.DecisionKind.ESCALATE
    extra, extra_decision = south_refund(add_north=True)
    assert (extra.state, extra.p, extra.gate) == (control.state, control.p, control.gate)
    assert extra_decision == control_decision


@pytest.mark.parametrize(
    ("action", "kind", "values", "question"),
    [
        (
            "release_order",
            "household",
            ("Morgan", "Lee"),
            "Which household is this for? I have pickup details for more than one.",
        ),
        (
            "issue_refund",
            "account",
            ("credit-a", "credit-b"),
            "Which account is this for? I have details for more than one.",
        ),
    ],
)
def test_http_action_uses_only_the_requested_scope(
    local_model: None, action: str, kind: str, values: tuple[str, str], question: str
) -> None:
    (attribute,) = load_registry().actions[action].slots
    with TestClient(create_app(engine_mode="real")) as client:
        for ref, value in zip(("north", "south"), values, strict=True):
            _record_scoped_evidence(client, action, kind, ref, value)

        unresolved = _http_turn(client, action)
        assert unresolved.decision.kind == dto.DecisionKind.ASK
        assert unresolved.reply == question
        assert unresolved.scope_options == ["north", "south"]
        assert unresolved.receipt.verification.chosen == "ask_customer"
        assert not unresolved.receipt.relied_on
        unmatched = _http_turn(client, action, **{f"{kind}_ref": "unknown"})
        assert unmatched.decision.kind not in {
            dto.DecisionKind.ACT,
            dto.DecisionKind.ACT_DESPITE_DOUBT,
        }
        assert not unmatched.receipt.relied_on
        assert client.get(f"/api/subjects/{_SUBJECT}/actions").raise_for_status().json() == {
            "actions": []
        }

        for ref, value in zip(("north", "south"), values, strict=True):
            matched = _http_turn(client, action, **{f"{kind}_ref": ref})
            assert matched.decision.kind == dto.DecisionKind.ACT
            (row,) = matched.receipt.relied_on
            assert (row.attribute, row.value) == (attribute, value)
            saved = client.get(f"/api/receipts/{matched.receipt.id}").raise_for_status().json()
            assert (saved_row := saved["relied_on"][0])["scope_kind"] == kind
            assert saved_row["scope_ref"] == ref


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


@pytest.mark.parametrize(
    ("kind", "attribute", "values"),
    [
        ("account", "payment_method", ("default-amber", "north-violet")),
        ("household", "authorized_pickup", ("Morgan Amber", "Lee Violet")),
    ],
)
def test_chat_retrieval_uses_requested_scope_in_reply_and_receipt(
    local_model: None,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    attribute: str,
    values: tuple[str, str],
) -> None:
    spec = load_registry().attributes[attribute]
    question = f"What is my {spec.label.lower()}?"
    purpose = "payments" if kind == "account" else "fulfilment"
    monkeypatch.setenv("LLM_MODE", "offline")
    with TestClient(create_app(engine_mode="real")) as client:
        for ref, value in zip((None, "north"), values, strict=True):
            client.post(
                "/api/events",
                json={
                    "subject": _SUBJECT,
                    "channel": "whatsapp",
                    "verified": True,
                    "fields": {attribute: value},
                    "meta": {"scope": {"kind": kind, "ref": ref}} if ref is not None else {},
                    "purposes": [purpose],
                },
            ).raise_for_status()

        for reference in ("north", "unknown"):
            response = client.post(
                "/api/chat/turn",
                json={
                    "subject": _SUBJECT,
                    "text": question,
                    "channel": "whatsapp",
                    "agents": ["second_thought", "baseline"],
                    "purpose": purpose,
                    f"{kind}_ref": reference,
                },
            )
            turns = dto.ChatTurnResponse.model_validate(response.raise_for_status().json())
            actual, baseline = turns.second_thought, turns.baseline
            assert actual is not None
            assert baseline is not None
            receipt = client.get(f"/api/receipts/{actual.receipt.id}").raise_for_status().json()
            assert receipt[f"{kind}_ref"] == reference
            assert values[0] not in actual.reply
            assert values[0] not in baseline.reply
            if reference == "north":
                assert values[1] in actual.reply
                (row,) = receipt["relied_on"]
                assert (row["scope_kind"], row["scope_ref"], row["value"]) == (
                    kind,
                    reference,
                    values[1],
                )
            else:
                assert not any(value in actual.reply or value in baseline.reply for value in values)
                assert not receipt["relied_on"]


def test_inspector_feedback_updates_only_the_selected_account(local_model: None) -> None:
    with TestClient(create_app(engine_mode="real")) as client:
        path = f"/api/subjects/{_SUBJECT}/beliefs/refund_destination"
        for ref, value in (("north", "amber"), ("south", "violet")):
            _record_scoped_evidence(client, "issue_refund", "account", ref, value)

        before = client.get(path).raise_for_status().json()["candidates"]
        north, south = (
            next(row for row in before if row["scope_ref"] == ref) for ref in ("north", "south")
        )
        for operation, value in (("confirm", "violet"), ("correct", "updated-violet")):
            response = client.post(
                f"{path}/{operation}", json={"belief_id": south["id"], "value": value}
            )
            updated = response.raise_for_status().json()["belief"]
            assert (updated["scope_kind"], updated["scope_ref"], updated["value"]) == (
                "account",
                "south",
                value,
            )
            candidates = client.get(path).raise_for_status().json()["candidates"]
            assert [row for row in candidates if row.get("scope_ref") == "north"] == [north]
            assert {row.get("scope_ref") for row in candidates} == {"north", "south"}
            assert updated in candidates
            south = updated


def test_chat_projection_fallback_uses_only_the_requested_account(tmp_path: Path) -> None:
    engine = build_eval_engine(
        tmp_path / "scoped-fallback.sqlite",
        datetime(2026, 12, 6, 9, tzinfo=UTC),
        [],
        load_registry(),
        policy="second-thought",
        fixture_id="scoped-fallback",
    )
    for ref, value in ((None, "default-amber"), ("north", "north-violet")):
        engine.ingest(
            dto.EventRequest(
                subject=_SUBJECT,
                channel="lookup_bank",
                verified=True,
                fields={"payment_method": value},
                purposes=[dto.Purpose.PAYMENTS],
                meta={"scope": {"kind": "account", "ref": ref}} if ref is not None else {},
            )
        )
    for ref in ("north", "unknown"):
        turn = engine.probe_turn(
            dto.ChatTurnRequest(
                subject=_SUBJECT,
                channel="whatsapp",
                text="What is my payment method?",
                agents=[dto.Agent.SECOND_THOUGHT],
                purpose=dto.Purpose.PAYMENTS,
                account_ref=ref,
            )
        ).second_thought
        assert turn is not None
        assert "default-amber" not in turn.reply
        assert ("north-violet" in turn.reply) == (ref == "north")
        assert turn.receipt.account_ref == ref
        assert [row.scope_ref for row in turn.receipt.relied_on] == (
            ["north"] if ref == "north" else []
        )
