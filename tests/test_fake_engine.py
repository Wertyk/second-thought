from datetime import datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from second_thought.application import dto
from second_thought.application.testing import FakeEngine
from second_thought.bootstrap import build_runtime

LAYLA = "C-1001"
SUBJECTS = [LAYLA, "C-1002", "C-1003"]
DEMO_NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
STALE = {"delivery_address", "nearest_branch", "timezone", "currency"}
FORGET_HEALTH = dto.ForgetRequest(
    target="health_condition", restrict_purpose=dto.Purpose.RECOMMENDATIONS
)


def fake() -> FakeEngine:
    engine = build_runtime("fake").engine
    assert isinstance(engine, FakeEngine)
    return engine


def chat(engine: FakeEngine, text: str, *, subject: str = LAYLA) -> dto.ChatTurnResponse:
    return engine.chat_turn(
        dto.ChatTurnRequest(subject=subject, text=text, channel="whatsapp", agents=list(dto.Agent))
    )


def test_fake_seed_and_reset_are_deterministic() -> None:
    engine = fake()
    start = engine.meta()
    assert start.now == DEMO_NOW
    assert [(row.id, row.name) for row in start.customers] == list(
        zip(SUBJECTS, ["Layla Al-Harbi", "Omar Haddad", "Layla Hassan"], strict=True)
    )
    before = chat(engine, "Please refund the dates box.")
    assert engine.clock(dto.ClockRequest(advance_seconds=60)).now.minute == 1
    assert engine.forget(LAYLA, FORGET_HEALTH).receipt.id == "R-0001"

    reset = engine.reset()
    assert reset.now == DEMO_NOW
    assert engine.meta() == start
    assert chat(engine, "Please refund the dates box.") == before
    assert engine.belief(LAYLA, "health_condition").candidates[0].state == dto.BeliefState.KNOWN


def test_generated_event_ids_skip_explicit_ids_and_reset_deterministically() -> None:
    engine = fake()
    request = dto.EventRequest(subject=LAYLA, channel="email", text="Synthetic event.")
    explicit = request.model_copy(update={"event_id": "E18"})
    assert engine.ingest(explicit).event.id == "E18"
    assert engine.ingest(explicit).event.id == "E18"
    assert engine.ingest(request).event.id == "E19"
    assert engine.ingest(request).event.id == "E20"
    engine.reset()
    assert engine.ingest(request).event.id == "E18"


def test_echo_shows_a_held_refund_and_the_baseline_comparison() -> None:
    engine = fake()
    results = chat(engine, "Can you process the refund for the crushed dates box today?")
    actual, baseline = results.second_thought, results.baseline
    assert actual is not None
    assert baseline is not None
    tier = actual.receipt.relied_on[0]
    assert (tier.attribute, tier.value, tier.state) == (
        "loyalty_tier",
        "Gold",
        dto.BeliefState.UNSURE,
    )
    assert tier.p == pytest.approx(0.41)
    assert tier.p == pytest.approx(tier.b + tier.a * tier.u)
    assert (tier.mentions, tier.independent_roots) == (5, 1)
    assert [root.event_id for root in tier.roots] == ["E13"]
    assert not tier.roots[0].verified
    assert tier.freshness.age_days == pytest.approx(7.79)
    assert tier.would_change_my_mind
    assert actual.decision == actual.receipt.decision
    assert actual.decision.kind == dto.DecisionKind.VERIFY
    assert actual.receipt.verification.chosen == "lookup_loyalty"
    assert actual.receipt.verification.rejected[0].option == "lookup_crm"
    assert actual.receipt.outcome_invariant is False
    assert {branch.outcome for branch in actual.receipt.branches} == {
        "instant_refund",
        "photo_required",
    }
    assert "photo" in actual.reply
    assert "not sure" in actual.reply
    assert [row.state for row in engine.actions(LAYLA).actions if "refund" in row.kind] == [
        dto.ActionState.HELD
    ]
    assert baseline.decision.kind == dto.DecisionKind.ACT
    assert baseline.receipt.relied_on[0].p == pytest.approx(0.97)
    assert len(actual.receipt.llm) == 2

    checked = engine.verify(dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=LAYLA))
    assert checked.status == "verified"
    candidates = engine.belief(LAYLA, "loyalty_tier").candidates
    assert [(row.value, row.state) for row in candidates] == [
        ("Silver", dto.BeliefState.KNOWN),
        ("Gold", dto.BeliefState.SUPERSEDED),
    ]
    assert candidates[0].roots[0].verified


@given(copies=st.integers(min_value=1, max_value=15))
def test_derived_echoes_change_mentions_only(copies: int) -> None:
    engine = fake()
    events = [
        dto.EventRequest(
            subject=LAYLA,
            channel="crm_sync",
            fields={"loyalty_tier": "Gold"},
            derived_from=["E17"],
            idempotency_key=f"copy-{index}",
        )
        for index in range(copies)
    ]
    batch = dto.BatchEventRequest(events=events)
    first = engine.ingest_batch(batch)
    assert engine.ingest_batch(batch) == first
    tier = engine.belief(LAYLA, "loyalty_tier").candidates[0]
    assert tier.mentions == 5 + copies
    assert tier.independent_roots == 1
    assert tier.p == pytest.approx(0.41)


def test_cascade_preserves_both_history_axes() -> None:
    engine = fake()
    after = datetime.fromisoformat("2026-11-22T09:00:00+03:00")
    before = datetime.fromisoformat("2026-11-20T09:00:00+03:00")
    for valid_at, tx_at, expected in (
        (before, after, set()),
        (after, before, set()),
        (after, after, STALE),
    ):
        graph = engine.graph(LAYLA, dto.GraphQuery(valid_at=valid_at, tx_at=tx_at))
        assert {node.data.label for node in graph.nodes if node.data.state == "STALE"} == expected
        ids = {node.data.id for node in graph.nodes}
        assert all(edge.data.source in ids and edge.data.target in ids for edge in graph.edges)
    older = engine.as_of(LAYLA, dto.AsOfQuery(attribute="home_city", valid_at=before)).belief
    assert older is not None
    assert older.value == "Riyadh"
    assert older.state == dto.BeliefState.KNOWN
    turn = chat(engine, "Hi, send my usual order please.").second_thought
    assert turn is not None
    assert turn.decision.kind == dto.DecisionKind.ASK
    assert turn.reply.endswith("?")
    assert "Riyadh" in turn.reply
    assert "Dubai Marina" in turn.reply
    assert set(turn.graph_delta.stale_marks) == STALE
    assert turn.graph_delta.paused_actions == ["D-1042"]
    assert turn.receipt.premise_checks[0].status == "outdated"
    delivery = next(row for row in engine.actions(LAYLA).actions if row.id == "D-1042")
    assert delivery.state == dto.ActionState.PAUSED
    assert delivery.cause_event_id == "E11"


def test_forget_fixture_reports_counts_and_positive_control() -> None:
    engine = fake()
    before = engine.leak_probe(dto.LeakProbeRequest(subject=LAYLA))
    assert before.leaked == before.positive_control == 12
    preview = engine.forget_preview(LAYLA, FORGET_HEALTH)
    assert preview.counts == dto.ErasureCounts(
        events_shredded=3,
        claims_deleted=2,
        beliefs_revoked=2,
        vectors_deleted=3,
        summaries_shredded=1,
        fts_rebuilt=True,
    )
    turn = chat(engine, "Please forget that I'm diabetic.").second_thought
    assert turn is not None
    assert turn.forget_preview == preview
    response = engine.forget(LAYLA, FORGET_HEALTH)
    receipt = response.receipt
    assert receipt.id == "R-0001"
    assert receipt.erased == preview.counts
    assert receipt.events_shredded == ["E04", "E05", "E06"]
    assert receipt.synthetic
    assert receipt.restriction is not None
    assert receipt.restriction.attribute == "health_*"
    report = engine.leak_probe(dto.LeakProbeRequest(subject=LAYLA))
    assert report == receipt.leak_probe
    assert report.leaked == 0
    assert report.positive_control == 12
    assert len(report.probes) == 12
    assert report.status == "passed"
    assert report.storage_hits == 0
    assert all(not probe.leaked and probe.positive_control_leaked for probe in report.probes)
    assert engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid

    inspector = engine.inspector(LAYLA, dto.InspectorQuery())
    assert {row.attribute: row.receipt_id for row in inspector.revoked} == {
        "health_condition": receipt.id,
        "dietary_restriction": receipt.id,
    }
    assert "diabet" not in inspector.model_dump_json()
    assert "sugar-free maamoul" in inspector.model_dump_json()


def test_forgotten_fixture_stays_hidden_across_reads_and_reimport() -> None:
    engine = fake()
    sentinel = "zqsyntheticcondition"
    request = dto.EventRequest(
        subject=LAYLA,
        channel="whatsapp",
        verified=True,
        fields={"health_condition": sentinel},
        idempotency_key="health-update",
    )
    engine.ingest(request)
    turn = chat(engine, "What health information do you remember?").second_thought
    assert turn is not None
    assert sentinel in turn.receipt.model_dump_json()
    response = engine.forget(LAYLA, FORGET_HEALTH)
    history = dto.GraphQuery(valid_at=datetime.fromisoformat("2026-11-22T09:00:00+03:00"))
    outputs = (
        response.receipt,
        engine.inspector(LAYLA, dto.InspectorQuery()),
        engine.graph(LAYLA, history),
        engine.as_of(LAYLA, dto.AsOfQuery(attribute="health_condition", valid_at=history.valid_at)),
        engine.receipt(turn.receipt.id),
        engine.ingest(request),
    )
    assert all(sentinel not in output.model_dump_json() for output in outputs)
    blocked = engine.ingest(
        dto.EventRequest(subject=LAYLA, channel="crm_import", text="Notes: diabetic")
    )
    assert blocked.blocked_count == 1
    assert blocked.event.text is None
    assert engine.leak_probe(dto.LeakProbeRequest(subject=LAYLA)).leaked == 0


def test_subject_scope_and_verified_omar_refund() -> None:
    engine = fake()
    hassan = chat(engine, "What is my address?", subject="C-1003").second_thought
    assert hassan is not None
    assert "JLT Cluster D" in hassan.reply
    assert "Al Olaya" not in hassan.model_dump_json()
    omar = chat(engine, "Please refund the grinder today.", subject="C-1002").second_thought
    assert omar is not None
    assert omar.decision.kind == dto.DecisionKind.ACT
    tier = omar.receipt.relied_on[0]
    assert tier.mentions == tier.independent_roots == 2
    assert all(root.verified for root in tier.roots)
    assert tier.p >= 0.9
    assert engine.actions("C-1002").actions[0].state == dto.ActionState.EXECUTED
