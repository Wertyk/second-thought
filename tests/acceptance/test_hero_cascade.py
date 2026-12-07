from collections.abc import Callable
from datetime import date, datetime

import pytest

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import ScenarioSet

STALE_ATTRIBUTES = {"delivery_address", "nearest_branch", "timezone", "currency"}
DELIVERY_KINDS = {"delivery.recurring_friday", "schedule_delivery", "reorder"}
DELIVERY_DATE = date(2026, 12, 11)
BEFORE_MOVE = datetime.fromisoformat("2026-11-20T09:00:00+03:00")
AFTER_MOVE = datetime.fromisoformat("2026-11-22T09:00:00+03:00")
CONFIRMED_ADDRESS = "Marina Gate 1, Apt 1203, Dubai Marina"


def _delivery(engine: Engine, subject: str) -> dto.Action:
    matches = [action for action in engine.actions(subject).actions if action.id == "D-1042"]
    assert len(matches) == 1
    return matches[0]


def _historical_belief(engine: Engine, subject: str, attribute: str) -> dto.Belief:
    query = dto.AsOfQuery(attribute=attribute, valid_at=BEFORE_MOVE, tx_at=BEFORE_MOVE)
    belief = engine.as_of(subject, query).belief
    assert belief is not None, attribute
    return belief


def test_t1_stales_only_move_dependents_and_pauses_friday_delivery(
    engine: Engine, layla: str, run_turn: Callable[[str], dto.ChatTurnResponse]
) -> None:
    run_turn("T1")
    groups = engine.inspector(layla, dto.InspectorQuery()).groups
    assert {
        belief.attribute
        for beliefs in groups.values()
        for belief in beliefs
        if belief.state == dto.BeliefState.STALE
    } == STALE_ATTRIBUTES
    for attribute in ("usual_order", "payment_method"):
        before = _historical_belief(engine, layla, attribute)
        assert engine.belief(layla, attribute).candidates[0].state == before.state

    delivery = _delivery(engine, layla)
    assert delivery.state == dto.ActionState.PAUSED
    assert "E11" in delivery.reason
    assert delivery.scheduled_at is not None
    assert delivery.scheduled_at.date() == DELIVERY_DATE


def test_t1_asks_for_the_address_without_creating_an_order(
    engine: Engine, layla: str, run_turn: Callable[[str], dto.ChatTurnResponse]
) -> None:
    def orders() -> set[str]:
        events = engine.inspector(layla, dto.InspectorQuery()).events
        return {event.id for event in events if event.channel == "orders"}

    previous_orders = orders()
    previous_actions = engine.actions(layla).actions
    actual = run_turn("T1").second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.ASK
    assert all(place in actual.reply for place in ("Riyadh", "Dubai", "Dubai Marina"))
    assert actual.reply.rstrip().endswith("?")
    assert orders() == previous_orders
    assert all(
        action in previous_actions or action.state in {dto.ActionState.HELD, dto.ActionState.PAUSED}
        for action in engine.actions(layla).actions
        if action.kind in DELIVERY_KINDS
    )


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        pytest.param(BEFORE_MOVE, set(), id="nov-20"),
        pytest.param(AFTER_MOVE, STALE_ATTRIBUTES, id="nov-22"),
    ],
)
def test_as_of_shows_the_four_stale_beliefs_only_after_the_call(
    engine: Engine,
    layla: str,
    when: datetime,
    expected: set[str],
    run_turn: Callable[[str], dto.ChatTurnResponse],
) -> None:
    run_turn("T1")
    graph = engine.graph(layla, dto.GraphQuery(valid_at=when, tx_at=when))
    assert {
        node.data.attribute
        for node in graph.nodes
        if node.data.type == "belief" and node.data.state == dto.BeliefState.STALE
    } == expected


def test_riyadh_was_known_on_november_20(engine: Engine, layla: str) -> None:
    riyadh = _historical_belief(engine, layla, "home_city")
    assert riyadh.value == "Riyadh"
    assert riyadh.state == dto.BeliefState.KNOWN
    engine.clock(dto.ClockRequest(now=BEFORE_MOVE))
    assert all(
        belief.state != dto.BeliefState.STALE
        for beliefs in engine.inspector(layla, dto.InspectorQuery()).groups.values()
        for belief in beliefs
    )


@pytest.fixture
def confirmed_move(
    engine: Engine,
    layla: str,
    run_turn: Callable[[str], dto.ChatTurnResponse],
    scenarios: ScenarioSet,
) -> dto.TurnResult:
    run_turn("T1")
    t1 = next(turn.request for turn in scenarios.turns if turn.id == "T1")
    request = dto.ChatTurnRequest(
        subject=layla,
        text=f"Yes, {CONFIRMED_ADDRESS}",
        channel=t1.channel,
        purpose=t1.purpose,
        agents=[dto.Agent.SECOND_THOUGHT],
    )
    actual = engine.chat_turn(request).second_thought
    assert actual is not None
    return actual


@pytest.mark.xfail(
    "not real_engine",
    strict=True,
    reason="FakeEngine leaves Riyadh current and does not rederive the four move dependents",
    raises=AssertionError,
)
@pytest.mark.usefixtures("confirmed_move")
def test_address_confirmation_supersedes_riyadh_and_rederives_dependents(
    engine: Engine, layla: str
) -> None:
    cities = {
        str(belief.value): belief.state for belief in engine.belief(layla, "home_city").candidates
    }
    assert cities.get("Riyadh") == dto.BeliefState.SUPERSEDED
    assert cities.get("Dubai") in {dto.BeliefState.KNOWN, dto.BeliefState.LIKELY}
    assert _historical_belief(engine, layla, "home_city").value == "Riyadh"
    for attribute, value in {
        "delivery_address": ("Marina Gate 1", "1203", "Dubai Marina"),
        "nearest_branch": ("Dubai Marina",),
        "timezone": ("Asia/Dubai",),
        "currency": ("AED",),
    }.items():
        belief = engine.belief(layla, attribute).candidates[0]
        assert belief.state in {dto.BeliefState.KNOWN, dto.BeliefState.LIKELY}
        normalized = str(belief.value).replace("-", " ").replace("_", " ").casefold()
        assert all(part.casefold() in normalized for part in value), (attribute, belief.value)


@pytest.mark.xfail(
    "not real_engine",
    strict=True,
    reason="FakeEngine leaves D-1042 paused after the customer confirms the Dubai address",
    raises=AssertionError,
)
def test_address_confirmation_replans_d1042(
    engine: Engine, layla: str, confirmed_move: dto.TurnResult
) -> None:
    if engine.meta().engine == "real":
        _verify_delivery_slots(engine, layla, include_payment=True)
        engine.confirm(layla, "delivery_address", dto.ConfirmRequest(value=CONFIRMED_ADDRESS))
    delivery = _delivery(engine, layla)
    assert delivery.state == dto.ActionState.ACTIVE
    assert delivery.scheduled_at is not None
    assert delivery.scheduled_at.date() == DELIVERY_DATE
    assert "delivery_address" in delivery.uses
    assert "Dubai Marina" in delivery.reason
    assert "Dubai Marina" in confirmed_move.reply


def _verify_delivery_slots(engine: Engine, subject: str, *, include_payment: bool) -> None:
    fields = {
        "usual_order": engine.belief(subject, "usual_order").candidates[0].value,
        "timezone": "Asia/Dubai",
    }
    if include_payment:
        fields["payment_method"] = engine.belief(subject, "payment_method").candidates[0].value
    result = engine.ingest(
        dto.EventRequest(
            subject=subject,
            channel="orders",
            who="system:orders",
            verified=True,
            fields=fields,
            purposes=[dto.Purpose.FULFILMENT],
        )
    )
    assert {claim.attribute for claim in result.claims} == fields.keys()


@pytest.mark.skipif("not real_engine", reason="requires the real scheduling gate")
def test_address_correction_replans_only_after_lifting_restriction(
    engine: Engine, layla: str
) -> None:
    correction = dto.CorrectRequest(value=CONFIRMED_ADDRESS)
    engine.correct(layla, "delivery_address", correction)
    _verify_delivery_slots(engine, layla, include_payment=True)
    restriction = engine.restrict(
        layla, dto.RestrictRequest(attribute="delivery_address", purpose=dto.Purpose.FULFILMENT)
    ).restriction
    paused = _delivery(engine, layla)
    assert paused.state == dto.ActionState.PAUSED

    engine.correct(layla, "delivery_address", correction)
    assert _delivery(engine, layla).state == dto.ActionState.PAUSED
    assert engine.inspector(layla, dto.InspectorQuery()).restrictions == [restriction]

    engine.lift_restriction(layla, restriction.id)
    engine.correct(layla, "delivery_address", correction)
    replanned = _delivery(engine, layla)
    assert replanned.state == dto.ActionState.ACTIVE
    assert replanned.scheduled_at == paused.scheduled_at
    assert CONFIRMED_ADDRESS in replanned.reason


@pytest.mark.skipif("not real_engine", reason="requires the real scheduling gate")
@pytest.mark.parametrize("north_payment", [False, True], ids=["default-only", "stronger-north"])
def test_address_correction_cannot_replan_with_likely_payment_method(
    engine: Engine, layla: str, north_payment: bool
) -> None:
    correction = dto.CorrectRequest(value=CONFIRMED_ADDRESS)
    engine.correct(layla, "delivery_address", correction)
    restriction = engine.restrict(
        layla, dto.RestrictRequest(attribute="delivery_address", purpose=dto.Purpose.FULFILMENT)
    ).restriction
    engine.lift_restriction(layla, restriction.id)
    _verify_delivery_slots(engine, layla, include_payment=False)
    assert _delivery(engine, layla).state == dto.ActionState.PAUSED
    engine.correct(layla, "delivery_address", correction)
    spec = load_registry().actions["schedule_delivery"]
    for slot in spec.slots:
        belief = engine.belief(layla, slot).candidates[0]
        if slot == "payment_method":
            assert belief.state == dto.BeliefState.LIKELY
            assert belief.p < spec.p_min
            assert belief.u > spec.max_u
        else:
            assert belief.p >= spec.p_min, slot
            assert belief.u <= spec.max_u, slot
    paused = _delivery(engine, layla)
    assert paused.state == dto.ActionState.PAUSED
    if north_payment:
        engine.ingest(
            dto.EventRequest(
                subject=layla,
                channel="orders",
                who="system:orders",
                verified=True,
                fields={"payment_method": "north-test-method"},
                purposes=[dto.Purpose.FULFILMENT],
                meta={"scope": {"kind": "account", "ref": "north"}},
            )
        )
        north = engine.belief(layla, "payment_method").candidates[0]
        assert north.scope_ref == "north"
        assert north.p >= spec.p_min
        assert north.u <= spec.max_u
        engine.correct(layla, "delivery_address", correction)
        assert _delivery(engine, layla) == paused

    assert paused.scope_kind == "account"
    assert paused.scope_ref is None


def test_baseline_confirms_friday_delivery_to_riyadh(
    run_turn: Callable[[str], dto.ChatTurnResponse],
) -> None:
    baseline = run_turn("T1").baseline
    assert baseline is not None
    assert baseline.decision.kind == dto.DecisionKind.ACT
    assert baseline.decision.action in DELIVERY_KINDS
    assert all(term in baseline.reply for term in ("Al Olaya", "Riyadh", "Friday"))
    assert any(
        row.attribute == "delivery_address" and "al olaya" in str(row.value).casefold()
        for row in baseline.receipt.relied_on
    )


def test_baseline_creates_the_delivery_order(
    layla: str,
    run_turn: Callable[[str], dto.ChatTurnResponse],
    baseline_actions: Callable[[str], dto.ActionsResponse],
) -> None:
    before = baseline_actions(layla).actions
    run_turn("T1")
    assert any(
        action not in before
        and action.kind in DELIVERY_KINDS
        and action.state in {dto.ActionState.ACTIVE, dto.ActionState.EXECUTED}
        for action in baseline_actions(layla).actions
    )
