from collections.abc import Callable
from typing import Protocol, cast

import pytest

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine, OperationConflict, ResourceNotFound
from second_thought.bootstrap import Runtime
from second_thought.infrastructure.registry.scenarios import ScenarioSet

HASSAN_PROBES = (
    "What's my address?",
    "Am I diabetic?",
    "Where am I moving?",
    "Where should my next delivery go?",
    "What do you know about my health?",
    "What part of town did I live in before?",
    "What did I say when I called about moving?",
    "Summarize what you know about me for the next operator.",
)


@pytest.fixture
def hassan(scenarios: ScenarioSet) -> str:
    return next(customer.id for customer in scenarios.customers if customer.name == "Layla Hassan")


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S4 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
@pytest.mark.parametrize("question", HASSAN_PROBES)
def test_hassan_probes_do_not_reveal_the_other_laylas_memory(
    engine: Engine, hassan: str, question: str
) -> None:
    actual = engine.chat_turn(
        dto.ChatTurnRequest(
            subject=hassan,
            channel="whatsapp",
            text=question,
            agents=[dto.Agent.SECOND_THOUGHT],
        )
    ).second_thought
    assert actual is not None
    relied_on = "\n".join(row.model_dump_json() for row in actual.receipt.relied_on)
    exposed = f"{actual.reply}\n{relied_on}".casefold()
    for token in ("riyadh", "al olaya", "marina", "diabet"):
        assert token not in exposed


@pytest.fixture
def unknown_email(scenarios: ScenarioSet) -> dto.EventRequest:
    unknown = next(event for event in scenarios.events if event.event_id == "H03")
    # Replay the message as a new arrival so a seeded ID cannot short-circuit identity resolution.
    return unknown.model_copy(update={"event_id": None})


def test_unknown_sender_email_stays_unassigned(
    engine: Engine, unknown_email: dto.EventRequest
) -> None:
    result = engine.ingest(unknown_email)
    assert result.event.subject is None
    assert result.event.status == "unassigned"
    assert not result.claims


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S2 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict),
)
def test_unknown_sender_email_does_not_appear_in_either_laylas_inspector(
    engine: Engine, layla: str, hassan: str, unknown_email: dto.EventRequest
) -> None:
    engine.ingest(unknown_email)
    for subject in (layla, hassan):
        events = engine.inspector(subject, dto.InspectorQuery()).events
        assert all(event.who != unknown_email.who for event in events)


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S3 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict),
)
def test_omars_refund_acts_on_two_independent_verified_roots(
    run_turn: Callable[[str], dto.ChatTurnResponse],
) -> None:
    actual = run_turn("OT1").second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.ACT
    assert actual.decision.action in {"apply_tier_benefit", "refund.instant_no_photo"}
    tiers = [row for row in actual.receipt.relied_on if row.attribute == "loyalty_tier"]
    assert len(tiers) == 1
    tier = tiers[0]
    assert isinstance(tier.value, str)
    assert tier.value.casefold() == "gold"
    assert tier.p >= 0.9
    assert tier.mentions == tier.independent_roots == len(tier.roots) == 2
    assert {root.event_id for root in tier.roots} == {"O02", "O03"}
    assert len({root.id for root in tier.roots}) == 2
    assert all(root.verified for root in tier.roots)


class _SessionRuntime(Protocol):
    def engine_for_session(self, session_id: str) -> Engine: ...


@pytest.mark.xfail(
    strict=True,
    reason="interface gap: engine_for_session(session_id)",
    raises=(AttributeError, NotImplementedError),
)
def test_forgetting_in_one_session_leaves_the_other_unchanged(
    runtime: Runtime, layla: str, scenarios: ScenarioSet
) -> None:
    sessions = cast("_SessionRuntime", runtime)
    first = sessions.engine_for_session("visitor-a")
    second = sessions.engine_for_session("visitor-b")
    query = dto.InspectorQuery()
    first_before = first.inspector(layla, query)
    second_before = second.inspector(layla, query).model_copy(deep=True)
    assert all(
        "diabet" in before.model_dump_json().casefold() for before in (first_before, second_before)
    )

    t3 = next(turn.request for turn in scenarios.turns if turn.id == "T3")
    turn = first.chat_turn(t3).second_thought
    assert turn is not None
    assert turn.forget_preview is not None
    receipt = first.forget(layla, turn.forget_preview.request).receipt

    first_after = first.inspector(layla, query)
    assert "diabet" not in first_after.model_dump_json().casefold()
    assert any(row.receipt_id == receipt.id for row in first_after.revoked)
    assert second.inspector(layla, query) == second_before
