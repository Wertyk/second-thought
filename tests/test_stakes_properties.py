"""Property tests across dependency graphs and stake thresholds."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Literal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.turns import RecordSnapshot
from second_thought.application.use_cases.decide_action import DecideAction, GateRequest
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.application.use_cases.run_eval import Policy
from second_thought.bootstrap import build_eval_engine
from second_thought.domain.model.registry import DependencySpec
from second_thought.domain.services.beliefs import project_slot
from second_thought.domain.services.cascade import cascade
from second_thought.domain.services.provenance import ClaimOrigin, ClaimSlot, Provenance
from second_thought.domain.services.stakes import MAX_BRANCHES, branch_outcomes
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sor.simulator import SQLiteRecordSimulator
from second_thought.infrastructure.sqlite.database import SQLiteDatabase

_REGISTRY = load_registry()
_NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
_SLOT = "delivery_address"
_SUBJECT = "example-test-customer"
_NODES = tuple(str(i) for i in range(7))
_EDGE = st.tuples(
    st.sampled_from(_NODES),
    st.sampled_from(_NODES),
    st.sampled_from(("hard", "soft")),
)
type Edge = tuple[str, str, Literal["hard", "soft"]]


@given(
    edges=st.lists(_EDGE, max_size=25, unique=True),
    fresh=st.sets(st.sampled_from(_NODES)),
    limit=st.integers(1, 7),
)
def test_cascade_terminates_within_reachable_unshielded_paths(
    edges: list[Edge],
    fresh: set[str],
    limit: int,
) -> None:
    specs = {
        node: replace(
            _REGISTRY.attributes[_SLOT],
            depends_on=tuple(
                DependencySpec(parent, kind, "any")
                for parent, child, kind in edges
                if child == node
            ),
        )
        for node in _NODES
    }
    # Enumerate admissible simple paths independently of the BFS.
    paths = [("0",)]
    reachable = {}
    for path in paths:
        for parent, child, kind in edges:
            if parent != path[-1] or child in fresh or child in path:
                continue
            if len(path) > min(limit, 3) or (kind == "soft" and len(path) != 1):
                continue
            reachable[child] = min(reachable.get(child, len(path)), len(path))
            if kind == "hard":
                paths.append((*path, child))
    actual = cascade(
        specs,
        "0",
        "value_change",
        country_changed=True,
        shielded=fresh.__contains__,
        max_depth=limit,
    )
    assert actual == reachable
    assert actual.keys().isdisjoint(fresh)
    assert all(1 <= depth <= 3 for depth in actual.values())


@given(st.integers(2, 8), st.booleans())
def test_soft_edges_are_one_hop_and_fresh_children_shield_subtrees(
    size: int,
    shield: bool,
) -> None:
    specs = {
        str(index): replace(
            _REGISTRY.attributes[_SLOT],
            depends_on=(DependencySpec(str(index - 1), "soft" if index == 1 else "hard", "any"),),
        )
        for index in range(1, size)
    }
    assert cascade(
        specs,
        "0",
        "announced_change",
        country_changed=True,
        shielded=lambda child: shield and child == "1",
    ) == ({} if shield else {"1": 1})
    specs["1"] = replace(specs["1"], depends_on=(DependencySpec("0", "hard", "any"),))
    assert (
        cascade(
            specs, "0", "value_change", country_changed=True, shielded=lambda child: child == "1"
        )
        == {}
    )


@pytest.fixture(scope="module")
def simulator(tmp_path_factory: pytest.TempPathFactory) -> SQLiteRecordSimulator:
    path: Path = tmp_path_factory.mktemp("stake-gate") / "session.db"
    db = SQLiteDatabase(path)
    simulator = SQLiteRecordSimulator(db, SQLiteKeyVault(db, bytes(range(32))))
    simulator.upsert(
        RecordSnapshot(
            dto.SoRRecord(
                tool=dto.LookupTool.CRM,
                subject=_SUBJECT,
                attribute=_SLOT,
                value="Example Building 1",
            ),
            _NOW,
            _NOW,
        )
    )
    return simulator


def _gate(
    simulator: SQLiteRecordSimulator,
    p_min: float,
    rows: list[dto.ReliedOn],
    *,
    crm: bool = True,
) -> dto.DecisionKind:
    spec = replace(_REGISTRY.actions["ship_order"], p_min=p_min)
    registry = replace(_REGISTRY, actions={**_REGISTRY.actions, "ship_order": spec})
    gate = DecideAction(registry, simulator)
    return gate.run(
        GateRequest(
            "ship_order",
            dto.Purpose.FULFILMENT,
            {_SLOT: rows},
            _SUBJECT if crm else "no-crm",
            _NOW,
        )
    ).decision.kind


def _address(hedges: list[Literal["certain", "probable", "tentative"]]) -> dto.ReliedOn:
    claims = [
        ClaimOrigin(
            str(index),
            ClaimSlot(_SLOT, b"address", "self"),
            Provenance(str(index), "sor", "verified", "sor:crm", _NOW),
            hedge,
        )
        for index, hedge in enumerate(hedges)
    ]
    projected = project_slot(
        claims,
        _REGISTRY,
        _REGISTRY.attributes[_SLOT],
        now=_NOW,
        base_rates={},
        invalidations={},
    ).candidates[0]
    return dto.ReliedOn(
        attribute=_SLOT,
        value="Example Building 1",
        state=dto.BeliefState(projected.state),
        b=projected.b,
        d=projected.d,
        u=projected.u,
        a=projected.a,
        p=projected.p,
        mentions=projected.mentions,
        independent_roots=len(projected.roots),
        roots=[
            dto.EvidenceRoot(
                id=item.claim.provenance.root_id,
                event_id=item.claim.claim_id,
                who="test record",
                channel="lookup_crm",
                kind="sor",
                basis="verified",
                observed_at=_NOW,
                verified=True,
                weight=item.mass / (item.mass + 2),
            )
            for item in projected.roots
        ],
        freshness=dto.Freshness(age_days=0, half_life_days=365),
        flags=[],
        purpose_ok=True,
        would_change_my_mind=[],
    )


_PROBABILITY = st.floats(0.0, 1.0, allow_nan=False)
_HEDGE = st.sampled_from(("certain", "probable", "tentative"))
_NEEDED = {dto.DecisionKind.ASK, dto.DecisionKind.VERIFY}


@given(hedges=st.lists(_HEDGE, min_size=1, max_size=8), first=_PROBABILITY, second=_PROBABILITY)
def test_increasing_p_min_cannot_promote_ask_or_verify_to_act(
    simulator: SQLiteRecordSimulator,
    hedges: list[Literal["certain", "probable", "tentative"]],
    first: float,
    second: float,
) -> None:
    belief = _address(hedges)
    # Include the 1.0 threshold and compare two real decisions with the same evidence.
    lower, upper = sorted((first, second))
    for crm in (False, True):
        if _gate(simulator, lower, [belief], crm=crm) in _NEEDED:
            assert _gate(simulator, upper, [belief], crm=crm) != dto.DecisionKind.ACT


@given(hedges=st.lists(_HEDGE, min_size=1, max_size=8), extra=_HEDGE, threshold=_PROBABILITY)
def test_agreeing_independent_support_cannot_turn_act_into_ask_or_verify(
    simulator: SQLiteRecordSimulator,
    hedges: list[Literal["certain", "probable", "tentative"]],
    extra: Literal["certain", "probable", "tentative"],
    threshold: float,
) -> None:
    before, after = _address(hedges), _address([*hedges, extra])
    assert after.independent_roots == before.independent_roots + 1
    if _gate(simulator, threshold, [before]) == dto.DecisionKind.ACT:
        assert _gate(simulator, threshold, [after]) not in _NEEDED


_ORDER_VALUE: JsonValue = {"items": [{"sku": "plain-oat-biscuits", "quantity": 2}]}


def _order_replay_engine(tmp_path: Path, policy: Policy) -> LedgerEngine:
    engine = build_eval_engine(
        tmp_path / "order.db",
        _NOW,
        [],
        _REGISTRY,
        policy=policy,
        fixture_id="order-replay",
    )
    engine.ingest(
        dto.EventRequest(
            subject=_SUBJECT,
            channel="whatsapp",
            purposes=[dto.Purpose.FULFILMENT],
            fields={"usual_order": _ORDER_VALUE},
        )
    )
    return engine


def test_naive_replay_keeps_original_structured_order_draft(tmp_path: Path) -> None:
    engine = _order_replay_engine(tmp_path, "naive")
    turn = engine.chat_turn(
        dto.ChatTurnRequest(
            subject=_SUBJECT,
            channel="whatsapp",
            text="What is my usual order?",
            purpose=dto.Purpose.FULFILMENT,
            agents=[dto.Agent.BASELINE],
        )
    ).baseline
    assert turn is not None
    assert turn.reply == "Usual order: {'items': [{'sku': 'plain-oat-biscuits', 'quantity': 2}]}."


def test_reorder_branch_and_confirmed_action_keep_original_reason(tmp_path: Path) -> None:
    engine = _order_replay_engine(tmp_path, "second-thought")
    request = dto.ChatTurnRequest(
        subject=_SUBJECT,
        channel="whatsapp",
        text="Reorder please.",
        purpose=dto.Purpose.FULFILMENT,
        agents=[dto.Agent.SECOND_THOUGHT],
    )
    reason = "reorder: {'items': [{'sku': 'plain-oat-biscuits', 'quantity': 2}]}"
    pending = engine.chat_turn(request).second_thought
    assert pending is not None
    assert pending.decision.kind == dto.DecisionKind.ASK
    assert [branch.outcome for branch in pending.receipt.branches] == [reason, "unknown"]

    engine.confirm(request.subject, "usual_order", dto.ConfirmRequest(value=_ORDER_VALUE))
    confirmed = engine.chat_turn(request).second_thought
    assert confirmed is not None
    assert confirmed.decision.kind == dto.DecisionKind.ACT
    (action,) = engine.actions(request.subject).actions
    assert action.reason == reason


def test_distinct_orders_with_identical_wording_still_require_confirmation(
    simulator: SQLiteRecordSimulator,
) -> None:
    items = [
        {"quantity": 1, "unit": "kg", "product": "Khalas dates"},
        {"quantity": 2, "product": "Arabic coffee with cardamom"},
    ]
    label = "1 kg Khalas dates and 2 Arabic coffee with cardamom"
    orders = [{"items": items}, {"items": [label]}]
    candidates = [
        dto.ReliedOn(
            attribute="usual_order",
            value=order,
            state=dto.BeliefState.UNSURE,
            b=0.45,
            d=0.45,
            u=0.1,
            a=0.5,
            p=0.5,
            mentions=1,
            independent_roots=1,
            roots=[],
            freshness=dto.Freshness(age_days=0, half_life_days=60),
            flags=[],
            purpose_ok=True,
            would_change_my_mind=[],
        )
        for order in orders
    ]
    result = DecideAction(_REGISTRY, simulator).run(
        GateRequest("reorder", dto.Purpose.FULFILMENT, {"usual_order": candidates}, _SUBJECT, _NOW)
    )
    assert [row.assignment["usual_order"] for row in result.branches] == orders
    assert [row.outcome for row in result.branches] == [f"reorder: {order}" for order in orders]
    assert not result.invariant
    assert result.decision.kind == dto.DecisionKind.ASK


def test_branch_limit_cannot_hide_a_distinct_outcome() -> None:
    def evaluate(values: object) -> str:
        return "same" if values != {"0": 3, "1": 3, "2": 3, "3": 3} else "different"

    result = branch_outcomes({str(i): range(4) for i in range(4)}, evaluate)
    assert len(result.rows) == MAX_BRANCHES
    assert not result.invariant
