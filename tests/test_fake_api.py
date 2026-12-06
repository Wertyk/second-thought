import json
from base64 import b64decode
from collections.abc import AsyncIterator

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.interfaces.http.app import create_app

LAYLA = "/api/subjects/C-1001"
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("ENGINE", "fake")
    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("DEMO_NOW", "2026-12-06T09:00:00+03:00")
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def test_engine_mode_and_clock(client: httpx.AsyncClient) -> None:
    health = (await client.get("/healthz")).json()
    assert health["embedder"] == "fake"
    assert health["llm_mode"] == "fake"
    assert (await client.get("/readyz")).json() == {"ready": True, "engine": "fake"}
    meta = (await client.get("/api/meta")).json()
    assert meta["llm_mode"] == health["llm_mode"]
    assert meta["now"] == "2026-12-06T09:00:00+03:00"
    assert (await client.post("/api/clock", json={"advance_seconds": 900})).json() == {
        "now": "2026-12-06T09:15:00+03:00"
    }
    assert (await client.post("/api/clock", json={"now": "2026-11-20T09:00:00+03:00"})).json() == {
        "now": "2026-11-20T09:00:00+03:00"
    }
    assert (await client.post("/api/clock", json={})).status_code == 422
    assert (await client.post("/api/clock", json={"now": "2026-11-20T09:00:00"})).status_code == 422
    assert (await client.post("/api/session/reset")).json()["now"] == "2026-12-06T09:00:00+03:00"


async def test_unconfigured_mode_preserves_liveness_and_declares_unreadiness() -> None:
    transport = httpx.ASGITransport(app=create_app(engine_mode="unconfigured"))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/healthz")).status_code == 200
        ready = await client.get("/readyz")
        assert ready.status_code == 503
        assert ready.json() == {"ready": False, "engine": "unconfigured"}
        assert (await client.get("/api/meta")).status_code == 503


@pytest.mark.parametrize("purposes", [["support", "fulfilment"], ["fulfilment"]])
async def test_health_fixture_uses_canonical_attribute_and_capture_purposes(
    client: httpx.AsyncClient, purposes: list[str]
) -> None:
    attribute = "health_condition"
    allowed = list(load_registry().attributes[attribute].allowed_purposes)
    belief_url = f"{LAYLA}/beliefs/{attribute}"
    before = await client.get(belief_url)
    assert before.status_code == 200
    assert before.json()["candidates"][0]["purposes"] == allowed == ["support"]

    capture = await client.post(
        "/api/events",
        json={
            "subject": "C-1001",
            "channel": "whatsapp",
            "fields": {attribute: "synthetic-new-condition"},
            "purposes": purposes,
        },
    )
    assert capture.status_code == 200
    expected = [purpose for purpose in purposes if purpose in allowed]
    assert capture.json()["event"]["purposes"] == expected
    assert (await client.get(belief_url)).json()["candidates"][0]["purposes"] == expected

    turn = await client.post(
        "/api/chat/turn",
        json={
            "subject": "C-1001",
            "channel": "whatsapp",
            "text": "What health condition is on file?",
            "agents": ["second_thought"],
            "purpose": "fulfilment",
        },
    )
    assert turn.status_code == 200
    result = turn.json()["second_thought"]
    assert result["decision"]["kind"] == "REFUSE_PURPOSE"
    assert result["receipt"]["relied_on"] == []

    preview = await client.post(f"{LAYLA}/forget/preview", json={"target": attribute})
    assert preview.status_code == 200
    assert attribute in preview.json()["affected_attributes"]
    assert capture.json()["event"]["id"] in preview.json()["affected_events"]


@pytest.mark.parametrize(
    ("fields", "purpose", "second_thought", "baseline"),
    [
        ({}, "fulfilment", "ASK", "ACT"),
        ({"purpose": None}, "fulfilment", "ASK", "ACT"),
        ({"purpose": "marketing"}, "marketing", "REFUSE_PURPOSE", "REFUSE_PURPOSE"),
    ],
)
async def test_http_fake_turn_uses_registry_purpose_or_explicit_context(
    client: httpx.AsyncClient,
    fields: dict[str, str | None],
    purpose: str,
    second_thought: str,
    baseline: str,
) -> None:
    response = await client.post(
        "/api/chat/turn",
        json={
            "subject": "C-1001",
            "text": "Hi, send my usual order please.",
            "channel": "whatsapp",
            "agents": ["second_thought", "baseline"],
            **fields,
        },
    )
    assert response.status_code == 200
    result = response.json()
    for agent, kind in (("second_thought", second_thought), ("baseline", baseline)):
        assert result[agent]["decision"]["kind"] == kind
        assert result[agent]["receipt"]["purpose"] == purpose
        if kind == "REFUSE_PURPOSE":
            assert not result[agent]["receipt"]["relied_on"]


async def test_http_blocked_correction_reports_conflict_and_keeps_belief(
    client: httpx.AsyncClient,
) -> None:
    forgotten = await client.post(f"{LAYLA}/forget", json={"target": "health_condition"})
    assert forgotten.status_code == 200
    belief_url = f"{LAYLA}/beliefs/preferred_name"
    before = await client.get(belief_url)
    assert before.status_code == 200
    correction = await client.post(f"{belief_url}/correct", json={"value": "Synthetic metformin"})
    assert correction.status_code == 409
    assert correction.json() == {"detail": "Feedback was blocked by the current memory policy"}
    assert (await client.get(belief_url)).json() == before.json()


@pytest.mark.parametrize(
    ("turn_id", "action", "expected"),
    [
        ("T1", "schedule_delivery", {"second_thought": [False] * 4, "baseline": [False, True]}),
        ("T2", "refund.instant_no_photo", {"second_thought": [False], "baseline": [False]}),
        ("OT1", "refund.instant_no_photo", {"second_thought": [True], "baseline": [True]}),
    ],
)
async def test_http_fake_turn_reports_registry_gate_for_each_belief(
    client: httpx.AsyncClient, turn_id: str, action: str, expected: dict[str, list[bool]]
) -> None:
    turn = next(turn for turn in load_scenarios().turns if turn.id == turn_id)
    spec = load_registry().actions[action]
    response = await client.post("/api/chat/turn", json=turn.request.model_dump(mode="json"))
    assert response.status_code == 200
    result = response.json()
    for agent, verdicts in expected.items():
        relied_on = result[agent]["receipt"]["relied_on"]
        assert len(relied_on) == len(verdicts)
        for belief, met in zip(relied_on, verdicts, strict=True):
            assert belief["gate"] == {
                "action": action,
                "p_min": spec.p_min,
                "max_u": spec.max_u if spec.max_u < 1 else None,
                "forbidden_states": list(spec.forbid_states),
                "required_root_kinds": list(spec.require_root_kinds),
                "met": met,
            }
    if turn_id == "T2":
        baseline_belief = result["baseline"]["receipt"]["relied_on"][0]
        assert baseline_belief["p"] >= spec.p_min  # The root rule still fails.


async def test_http_fake_turn_and_judgments_report_synthetic_trace_mode(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/chat/turn",
        json={
            "subject": "C-1001",
            "channel": "whatsapp",
            "text": "What is my address?",
            "agents": ["second_thought"],
        },
    )
    assert response.status_code == 200
    calls = response.json()["second_thought"]["receipt"]["llm"]
    response = await client.get("/api/judgments", params={"subject": "C-1001"})
    assert response.status_code == 200
    judgments = response.json()["judgments"]
    assert [(row["hash"], row["mode"]) for row in calls] == [
        (row["hash"], row["mode"]) for row in judgments
    ]
    assert {row["mode"] for row in judgments} == {"synthetic"}


async def test_http_echo_and_cascade(client: httpx.AsyncClient) -> None:
    for text, expected in (("Please refund the dates.", "VERIFY"), ("Send my usual order.", "ASK")):
        result = await client.post(
            "/api/chat/turn",
            json={
                "subject": "C-1001",
                "text": text,
                "channel": "whatsapp",
                "agents": ["second_thought", "baseline"],
            },
        )
        assert result.status_code == 200, result.text
        turn = result.json()
        assert turn["second_thought"]["decision"]["kind"] == expected
        assert turn["baseline"]["decision"]["kind"] == "ACT"
        receipt = turn["second_thought"]["receipt"]
        assert (await client.get(f"/api/receipts/{receipt['id']}")).json() == receipt

    actions = (await client.get(f"{LAYLA}/actions")).json()["actions"]
    assert {row["id"]: row["state"] for row in actions} == {"D-1042": "PAUSED", "D-1043": "HELD"}
    assert (await client.post("/api/actions/D-1042/resume")).json()["state"] == "ACTIVE"
    assert (await client.post("/api/actions/D-1042/cancel")).json()["state"] == "CANCELLED"
    assert (await client.post("/api/actions/D-1042/resume")).status_code == 409
    params = {"valid_at": "2026-11-20T09:00:00+03:00", "tx_at": "2026-11-22T09:00:00+03:00"}
    graph = (await client.get(f"{LAYLA}/graph", params=params)).json()
    assert graph["valid_at"] == params["valid_at"]
    assert not any(row["data"]["state"] == "STALE" for row in graph["nodes"])
    asof = (await client.get(f"{LAYLA}/asof", params=params | {"attribute": "home_city"})).json()
    assert asof["belief"]["state"] == "KNOWN"
    assert asof["current"]["state"] == "CONTESTED"
    assert (
        len((await client.get("/api/judgments", params={"subject": "C-1001"})).json()["judgments"])
        == 8
    )


async def test_http_ingest_feedback_restriction_and_lookup(client: httpx.AsyncClient) -> None:
    event = {"channel": "email", "text": "Hi, it's Layla."}
    unassigned = (await client.post("/api/events", json=event)).json()["event"]
    assert unassigned["subject"] is None
    assert unassigned["status"] == "unassigned"
    batch = (
        await client.post(
            "/api/events/batch",
            json={
                "events": [
                    {
                        "subject": "C-1002",
                        "channel": "whatsapp",
                        "fields": {"usual_order": "Coffee"},
                    },
                    {
                        "subject": "C-1003",
                        "channel": "whatsapp",
                        "fields": {"usual_order": "Dates"},
                    },
                ]
            },
        )
    ).json()
    assert [row["claims"][0]["value"] for row in batch["results"]] == ["Coffee", "Dates"]

    attr = f"{LAYLA}/beliefs/delivery_address"
    assert (await client.get(attr)).json()["candidates"][0]["state"] == "STALE"
    assert (
        await client.post(f"{attr}/correct", json={"value": "Marina Gate 1, Dubai Marina"})
    ).status_code == 200
    assert (await client.post(f"{attr}/confirm")).json()["belief"]["state"] == "KNOWN"
    assert (await client.get(attr)).json()["candidates"][1]["state"] == "SUPERSEDED"

    marketing = {"purpose": "marketing"}
    restriction = await client.post(
        f"{LAYLA}/restrict", json=marketing | {"attribute": "delivery_address"}
    )
    rid = restriction.json()["restriction"]["id"]
    groups = (await client.get(f"{LAYLA}/inspector", params=marketing)).json()["groups"]
    assert "delivery_address" not in {
        row["attribute"] for group in groups.values() for row in group
    }
    assert (await client.delete(f"{LAYLA}/restrict/{rid}")).json()["active"] is False
    groups = (await client.get(f"{LAYLA}/inspector", params=marketing)).json()["groups"]
    assert "delivery_address" in {row["attribute"] for group in groups.values() for row in group}

    record = next(
        row
        for row in (await client.get("/api/sor")).json()["records"]
        if row["tool"] == "lookup_loyalty" and row["subject"] == "C-1001"
    )
    body = {"subject": "C-1001"}
    assert (await client.post("/api/sor", json=record | {"timeout": True})).status_code == 200
    assert (await client.post("/api/verify/lookup_loyalty", json=body)).json()[
        "status"
    ] == "timeout"
    assert (await client.post("/api/sor", json=record)).status_code == 200
    assert (await client.post("/api/verify/lookup_loyalty", json=body)).json()["belief"][
        "value"
    ] == "Silver"
    calibration = (await client.get("/api/calibration")).json()
    assert calibration["synthetic"] is True
    assert [series["source"] for series in calibration["series"]] == ["session", "session"]
    assert all(series["run_id"] is None for series in calibration["series"])
    assert len((await client.get("/api/eval/results")).json()["suites"]) == 4


async def test_http_forget_signature_and_consent(client: httpx.AsyncClient) -> None:
    body = {"target": "health_condition", "restrict_purpose": "recommendations"}
    preview = (await client.post(f"{LAYLA}/forget/preview", json=body)).json()
    result = await client.post(f"{LAYLA}/forget", json=body)
    assert result.status_code == 200, result.text
    receipt = result.json()["receipt"]
    assert receipt["erased"] == preview["counts"]
    assert (await client.get(f"/api/receipts/{receipt['id']}")).json() == receipt
    key = (await client.get("/.well-known/second-thought-signing-key")).json()
    assert key == (await client.get("/api/meta")).json()["signing_key"]
    assert key == receipt["signer"]

    payload = {field: value for field, value in receipt.items() if field != "signature"}
    public_key = Ed25519PublicKey.from_public_bytes(b64decode(key["public_key"]))
    public_key.verify(
        b64decode(receipt["signature"]),
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(),
    )
    assert (await client.post("/api/receipts/verify", json={"receipt": receipt})).json()["valid"]
    altered = receipt | {"erased": receipt["erased"] | {"claims_deleted": 5}}
    assert (await client.post("/api/receipts/verify", json={"receipt": altered})).json()[
        "valid"
    ] is False

    probed = await client.post(
        "/api/leak-probe", json={"subject": "C-1001", "receipt_id": receipt["id"]}
    )
    assert probed.json() == receipt["leak_probe"]
    retelling = await client.post(
        "/api/events",
        json={
            "subject": "C-1001",
            "channel": "whatsapp",
            "verified": True,
            "fields": {"health_condition": "synthetic-retelling"},
        },
    )
    assert retelling.json()["blocked_count"] == 1
    pending = (await client.get(f"{LAYLA}/inspector")).json()["pending_consents"][0]
    consent = await client.post(f"{LAYLA}/consent/{pending['id']}", json={"allow": True})
    assert consent.json()["status"] == "allowed"
    assert (await client.get(f"{LAYLA}/beliefs/health_condition")).json()["candidates"][0][
        "value"
    ] == ("synthetic-retelling")


async def test_api_keeps_unknown_resources_separate(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/subjects/C-9999/inspector")).status_code == 404
    assert (await client.get("/api/subjects/C-1003/beliefs/health_condition")).status_code == 404
    assert (await client.post("/api/events", json={"channel": "whatsapp"})).status_code == 422
