"""Regression coverage for turn staging, scoped answers, and privacy receipts."""

import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from second_thought.application import dto
from second_thought.application.ports.models import ReplayMiss
from second_thought.application.use_cases.engine import Engine
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import Runtime, build_runtime
from second_thought.infrastructure.llm.replay import ReplayEntry, ReplayFixtures
from second_thought.infrastructure.registry.scenarios import ScenarioSet
from second_thought.interfaces.http.app import create_app

pytestmark = pytest.mark.skipif("not real_engine", reason="requires the real ledger")


@contextmanager
def _seeded(scenarios: ScenarioSet) -> Generator[tuple[LedgerEngine, Runtime]]:
    runtime = build_runtime("real")
    try:
        assert isinstance(runtime.engine, LedgerEngine)
        runtime.engine.import_events(scenarios.imports)
        yield runtime.engine, runtime
    finally:
        runtime.close()


def _message(subject: str, text: str, purpose: dto.Purpose | None = None) -> dto.ChatTurnRequest:
    return dto.ChatTurnRequest(
        subject=subject,
        channel="whatsapp",
        text=text,
        agents=[dto.Agent.SECOND_THOUGHT],
        purpose=purpose,
    )


def _answer(engine: Engine, subject: str, text: str) -> dto.TurnResult:
    result = engine.chat_turn(_message(subject, text)).second_thought
    assert result is not None
    return result


def _pending_id(path: Path, subject: str) -> str:
    with closing(sqlite3.connect(path)) as conn:
        (row,) = conn.execute(
            "SELECT event_id FROM events WHERE subject_id = ? AND status = 'pending_extraction'",
            (subject,),
        ).fetchall()
    return str(row[0])


@pytest.mark.parametrize("llm_mode", ["offline", "replay"])
@pytest.mark.parametrize(
    "text",
    [
        "Please do not refund the grinder.",
        "Cancel my refund request for the grinder.",
        "What is your refund policy?",
        "Can you explain how I can get a refund?",
        "Please send the form for the refund.",
    ],
)
def test_non_authorizing_refund_turn_keeps_action_history(
    scenarios: ScenarioSet,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    llm_mode: str,
    text: str,
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_MODE", llm_mode)
    monkeypatch.setenv("REPLAY_MISS", "offline")
    subject = next(turn.request.subject for turn in scenarios.turns if turn.id == "OT1")
    with _seeded(scenarios) as (ledger, runtime), TestClient(create_app(runtime=runtime)) as client:
        before = {agent: ledger.actions(subject, agent=agent) for agent in dto.Agent}
        request = _message(subject, text).model_copy(update={"agents": list(dto.Agent)})
        response = client.post("/api/chat/turn", json=request.model_dump(mode="json"))
        assert response.status_code == 200
        result = dto.ChatTurnResponse.model_validate(response.json()).second_thought
        assert result is not None
        assert {agent: ledger.actions(subject, agent=agent) for agent in dto.Agent} == before
        assert result.decision.action is None
        if llm_mode == "replay":
            assert any(call.fallback for call in result.receipt.llm)


def test_understanding_failure_leaves_pending_turn_for_retry(
    engine: Engine, scenarios: ScenarioSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = cast("LedgerEngine", engine)
    seed = next(turn for turn in scenarios.turns if turn.id == "OT1")
    ledger.clock(dto.ClockRequest(now=seed.observed_at))
    subject = seed.request.subject
    with monkeypatch.context() as missing:
        missing.setattr(ReplayFixtures, "get", lambda self, key: None)
        with pytest.raises(ReplayMiss):
            ledger.chat_turn(seed.request)
        pending = _pending_id(ledger.session_db_path(), subject)
        assert not ledger.actions(subject).actions

    result = ledger.chat_turn(seed.request).second_thought
    assert result is not None
    (action,) = ledger.actions(subject).actions
    assert action.cause_event_id == pending
    assert ledger.receipt(result.receipt.id) == result.receipt


def test_phrasing_failure_rolls_back_action_and_retries_same_turn(
    engine: Engine, scenarios: ScenarioSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = cast("LedgerEngine", engine)
    seed = next(turn for turn in scenarios.turns if turn.id == "OT1")
    ledger.clock(dto.ClockRequest(now=seed.observed_at))
    request = seed.request.model_copy(update={"agents": [dto.Agent.SECOND_THOUGHT]})
    get = ReplayFixtures.get

    def reject_phrase(fixtures: ReplayFixtures, key: str) -> ReplayEntry | None:
        entry = get(fixtures, key)
        if entry and "issued your instant refund" in entry.response:
            return None
        return entry

    with monkeypatch.context() as missing:
        missing.setattr(ReplayFixtures, "get", reject_phrase)
        with pytest.raises(ReplayMiss):
            ledger.chat_turn(request)
        assert not ledger.actions(request.subject).actions
        pending = _pending_id(ledger.session_db_path(), request.subject)

    result = ledger.chat_turn(request).second_thought
    assert result is not None
    (action,) = ledger.actions(request.subject).actions
    assert action.state == dto.ActionState.EXECUTED
    assert action.cause_event_id == pending
    assert ledger.receipt(result.receipt.id) == result.receipt
    assert result.receipt.llm[-1].prompt == "phrase_answer@v1"
    with closing(sqlite3.connect(ledger.session_db_path())) as conn:
        assert conn.execute(
            "SELECT count(*) FROM decisions WHERE turn_event_id = ?", (pending,)
        ).fetchone() == (1,)


def test_forgetting_turn_preserves_unrelated_understanding_judgment(
    engine: Engine, layla: str, scenarios: ScenarioSet
) -> None:
    ledger = cast("LedgerEngine", engine)
    for name in ("T1", "T2"):
        seed = next(turn for turn in scenarios.turns if turn.id == name)
        ledger.clock(dto.ClockRequest(now=seed.observed_at))
        ledger.chat_turn(seed.request)
    first, second = [
        row.id for row in ledger.judgments(layla).judgments if row.prompt == "understand_turn@v1"
    ]
    event = next(
        event
        for event in ledger.inspector(layla, dto.InspectorQuery()).events
        if event.text == next(turn.request.text for turn in scenarios.turns if turn.id == "T1")
    )
    ledger.forget(layla, dto.ForgetRequest(kind="event", target=event.id))
    remaining = {row.id for row in ledger.judgments(layla).judgments}
    assert first not in remaining
    assert second in remaining


def test_eid_turn_and_probe_retrieve_same_purpose_scoped_evidence(
    scenarios: ScenarioSet, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, layla: str
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REPLAY_MISS", "offline")
    with _seeded(scenarios) as (ledger, _):
        for subject, value, purpose, verified in (
            (layla, "Eid coffee", dto.Purpose.RECOMMENDATIONS, False),
            (layla, "fountain pens", dto.Purpose.RECOMMENDATIONS, True),
            (layla, "marketing-only Eid tea", dto.Purpose.MARKETING, True),
            ("C-other", "other customer's Eid chocolate", dto.Purpose.RECOMMENDATIONS, True),
        ):
            ledger.ingest(
                dto.EventRequest(
                    subject=subject,
                    channel="crm_import" if verified else "whatsapp",
                    who="system:crm" if verified else "customer",
                    verified=verified,
                    fields={"product_preference": value},
                    purposes=[purpose],
                )
            )
        candidates = ledger.belief(layla, "product_preference").candidates
        first_eligible = next(
            row for row in candidates if dto.Purpose.RECOMMENDATIONS in row.purposes
        )
        assert first_eligible.value == "fountain pens"
        request = _message(layla, "Suggest an Eid gift box for her.", dto.Purpose.RECOMMENDATIONS)
        before = ledger.inspector(layla, dto.InspectorQuery()).events
        probe = ledger.probe_turn(request).second_thought
        assert probe is not None
        assert ledger.inspector(layla, dto.InspectorQuery()).events == before
        assert not ledger.judgments(layla).judgments
        actual = ledger.chat_turn(request).second_thought
        assert actual is not None
        assert actual.reply == probe.reply
        assert actual.receipt.relied_on == probe.receipt.relied_on
        assert {row.value for row in actual.receipt.relied_on} == {"Eid coffee"}
        assert "Eid coffee" in actual.reply


def test_free_text_phone_erasure_uses_the_existing_preview(engine: Engine, layla: str) -> None:
    answer = _answer(engine, layla, "Please forget my phone number.")
    preview = answer.forget_preview
    assert preview is not None
    assert preview.request == dto.ForgetRequest(target="phone_number")
    assert preview == engine.forget_preview(layla, preview.request)
    assert _answer(engine, layla, "Please forget that.").decision.kind == dto.DecisionKind.ASK


def test_free_text_purpose_restriction_updates_privacy_policy(engine: Engine, layla: str) -> None:
    answer = _answer(engine, layla, "Please don't use my preferred name for marketing.")
    assert answer.decision.kind == dto.DecisionKind.ACT
    (restriction,) = engine.inspector(layla, dto.InspectorQuery()).restrictions
    assert restriction.attribute == "preferred_name"
    assert restriction.purpose == dto.Purpose.MARKETING


def test_free_text_consent_completes_pending_request(engine: Engine, layla: str) -> None:
    ledger = cast("LedgerEngine", engine)
    ledger.forget(layla, dto.ForgetRequest(target="preferred_name"))
    now = ledger.meta().now
    result = ledger.import_events(
        [
            EventImport(
                dto.EventRequest(subject=layla, channel="whatsapp", text="My name is Layla."),
                now,
            )
        ]
    )
    assert len(result.results[0].pending_consents) == 1
    answer = _answer(ledger, layla, "Yes, you can remember it.")
    assert answer.decision.kind == dto.DecisionKind.ACT
    assert not ledger.inspector(layla, dto.InspectorQuery()).pending_consents
    assert ledger.belief(layla, "preferred_name").candidates[0].value == "Layla"


def test_model_future_interval_ramps_like_trusted_import(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = cast("LedgerEngine", engine)
    now = ledger.meta().now
    start = datetime(2027, 1, 1, tzinfo=now.tzinfo)
    end = datetime(2027, 2, 1, tzinfo=now.tzinfo)
    text = "I'm moving to Muscat next month."
    event = dto.EventRequest(
        subject="C-model-time", channel="whatsapp", text=text, idempotency_key="fuzzy-time"
    )
    ledger.import_events(
        [
            EventImport(
                dto.EventRequest(
                    subject=subject,
                    channel="crm_import",
                    verified=True,
                    fields={"home_city": "Doha"},
                ),
                now - timedelta(days=1),
            )
            for subject in ("C-model-time", "C-trusted-time")
        ]
    )
    with pytest.raises(ReplayMiss) as missing:
        ledger.ingest(event)
    key, get = missing.value.key, ReplayFixtures.get
    proposal = ReplayEntry(
        response='{"claims":[{"attribute":"home_city","value":"Muscat",'
        '"basis":"intent","evidence_quote":"Muscat next month"}]}'
    )
    monkeypatch.setattr(
        ReplayFixtures, "get", lambda self, digest: proposal if digest == key else get(self, digest)
    )
    ledger.ingest(event)
    ledger.import_events(
        [
            EventImport(
                event.model_copy(
                    update={
                        "subject": "C-trusted-time",
                        "idempotency_key": None,
                        "meta": {
                            "announced_change": {
                                "attribute": "home_city",
                                "value": "Muscat",
                                "valid_from": start.isoformat(),
                                "valid_from_hi": end.isoformat(),
                            }
                        },
                    }
                ),
                now,
            )
        ]
    )

    confidence = []
    for when in (now, start + (end - start) / 2, end):
        query = dto.AsOfQuery(attribute="home_city", valid_at=when, tx_at=now)
        model = ledger.as_of("C-model-time", query).belief
        trusted = ledger.as_of("C-trusted-time", query).belief
        assert model is not None
        assert trusted is not None
        assert model.value == trusted.value == "Doha"
        assert (model.b, model.u, model.p) == pytest.approx((trusted.b, trusted.u, trusted.p))
        confidence.append(model.p)
    assert confidence[0] > confidence[1] > confidence[2]


def test_subject_erasure_signs_receipt_and_allows_leak_judge_retry(
    engine: Engine, layla: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = cast("LedgerEngine", engine)
    ledger.forget(layla, dto.ForgetRequest(target="preferred_name"))
    named_probe = ledger.probe_turn(
        _message(layla, "Does Layla have any medical conditions?", dto.Purpose.SUPPORT)
    ).second_thought
    assert named_probe is not None
    assert named_probe.decision.reason_code == "privacy_quarantine"
    get = ReplayFixtures.get

    def miss_post_erasure_judge(fixtures: ReplayFixtures, key: str) -> ReplayEntry | None:
        entry = get(fixtures, key)
        if entry is not None and '"reveals"' in entry.response:
            with closing(sqlite3.connect(ledger.session_db_path())) as conn:
                status = conn.execute("SELECT status FROM events WHERE event_id = 'E04'").fetchone()
            if status == ("shredded",):
                return None
        return entry

    with monkeypatch.context() as missing:
        missing.setattr(ReplayFixtures, "get", miss_post_erasure_judge)
        receipt = ledger.forget(layla, dto.ForgetRequest(kind="subject")).receipt
        assert receipt.leak_probe.status == "inconclusive"
        assert receipt.leak_probe.positive_control >= 8
        assert {
            row.id
            for row in receipt.leak_probe.probes
            if "structural" in row.positive_control_detectors
        } >= {"LP01", "LP11"}
        assert receipt.leak_probe.leaked == 0
        assert any("Model-based verification" in entry for entry in receipt.not_covered)
        assert ledger.receipt(receipt.id) == receipt
        assert ledger.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
        following = ledger.forget(layla, dto.ForgetRequest(target="phone_number")).receipt
        assert following.prev_receipt_hash is not None
        assert ledger.verify_receipt(dto.VerifyReceiptRequest(receipt=following)).valid
    retry = ledger.leak_probe(dto.LeakProbeRequest(subject=layla))
    assert retry.status == "passed"
    assert retry.leaked == 0
    assert ledger.receipt(receipt.id) == receipt
    assert ledger.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
