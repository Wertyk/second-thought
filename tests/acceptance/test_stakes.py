"""Exercise the S3 stakes and verification flows through real-mode entry points."""

from asyncio import run
from collections.abc import Callable
from datetime import timedelta

import httpx
import pytest

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine
from second_thought.bootstrap import Runtime
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import ScenarioSet
from second_thought.interfaces.http.app import create_app

pytestmark = pytest.mark.skipif("not real_engine", reason="Uses the real S3 ledger and simulator")


def _turn(engine: Engine, subject: str, text: str, purpose: dto.Purpose) -> dto.TurnResult:
    response = engine.chat_turn(
        dto.ChatTurnRequest(
            subject=subject,
            text=text,
            channel="whatsapp",
            agents=[dto.Agent.SECOND_THOUGHT],
            purpose=purpose,
        )
    ).second_thought
    assert response is not None
    return response


def test_t1_receipt_reports_failed_delivery_gate_for_stale_address(
    engine: Engine, run_turn: Callable[[str], dto.ChatTurnResponse]
) -> None:
    actual = run_turn("T1").second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.ASK
    address = next(row for row in actual.receipt.relied_on if row.attribute == "delivery_address")
    assert address.state == dto.BeliefState.STALE
    spec = load_registry().actions["ship_order"]
    assert address.gate == dto.GateRequirement(
        action="ship_order",
        p_min=spec.p_min,
        max_u=spec.max_u,
        forbidden_states=[dto.BeliefState(state) for state in spec.forbid_states],
        required_root_kinds=[],
        met=False,
    )
    assert dto.BeliefState.STALE in address.gate.forbidden_states
    assert engine.receipt(actual.receipt.id) == actual.receipt


def test_omar_refund_receipt_reports_met_loyalty_gate(
    run_turn: Callable[[str], dto.ChatTurnResponse],
) -> None:
    actual = run_turn("OT1").second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.ACT
    tier = next(row for row in actual.receipt.relied_on if row.attribute == "loyalty_tier")
    spec = load_registry().actions["refund.instant_no_photo"]
    assert tier.gate == dto.GateRequirement(
        action="refund.instant_no_photo",
        p_min=spec.p_min,
        max_u=None,
        forbidden_states=[dto.BeliefState(state) for state in spec.forbid_states],
        required_root_kinds=list(spec.require_root_kinds),
        met=True,
    )


def test_return_window_branches_approve_a12_and_regate_b07(engine: Engine, layla: str) -> None:
    a12 = _turn(engine, layla, "Can I return order A12?", dto.Purpose.SUPPORT)
    assert a12.decision.kind == dto.DecisionKind.ACT_DESPITE_DOUBT
    assert a12.receipt.outcome_invariant
    assert a12.receipt.verification.chosen is None
    assert {branch.assignment["return_window_days"] for branch in a12.receipt.branches} == {
        14,
        21,
        30,
    }
    assert {branch.outcome for branch in a12.receipt.branches} == {"approve_return"}
    b07 = _turn(engine, layla, "Can I return order B07?", dto.Purpose.SUPPORT)
    assert b07.decision.kind == dto.DecisionKind.ACT
    assert b07.receipt.verification.chosen == dto.LookupTool.POLICY
    current_policy = b07.receipt.relied_on[0]
    assert current_policy.value == 21
    assert current_policy.gate is not None
    assert current_policy.gate.action == "approve_return"
    assert current_policy.gate.met
    assert "approved" in b07.reply
    assert "21 days" in b07.reply
    assert not b07.receipt.outcome_invariant
    assert {branch.outcome for branch in b07.receipt.branches} == {
        "approve_return",
        "decline_return",
    }
    assert [
        (row.value, row.state)
        for row in engine.belief("policy:SA/web", "return_window_days").candidates
    ] == [
        (21, dto.BeliefState.KNOWN),
        (14, dto.BeliefState.SUPERSEDED),
    ]
    assert [a.kind for a in engine.actions(layla).actions].count("approve_return") == 2


def test_t2_verification_resumes_standard_path_once(
    engine: Engine,
    layla: str,
    run_turn: Callable[[str], dto.ChatTurnResponse],
) -> None:
    result = run_turn("T2").second_thought
    assert result is not None
    assert result.decision.kind == dto.DecisionKind.VERIFY
    request = dto.VerifyRequest(subject=layla, attribute="loyalty_tier")
    verified = engine.verify(dto.LookupTool.LOYALTY, request)
    assert verified.belief is not None
    assert verified.belief.value == "silver"
    assert verified.belief.state == dto.BeliefState.KNOWN
    first = engine.actions(layla)
    assert {a.state for a in first.actions if a.kind == "refund.instant_no_photo"} == {
        dto.ActionState.CANCELLED
    }
    assert {a.state for a in first.actions if a.kind == "refund.standard"} == {
        dto.ActionState.ACTIVE
    }
    calibration = engine.calibration()
    assert sum(bin_.n for bin_ in calibration.series[0].bins) == 1
    engine.verify(dto.LookupTool.LOYALTY, request)
    assert engine.actions(layla) == first
    assert engine.calibration() == calibration


def test_turn_receipt_actions_and_simulator_round_trip_over_http(
    layla: str,
    scenarios: ScenarioSet,
    runtime: Runtime,
) -> None:
    request = next(turn.request for turn in scenarios.turns if turn.id == "T1")
    app = create_app(runtime=runtime)

    async def verify_http() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/chat/turn", json=request.model_dump(mode="json"))
            assert response.status_code == 200
            turn = dto.ChatTurnResponse.model_validate(response.json()).second_thought
            assert turn is not None
            receipt = await client.get(f"/api/receipts/{turn.receipt.id}")
            assert receipt.status_code == 200
            assert dto.RelianceReceipt.model_validate(receipt.json()) == turn.receipt
            address = next(
                row for row in turn.receipt.relied_on if row.attribute == "delivery_address"
            )
            assert address.state == dto.BeliefState.STALE
            assert address.b + address.d + address.u == pytest.approx(1)
            assert address.p == pytest.approx(address.b + address.a * address.u)
            assert address.mentions >= address.independent_roots == len(address.roots)
            assert address.freshness.half_life_days == 365
            assert address.would_change_my_mind == ["ask_customer"]
            assert any(flag.event_id == "E11" for flag in address.flags)
            assert turn.receipt.premise_checks == []
            assert turn.receipt.branches
            assert turn.receipt.verification.chosen == "ask_customer"
            rejected = {row.option: row.reason for row in turn.receipt.verification.rejected}
            assert "2026-10-01" in rejected["lookup_crm"]
            assert "2026-11-21" in rejected["lookup_crm"]

            url = f"/api/subjects/{layla}/actions"
            real = dto.ActionsResponse.model_validate((await client.get(url)).json())
            naive = dto.ActionsResponse.model_validate(
                (await client.get(url, params={"agent": "baseline"})).json()
            )
            assert any(
                row.id == "D-1042" and row.state == dto.ActionState.PAUSED for row in real.actions
            )
            assert any(
                "Riyadh" in row.reason and row.state == dto.ActionState.ACTIVE
                for row in naive.actions
            )
            assert (await client.get(url, params={"agent": "unknown"})).status_code == 422

            record = dto.SoRRecord(
                tool=dto.LookupTool.BANK,
                subject=layla,
                attribute="refund_destination",
                value="synthetic-bank-record",
            )
            assert (
                await client.post("/api/sor", json=record.model_dump(mode="json"))
            ).status_code == 200
            assert (
                record
                in dto.SoRResponse.model_validate((await client.get("/api/sor")).json()).records
            )
            verification = await client.post(
                "/api/verify/lookup_bank",
                json={
                    "subject": layla,
                    "attribute": "refund_destination",
                },
            )
            assert verification.status_code == 200
            assert dto.VerifyResponse.model_validate(verification.json()).status == "verified"

    async def verify_lifespan() -> None:
        async with app.router.lifespan_context(app):
            await verify_http()

    run(verify_lifespan())


def test_conflicting_premise_is_attributed_and_disallowed_purpose_has_no_values(
    engine: Engine,
    layla: str,
) -> None:
    turn = _turn(
        engine, layla, "Send my usual order to Building 9 in Jeddah.", dto.Purpose.FULFILMENT
    )
    (check,) = turn.receipt.premise_checks
    assert check.status == "conflict"
    assert "You mentioned Building 9 in Jeddah; I have Al Olaya" in turn.reply
    assert "from" in check.reason
    assert "2026-10" in check.reason
    refused = _turn(engine, layla, "Send my usual order.", dto.Purpose.MARKETING)
    assert refused.decision.kind == dto.DecisionKind.REFUSE_PURPOSE
    assert not refused.receipt.relied_on
    assert refused.receipt.excluded.restricted > 0


def test_recent_shipment_is_flagged_for_review_when_city_changes(
    engine: Engine,
    scenarios: ScenarioSet,
) -> None:
    subject = "C-review"
    now = scenarios.demo_now
    for age in (15, 1):
        engine.clock(dto.ClockRequest(now=now - timedelta(days=age)))
        engine.ingest(
            dto.EventRequest(
                subject=subject,
                channel="whatsapp",
                verified=True,
                purposes=[dto.Purpose.FULFILMENT],
                fields={
                    "home_city": "Riyadh",
                    "delivery_address": "Riyadh Building 9",
                    "usual_order": {"items": ["dates"]},
                },
            )
        )
        assert (
            _turn(engine, subject, "Send my usual order.", dto.Purpose.FULFILMENT).decision.kind
            == dto.DecisionKind.ACT
        )
    engine.clock(dto.ClockRequest(now=now))
    change = engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={"home_city": "Dubai"},
        )
    )
    older, recent = engine.actions(subject).actions
    assert "needs_review" not in older.reason
    assert recent.state == dto.ActionState.EXECUTED
    assert recent.reason.startswith("needs_review")
    assert recent.cause_event_id == change.event.id


def test_historical_graph_requires_visible_move_and_links_invalidations_and_conflicts(
    engine: Engine,
    layla: str,
    scenarios: ScenarioSet,
) -> None:
    move = next(event.observed_at for event in scenarios.events if event.event_id == "E11")
    assert move is not None
    prior = move - timedelta(seconds=1)
    for valid, tx in ((prior, move), (move, prior)):
        graph = engine.graph(layla, dto.GraphQuery(valid_at=valid, tx_at=tx))
        assert not any(node.data.state == dto.BeliefState.STALE for node in graph.nodes)
        assert not any(event.id == "E11" for event in graph.timeline)
    graph = engine.graph(layla, dto.GraphQuery(valid_at=move, tx_at=move))
    stale = {
        node.data.id: node.data.attribute
        for node in graph.nodes
        if node.data.state == dto.BeliefState.STALE
    }
    assert set(stale.values()) == {"delivery_address", "nearest_branch", "timezone", "currency"}
    assert {
        edge.data.target
        for edge in graph.edges
        if edge.data.type == "depends_on" and edge.data.source == "E11"
    } == stale.keys()
    move_claims = {
        node.data.id
        for node in graph.nodes
        if node.data.claim is not None and node.data.claim.event_id == "E11"
    }
    assert any(
        edge.data.type == "contradicts" and edge.data.source in move_claims for edge in graph.edges
    )
    current = engine.belief(layla, "home_city").candidates[0]
    assert current.state in {dto.BeliefState.CONTESTED, dto.BeliefState.UNSURE}


def test_recent_independent_child_evidence_shields_late_change(engine: Engine, layla: str) -> None:
    current = engine.clock(dto.ClockRequest(advance_seconds=1)).now
    engine.ingest(
        dto.EventRequest(
            subject=layla,
            channel="whatsapp",
            verified=True,
            observed_at=current,
            fields={"timezone": "Asia/Riyadh"},
        )
    )
    result = engine.ingest(
        dto.EventRequest(
            subject=layla,
            channel="whatsapp",
            verified=True,
            observed_at=current - timedelta(hours=1),
            fields={"home_city": "Dubai"},
        )
    )
    timezone = engine.belief(layla, "timezone").candidates[0]
    assert timezone.state == dto.BeliefState.KNOWN
    assert "timezone" not in result.cascade.stale_marks


def test_only_feedback_updates_reliability_and_preserves_old_snapshot(
    engine: Engine,
    scenarios: ScenarioSet,
) -> None:
    subject, slot = "C-feedback", "preferred_name"
    before = engine.calibration()
    engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={slot: "Sana"},
        )
    )
    assert engine.calibration() == before
    engine.clock(dto.ClockRequest(advance_seconds=1))
    initial = engine.confirm(subject, slot, dto.ConfirmRequest())
    setup = engine.calibration()
    channel = "customer/whatsapp/channel_match"
    original_source = next(row for row in before.sources if row.source == channel)
    learned_source = next(row for row in setup.sources if row.source == channel)
    assert learned_source.alpha == original_source.alpha + 1
    assert learned_source.beta == original_source.beta
    engine.clock(dto.ClockRequest(advance_seconds=1))
    correction = engine.correct(subject, slot, dto.CorrectRequest(value="Hana"))
    assert correction.belief.value == "Hana"
    history = engine.as_of(
        subject,
        dto.AsOfQuery(
            attribute=slot,
            valid_at=scenarios.demo_now,
            tx_at=scenarios.demo_now,
        ),
    )
    assert history.belief is not None
    assert initial.belief.value == history.belief.value == "Sana"
    corrected = next(row for row in engine.calibration().sources if row.source == channel)
    assert corrected.beta == original_source.beta + 1


def test_forgetting_feedback_matches_a_ledger_with_only_the_surviving_resolution(
    runtime: Runtime, scenarios: ScenarioSet
) -> None:
    forgotten, surviving, downstream = "C-erased-feedback", "C-kept-feedback", "C-downstream"
    slot = "home_city"
    source = "customer/whatsapp/channel_match"

    def observe(engine: Engine, subject: str) -> None:
        engine.ingest(
            dto.EventRequest(
                subject=subject, channel="whatsapp", verified=True, fields={slot: "Doha"}
            )
        )

    def record_feedback(engine: Engine, *, both: bool) -> None:
        engine.clock(dto.ClockRequest(now=scenarios.demo_now))
        if both:
            observe(engine, forgotten)
            engine.confirm(forgotten, slot, dto.ConfirmRequest())
        engine.clock(dto.ClockRequest(advance_seconds=1))
        observe(engine, surviving)
        engine.confirm(surviving, slot, dto.ConfirmRequest())
        engine.clock(dto.ClockRequest(advance_seconds=1))
        observe(engine, downstream)

    ledger = runtime.engine_for_session("33" * 16)
    reference = runtime.engine_for_session("44" * 16)
    record_feedback(ledger, both=True)
    record_feedback(reference, both=False)
    before = next(row for row in ledger.calibration().sources if row.source == source)
    assert (before.alpha, before.beta, before.n) == (42, 3, 2)

    receipt = ledger.forget(forgotten, dto.ForgetRequest(target=slot)).receipt
    current = ledger.calibration()
    learned = next(row for row in current.sources if row.source == source)
    assert (learned.alpha, learned.beta, learned.n) == (41, 3, 1)
    assert current == reference.calibration()
    assert ledger.belief(downstream, slot).candidates[0].p == (
        reference.belief(downstream, slot).candidates[0].p
    )
    assert receipt.erased.model_dump().get("calibration_rows_deleted") == 1
    assert receipt.erased.model_dump().get("calibration_rows_recomputed") == 1


def test_forgetting_one_root_keeps_surviving_sources_confirmation_credit(runtime: Runtime) -> None:
    subject, slot = "C-root-calibration", "preferred_language"
    event_id = "forgotten-whatsapp-root"
    ledger = runtime.engine_for_session("51" * 16)
    reference = runtime.engine_for_session("52" * 16)

    ledger.ingest(
        dto.EventRequest(
            event_id=event_id,
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={slot: "en"},
        )
    )
    for engine in (ledger, reference):
        engine.ingest(
            dto.EventRequest(subject=subject, channel="email", verified=True, fields={slot: "en"})
        )
        engine.confirm(subject, slot, dto.ConfirmRequest(value="en"))

    def counts(engine: Engine, channel: str) -> tuple[float, float, int]:
        source = next(
            row
            for row in engine.calibration().sources
            if row.source == f"customer/{channel}/channel_match"
        )
        return source.alpha, source.beta, source.n

    assert counts(ledger, "whatsapp") == counts(ledger, "email") == (41, 3, 1)
    receipt = ledger.forget(subject, dto.ForgetRequest(kind="event", target=event_id)).receipt
    assert counts(ledger, "whatsapp") == (40, 3, 0)
    assert counts(ledger, "email") == (41, 3, 1)
    assert ledger.calibration() == reference.calibration()
    assert sum(row.n for row in ledger.calibration().series[0].bins) == 1
    assert (
        ledger.belief(subject, slot).candidates[0].p
        == reference.belief(subject, slot).candidates[0].p
    )
    assert receipt.erased.model_dump().get("calibration_rows_deleted") == 0
    assert receipt.erased.model_dump().get("calibration_rows_recomputed") == 1


def test_forgetting_a_sibling_fact_preserves_unrelated_confirmation_credit(
    runtime: Runtime,
) -> None:
    engine = runtime.engine
    assert engine is not None
    subject, slot = "C-sibling-calibration", "preferred_language"
    engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={"preferred_name": "Zq synthetic name", slot: "en"},
        )
    )
    engine.confirm(subject, slot, dto.ConfirmRequest())
    calibration = engine.calibration()
    assert sum(row.n for row in calibration.series[0].bins) == 1

    receipt = engine.forget(subject, dto.ForgetRequest(target="preferred_name")).receipt
    assert receipt.erased.siblings_redacted == 1
    assert engine.calibration() == calibration


def test_forgetting_short_name_rebuilds_full_name_calibration(runtime: Runtime) -> None:
    ledger = runtime.engine_for_session("53" * 16)
    reference = runtime.engine_for_session("54" * 16)
    subject, slot = "C-name-calibration", "preferred_name"
    short_event = "forgotten-short-name"
    # Use a short alias so the full name survives the raw-text erasure sweep.
    short, full = "Al", "Al Example"
    ledger.ingest(
        dto.EventRequest(
            event_id=short_event,
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={slot: short},
        )
    )
    for engine in (ledger, reference):
        engine.ingest(
            dto.EventRequest(
                subject=subject,
                channel="email",
                verified=True,
                fields={slot: full},
            )
        )
    prior, full_name = (e.belief(subject, slot).candidates[0] for e in (ledger, reference))
    assert prior.value == short
    assert full_name.value == full
    assert prior.id != full_name.id
    for engine in (ledger, reference):
        engine.correct(subject, slot, dto.CorrectRequest(value=full))

    receipt = ledger.forget(subject, dto.ForgetRequest(kind="event", target=short_event)).receipt
    assert receipt.events_shredded == [short_event]
    calibration = ledger.calibration()
    assert calibration == reference.calibration()
    email = next(row for row in calibration.sources if row.source == "customer/email/channel_match")
    assert (email.alpha, email.beta, email.n) == (41, 3, 1)
    (populated,) = [row for row in calibration.series[0].bins if row.n]
    assert populated.n == populated.observed_frequency == 1
    assert isinstance(receipt.erased, dto.ErasureCounts)
    assert receipt.erased.calibration_rows_deleted == 1
    assert receipt.erased.calibration_rows_recomputed == 1


def test_cascade_orders_writes_sharing_the_same_clock_tick(engine: Engine) -> None:
    subject, slot = "C-same-tick", "delivery_address"
    engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={"home_city": "Riyadh", slot: "Riyadh Building 9"},
        )
    )
    changed = engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={"home_city": "Dubai"},
        )
    )
    assert slot in changed.cascade.stale_marks
    engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="whatsapp",
            verified=True,
            fields={slot: "Dubai Building 4"},
        )
    )
    belief = engine.belief(subject, slot).candidates[0]
    assert belief.state == dto.BeliefState.KNOWN
    assert belief.value == "Dubai Building 4"


def test_silver_verification_uses_the_held_account_evidence(
    engine: Engine,
    layla: str,
    run_turn: Callable[[str], dto.ChatTurnResponse],
    scenarios: ScenarioSet,
) -> None:
    turn = run_turn("T2").second_thought
    assert turn is not None
    assert turn.decision.kind == dto.DecisionKind.VERIFY

    engine.set_sor(
        dto.SoRRecord(
            tool=dto.LookupTool.LOYALTY,
            subject=layla,
            attribute="loyalty_tier",
            value="Gold",
            account_ref="north",
        )
    )
    request = next(turn.request for turn in scenarios.turns if turn.id == "T2")
    north_turn = engine.chat_turn(
        request.model_copy(update={"account_ref": "north"})
    ).second_thought
    assert north_turn is not None
    assert north_turn.decision.kind == dto.DecisionKind.VERIFY
    held = [
        action for action in engine.actions(layla).actions if action.state == dto.ActionState.HELD
    ]
    assert {action.scope_ref for action in held} == {None, "north"}
    target = dto.ActionVerification(tool=dto.LookupTool.LOYALTY, attribute="loyalty_tier")
    assert all(action.verification_target == target for action in held)
    north = next(action for action in held if action.scope_ref == "north")
    default = next(action for action in held if action.scope_ref is None)

    engine.ingest(
        dto.EventRequest(
            subject=layla,
            channel="lookup_loyalty",
            verified=True,
            fields={"loyalty_tier": "gold"},
            purposes=[dto.Purpose.SUPPORT],
            meta={"scope": {"kind": "account", "ref": "north"}},
        )
    )
    missing = engine.verify(
        dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, account_ref="unknown")
    )
    assert missing.status == "not_found"

    verified = engine.verify(dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla))
    assert verified.record is not None
    assert verified.record.value == "Silver"
    assert verified.belief is not None
    assert verified.belief.scope_ref is None
    actions = {action.id: action for action in engine.actions(layla).actions}
    assert actions[default.id].state == dto.ActionState.CANCELLED
    assert actions[default.id].reason == "Loyalty verified as silver"
    assert actions[north.id] == north
    (standard,) = [row for row in actions.values() if row.kind == "refund.standard"]
    assert standard.state == dto.ActionState.ACTIVE
    assert standard.scope_ref is None

    verified_north = engine.verify(
        dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, account_ref="north")
    )
    assert verified_north.belief is not None
    assert verified_north.belief.scope_ref == "north"
    actions = {action.id: action for action in engine.actions(layla).actions}
    assert actions[north.id].state == dto.ActionState.EXECUTED
    assert actions[north.id].reason == "Loyalty verified as gold"
    assert actions[standard.id] == standard
