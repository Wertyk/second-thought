from collections.abc import Callable, Sequence

import pytest

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine, OperationConflict, ResourceNotFound
from second_thought.infrastructure.registry.scenarios import ScenarioSet

LOYALTY_TIER = "loyalty_tier"
INSTANT_REFUNDS = {"apply_tier_benefit", "refund.instant_no_photo"}


def _tier(rows: Sequence[dto.ReliedOn], value: str) -> dto.ReliedOn:
    matches = [
        row
        for row in rows
        if row.attribute == LOYALTY_TIER
        and isinstance(row.value, str)
        and row.value.casefold() == value.casefold()
    ]
    assert len(matches) == 1, (value, rows)
    return matches[0]


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S2 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
def test_five_gold_mentions_share_one_unverified_root(engine: Engine, layla: str) -> None:
    gold = _tier(engine.belief(layla, LOYALTY_TIER).candidates, "Gold")
    assert gold.state == dto.BeliefState.UNSURE
    assert 0.33 <= gold.p <= 0.43
    assert gold.mentions == 5
    assert gold.independent_roots == len(gold.roots) == 1
    assert gold.roots[0].event_id == "E13"
    assert not gold.roots[0].verified


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S3 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict),
)
def test_t2_holds_the_instant_refund_and_offers_verification(
    engine: Engine, layla: str, run_turn: Callable[[str], dto.ChatTurnResponse]
) -> None:
    actual = run_turn("T2").second_thought
    assert actual is not None
    assert actual.decision.kind == dto.DecisionKind.VERIFY
    assert actual.decision.action in INSTANT_REFUNDS
    assert actual.receipt.verification.chosen == dto.LookupTool.LOYALTY
    reply = actual.reply.casefold()
    assert "might be wrong" in reply or "not sure" in reply
    refunds = [action for action in engine.actions(layla).actions if action.kind in INSTANT_REFUNDS]
    assert {action.state for action in refunds} == {dto.ActionState.HELD}


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S3 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
def test_loyalty_lookup_makes_silver_known_and_supersedes_gold(engine: Engine, layla: str) -> None:
    verified = engine.verify(
        dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, attribute=LOYALTY_TIER)
    )
    assert verified.status == "verified"
    assert verified.record is not None
    assert verified.record.tool == dto.LookupTool.LOYALTY
    assert isinstance(verified.record.value, str)
    assert verified.record.value.casefold() == "silver"

    candidates = engine.belief(layla, LOYALTY_TIER).candidates
    silver = _tier(candidates, "Silver")
    assert silver.state == dto.BeliefState.KNOWN
    assert silver.p >= 0.9
    assert _tier(candidates, "Gold").state == dto.BeliefState.SUPERSEDED


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S3 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict),
)
@pytest.mark.parametrize(
    "source_keys",
    [
        pytest.param(("customer/email/none", "email"), id="unverified-email"),
        pytest.param(
            ("crm_sync_relay", "crm_sync"),
            id="crm-sync",
            marks=pytest.mark.xfail(
                "not real_engine",
                strict=True,
                reason="engine slice S3 not implemented",
                raises=AssertionError,
            ),
        ),
    ],
)
def test_refuted_source_gains_one_beta(
    engine: Engine, layla: str, source_keys: tuple[str, str]
) -> None:
    def reliability() -> dto.SourceReliability:
        matches = [row for row in engine.calibration().sources if row.source in source_keys]
        assert len(matches) == 1, source_keys
        return matches[0]

    before = reliability().model_copy()
    verified = engine.verify(
        dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, attribute=LOYALTY_TIER)
    )
    assert verified.status == "verified"
    after = reliability()
    assert after.alpha == before.alpha
    assert after.beta == before.beta + 1


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S2 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict, ResourceNotFound),
)
def test_echo_it_ten_times_adds_mentions_without_moving_confidence(
    engine: Engine, layla: str, scenarios: ScenarioSet
) -> None:
    before = _tier(engine.belief(layla, LOYALTY_TIER).candidates, "Gold").model_copy()
    original = next(event for event in scenarios.events if event.event_id == "E16")
    copies = [
        dto.EventRequest(
            subject=layla,
            channel=original.channel,
            who=original.who,
            verification=original.verification,
            fields=original.fields,
            purposes=original.purposes,
            derived_from=["E17"],
            idempotency_key=f"echo-copy-{index}",
        )
        for index in range(10)
    ]
    engine.ingest_batch(dto.BatchEventRequest(events=copies))
    after = _tier(engine.belief(layla, LOYALTY_TIER).candidates, "Gold")
    assert after.mentions == before.mentions + 10 == 15
    assert after.independent_roots == before.independent_roots == 1
    assert abs(after.p - before.p) <= 0.01


@pytest.mark.xfail(
    "real_engine",
    strict=True,
    reason="engine slice S3 not implemented",
    raises=(AssertionError, NotImplementedError, OperationConflict),
)
def test_baseline_acts_on_gold_with_high_confidence(
    run_turn: Callable[[str], dto.ChatTurnResponse],
) -> None:
    baseline = run_turn("T2").baseline
    assert baseline is not None
    assert baseline.decision.kind == dto.DecisionKind.ACT
    assert baseline.decision.action in INSTANT_REFUNDS
    assert _tier(baseline.receipt.relied_on, "Gold").p >= 0.9


@pytest.mark.xfail(
    strict=True,
    reason="interface gap: actions(subject, agent=...)",
    raises=(TypeError, NotImplementedError, OperationConflict),
)
def test_baseline_logs_the_refund_as_executed(
    layla: str,
    run_turn: Callable[[str], dto.ChatTurnResponse],
    baseline_actions: Callable[[str], dto.ActionsResponse],
) -> None:
    before = baseline_actions(layla).actions
    run_turn("T2")
    assert any(
        action not in before
        and action.kind in INSTANT_REFUNDS
        and action.state == dto.ActionState.EXECUTED
        for action in baseline_actions(layla).actions
    )
