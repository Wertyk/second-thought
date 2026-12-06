"""Property tests for root independence, ageing, and ledger-prefix projection."""

import sqlite3
from base64 import b64encode
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from second_thought.application import dto
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import build_runtime
from second_thought.domain.model.registry import AttributeSpec, RootKind, SourceSpec
from second_thought.domain.services.beliefs import Candidate, project_slot, source_opinion
from second_thought.domain.services.provenance import Basis, ClaimOrigin, ClaimSlot, Provenance
from second_thought.infrastructure.registry.loader import load_registry

NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
REGISTRY = load_registry()
_RANK = {
    "REVOKED": 0,
    "SUPERSEDED": 1,
    "STALE": 2,
    "CONTESTED": 3,
    "UNSURE": 4,
    "LIKELY": 5,
    "KNOWN": 6,
}

type Entry = tuple[int, str, int, Literal[-1, 1], Literal["report", "ends", "plan"]]
_ENTRIES = st.lists(
    st.tuples(
        st.integers(0, 3),
        st.sampled_from(("gold", "silver", "bronze")),
        st.integers(0, 180),
        st.sampled_from((-1, 1)),
        st.sampled_from(("report", "ends", "plan")),
    ),
    min_size=1,
    max_size=12,
)


def _origins(entries: list[Entry], attribute: str) -> list[ClaimOrigin]:
    sources: tuple[tuple[RootKind, str], ...] = (
        ("self", "customer/whatsapp/channel_match"),
        ("sor", "sor:policy"),
        ("derived", "summary_relay"),
        ("sor", "sor:crm"),
    )
    claims = []
    for index, (root, value, age, polarity, timing) in enumerate(entries):
        kind, source = sources[root]
        basis: Basis = "intent" if timing == "plan" else "stated"
        start = NOW + timedelta(days=1 + age % 10) if timing == "plan" else None
        claims.append(
            ClaimOrigin(
                str(index),
                ClaimSlot(attribute, value.encode(), "self", polarity),
                Provenance(str(root), kind, basis, source, NOW - timedelta(days=age)),
                "certain",
                start,
                start + timedelta(days=7) if start is not None else None,
                NOW + timedelta(days=age % 10) if timing == "ends" else None,
            )
        )
    return claims


def _project(
    claims: list[ClaimOrigin], spec: AttributeSpec, as_of: datetime
) -> dict[bytes, Candidate]:
    return {
        item.key: item
        for item in project_slot(
            claims,
            REGISTRY,
            spec,
            now=as_of,
            base_rates={key.encode(): value for key, value in spec.domain.base_rates.items()},
            invalidations={},
        ).candidates
    }


@given(
    entries=_ENTRIES,
    copies=st.integers(1, 12),
    pick=st.integers(0, 100),
    relay=st.lists(
        st.sampled_from(("operator_relay", "summary_relay", "crm_sync_relay")), max_size=6
    ),
)
@settings(max_examples=200)
def test_copies_do_not_change_evidence_or_freshness(
    entries: list[Entry], copies: int, pick: int, relay: list[str]
) -> None:
    attribute = "loyalty_tier"
    spec = REGISTRY.attributes[attribute]
    claims = _origins(entries, attribute)
    parent = claims[pick % len(claims)]
    repeated = [
        replace(
            parent,
            claim_id=f"copy-{index}",
            provenance=replace(
                parent.provenance,
                basis="restated",
                parent_claim_id=parent.claim_id,
                relay_chain=tuple(relay),
            ),
        )
        for index in range(copies)
    ]
    before = _project(claims, spec, NOW)
    after = _project([*claims, *repeated], spec, NOW)
    for key, original in before.items():
        candidate = after[key]
        extra = copies if key == parent.slot.value_key else 0
        assert candidate == replace(original, mentions=original.mentions + extra)


@given(
    entries=_ENTRIES,
    multi=st.booleans(),
    delay=st.integers(0, 120),
    elapsed=st.integers(1, 850),
)
@settings(max_examples=200)
def test_ageing_cannot_improve_b_uncertainty_or_state(
    entries: list[Entry], multi: bool, delay: int, elapsed: int
) -> None:
    attribute = "loyalty_tier" if not multi else "product_preference"
    spec = REGISTRY.attributes[attribute]
    claims = _origins(entries, attribute)
    first = NOW + timedelta(days=delay)
    before = _project(claims, spec, first)
    after = _project(claims, spec, first + timedelta(days=elapsed))
    assert before.keys() == after.keys()
    for key, original in before.items():
        aged = after[key]
        assert aged.b <= original.b + 1e-12
        assert aged.u >= original.u - 1e-12
        assert _RANK[aged.state] <= _RANK[original.state]


def test_a_binding_cap_cannot_make_support_grow_as_a_rival_decays() -> None:
    attribute = "loyalty_tier"
    spec = REGISTRY.attributes[attribute]
    reports = _origins(
        [(0, "gold", 0, 1, "report"), (3, "silver", 0, 1, "report")],
        attribute,
    )
    before = _project(reports, spec, NOW)[b"gold"]
    aged = _project(reports, spec, NOW + timedelta(days=30))[b"gold"]
    assert before.positive == pytest.approx(2 * 0.4 / (1 - 0.4))
    # A cap applied after decay alone keeps gold at 4/3 while silver decays.
    # The resulting b would increase to (4/3) / (4/3 + 5.6 * 2^(-1/3) + 2).
    without_common_decay = (4 / 3) / (4 / 3 + 5.6 * 2 ** (-1 / 3) + 2)
    assert without_common_decay > before.b
    assert aged.b < before.b
    assert aged.u > before.u


def test_conflicts_require_overlap_and_two_credible_assertions() -> None:
    attribute = "home_city"
    spec = REGISTRY.attributes[attribute]
    original, rival = _origins(
        [(0, "gold", 1, 1, "report"), (3, "silver", 0, 1, "report")],
        attribute,
    )

    def conflicts(first: ClaimOrigin, second: ClaimOrigin) -> tuple[tuple[str, str], ...]:
        return project_slot(
            [first, second], REGISTRY, spec, now=NOW, base_rates={}, invalidations={}
        ).conflicts

    assert conflicts(original, rival) == ((original.claim_id, rival.claim_id),)
    assert not conflicts(replace(original, valid_to=NOW), rival)
    assert not conflicts(replace(original, hedge="tentative"), rival)
    assert not conflicts(replace(original, slot=replace(original.slot, polarity=-1)), rival)


def test_multivalued_denials_and_rule_discount() -> None:
    spec = REGISTRY.attributes["product_preference"]
    assert source_opinion(SourceSpec(1, 1)) == (0.0, 0.0, 1.0)
    assert source_opinion(SourceSpec(7, 5)) == pytest.approx((0.5, 1 / 3, 1 / 6))
    claims = _origins(
        [(0, "gold", 0, 1, "report"), (3, "gold", 0, -1, "report"), (1, "silver", 0, 1, "report")],
        "product_preference",
    )
    before = _project(claims, spec, NOW)
    assert before[b"gold"] == _project(claims[:2], spec, NOW)[b"gold"]
    assert before[b"gold"].d > 0
    assert before[b"silver"].d == 0
    inference = replace(
        claims[0],
        provenance=replace(
            claims[0].provenance,
            basis="inferred",
            relay_chain=("operator_relay", "inference_rule"),
        ),
    )
    predicted = _project([inference], spec, NOW)[b"gold"]
    assert predicted.b == pytest.approx((39 / 43) * (18 / 21) * (5 / 9))


def _projection_rows(path: Path) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    with (
        closing(sqlite3.connect(path)) as db,
        closing(sqlite3.connect(path.with_suffix(".baseline.db"))) as baseline,
    ):
        return (
            cast(
                "list[tuple[object, ...]]",
                db.execute("SELECT * FROM beliefs ORDER BY belief_id").fetchall(),
            ),
            cast(
                "list[tuple[object, ...]]",
                baseline.execute(
                    """SELECT subject_id, attribute, event_id, value_key FROM baseline_documents
                    WHERE attribute IS NOT NULL ORDER BY document_id"""
                ).fetchall(),
            ),
        )


@given(
    values=st.lists(
        st.tuples(st.sampled_from(("Riyadh", "Jeddah", "Dubai")), st.booleans()),
        min_size=2,
        max_size=8,
    ),
    cut=st.integers(1, 30),
)
@settings(max_examples=25, deadline=None)
def test_asof_prefix_and_incremental_projection_match_rebuild(
    values: list[tuple[str, bool]], cut: int
) -> None:
    attribute, subject = "home_city", "test-customer"
    prefix_index = 1 + cut % (len(values) - 1)
    with TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as environment:
        environment.setenv("DATA_DIR", directory)
        environment.setenv("DEMO_NOW", NOW.isoformat())
        environment.setenv("ST_MASTER_KEY", b64encode(bytes(range(32))).decode())
        engine = build_runtime("real").engine
        assert isinstance(engine, LedgerEngine)
        prefix = None
        cutoff = NOW + timedelta(seconds=prefix_index)
        for index, (value, customer) in enumerate(values, 1):
            engine.clock(dto.ClockRequest(advance_seconds=1))
            engine.ingest(
                dto.EventRequest(
                    subject=subject,
                    event_id=f"event-{index}",
                    verified=True,
                    channel="whatsapp" if customer else "crm_import",
                    who="customer" if customer else "system:crm",
                    fields={attribute: value},
                )
            )
            if index == prefix_index:
                prefix = engine.as_of(subject, dto.AsOfQuery(attribute=attribute)).belief
        assert prefix is not None
        assert (
            engine.as_of(
                subject,
                dto.AsOfQuery(
                    attribute=attribute,
                    valid_at=cutoff,
                    tx_at=cutoff,
                ),
            ).belief
            == prefix
        )

        database = Path(directory) / "sessions" / "default.st.db"
        incremental = _projection_rows(database)
        assert incremental[0]
        assert incremental[1]
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("DELETE FROM beliefs")
        environment.setenv("DEMO_NOW", (NOW + timedelta(seconds=len(values))).isoformat())
        rebuilt = build_runtime("real").engine
        assert isinstance(rebuilt, LedgerEngine)
        assert _projection_rows(database) == incremental
        assert rebuilt.baseline_fact(subject, attribute) == engine.baseline_fact(subject, attribute)


def test_projection_separates_supporting_and_opposing_roots() -> None:
    spec = REGISTRY.attributes["home_city"]
    positive, negative = _origins(
        [(0, "Riyadh", 0, 1, "report"), (3, "Riyadh", 0, -1, "report")], "home_city"
    )
    opinion = _project([positive, negative], spec, NOW)[b"Riyadh"]
    assert opinion.d > 0
    assert [item.claim for item in opinion.roots] == [positive]
    assert [item.claim for item in opinion.opposing_roots] == [negative]


def test_projection_contests_a_registered_announcement_until_independent_support() -> None:
    spec = REGISTRY.attributes["home_city"]
    current, plan, later = _origins(
        [(0, "Riyadh", 4, 1, "report"), (0, "Dubai", 2, 1, "plan"), (1, "Riyadh", 1, 1, "report")],
        "home_city",
    )

    def project(reports: list[ClaimOrigin], *, order: bool) -> str:
        result = project_slot(
            reports,
            REGISTRY,
            spec,
            now=NOW,
            base_rates={},
            invalidations={},
            announced_changes=frozenset({plan.claim_id}),
            action_derived=frozenset({later.claim_id}) if order else frozenset(),
        )
        return next(row.state for row in result.candidates if row.key == b"Riyadh")

    assert project([current, plan], order=False) == "CONTESTED"
    assert project([current, plan, later], order=True) == "CONTESTED"
    assert project([current, plan, later], order=False) == "KNOWN"
