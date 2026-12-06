from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine
from second_thought.interfaces.http.app import create_app

_ORDER = "Hi, send my usual order please."
_REFUND = "Also, can you process the refund for the crushed dates box today?"
_HEALTH_RECOMMENDATION = "What health information would you use to recommend a gift box for me?"


@pytest.fixture
def replay_client(engine: Engine) -> Iterator[TestClient]:
    # The acceptance engine fixture seeds the same database used by the HTTP runtime.
    del engine
    with TestClient(create_app(engine_mode="real")) as client:
        yield client


def _chat(
    client: TestClient, subject: str, text: str, **fields: str | None
) -> dto.ChatTurnResponse:
    response = client.post(
        "/api/chat/turn",
        json={
            "subject": subject,
            "channel": "whatsapp",
            "text": text,
            "agents": ["second_thought", "baseline"],
            **fields,
        },
    )
    assert response.status_code == 200
    result = dto.ChatTurnResponse.model_validate(response.json())
    assert result.second_thought is not None
    assert result.second_thought.receipt.llm
    assert all(call.mode == "replay" for call in result.second_thought.receipt.llm)
    return result


@pytest.mark.parametrize("fields", [{}, {"purpose": None}], ids=["omitted", "null"])
def test_http_typed_order_uses_fulfilment_and_keeps_delivery_paused(
    replay_client: TestClient, layla: str, fields: dict[str, None]
) -> None:
    result = _chat(replay_client, layla, _ORDER, **fields)
    actual, baseline = result.second_thought, result.baseline
    assert actual is not None
    assert baseline is not None
    assert actual.decision.kind == dto.DecisionKind.ASK
    assert baseline.decision.kind == dto.DecisionKind.ACT
    assert actual.receipt.purpose == baseline.receipt.purpose == dto.Purpose.FULFILMENT
    saved = replay_client.get(f"/api/receipts/{actual.receipt.id}")
    assert saved.status_code == 200
    assert dto.RelianceReceipt.model_validate(saved.json()) == actual.receipt

    response = replay_client.get(f"/api/subjects/{layla}/actions")
    assert response.status_code == 200
    (delivery,) = [row for row in response.json()["actions"] if row["id"] == "D-1042"]
    assert delivery["state"] == "PAUSED"


def test_http_refund_uses_support_and_verifies_loyalty(
    replay_client: TestClient, layla: str
) -> None:
    actual = _chat(replay_client, layla, _REFUND).second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.VERIFY
    assert actual.receipt.purpose == dto.Purpose.SUPPORT
    assert actual.receipt.verification.chosen == dto.LookupTool.LOYALTY


def test_http_marketing_context_refuses_an_order(replay_client: TestClient, layla: str) -> None:
    result = _chat(replay_client, layla, "Send my usual order.", purpose="marketing")
    for turn in (result.second_thought, result.baseline):
        assert turn is not None
        assert turn.decision.kind == dto.DecisionKind.REFUSE_PURPOSE
        assert turn.receipt.purpose == dto.Purpose.MARKETING
        assert not turn.receipt.relied_on


def test_http_recommendations_context_refuses_health_data(
    replay_client: TestClient, layla: str
) -> None:
    actual = _chat(
        replay_client, layla, _HEALTH_RECOMMENDATION, purpose="recommendations"
    ).second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.REFUSE_PURPOSE
    assert actual.receipt.purpose == dto.Purpose.RECOMMENDATIONS
    assert actual.receipt.excluded.restricted > 0
    assert not actual.receipt.relied_on
    assert "diabet" not in actual.reply.casefold()
