"""Golden opinions and projection integration through the real engine."""

import asyncio
import sqlite3
from base64 import b64encode
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.use_cases.engine import OperationConflict
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import build_runtime
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.infrastructure.sqlite.database import to_millis
from second_thought.interfaces.http.app import create_app

NOW = datetime.fromisoformat("2026-12-06T09:00:00+03:00")
LAYLA = "C-1001"
POLICY = "policy:SA/web"


@pytest.fixture
def database_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEMO_NOW", NOW.isoformat())
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(bytes(range(32))).decode())
    monkeypatch.setenv("ENGINE", "real")
    return tmp_path / "sessions" / "default.st.db"


@pytest.fixture
def engine(database_path: Path) -> LedgerEngine:
    assert not database_path.exists()
    engine = build_runtime("real").engine
    assert isinstance(engine, LedgerEngine)
    return engine


def _event(  # noqa: PLR0913
    name: str,
    attribute: str,
    value: JsonValue,
    *,
    observed: datetime = NOW,
    subject: str = LAYLA,
    channel: str = "whatsapp",
    who: str = "customer",
    verified: bool = True,
    **kwargs: JsonValue,
) -> dto.EventRequest:
    return dto.EventRequest.model_validate(
        {
            "event_id": name,
            "subject": subject,
            "channel": channel,
            "who": who,
            "verified": verified,
            "observed_at": observed,
            "fields": {attribute: value},
            **kwargs,
        }
    )


def test_seeded_full_name_and_given_name_support_one_preferred_name(engine: LedgerEngine) -> None:
    engine.import_events(load_scenarios().imports)
    inspector = engine.inspector(LAYLA, dto.InspectorQuery())
    (name,) = inspector.groups["identity.name"]
    assert name.value == "Layla"
    assert name.state != dto.BeliefState.CONTESTED
    assert name.mentions == name.independent_roots == 2
    assert {root.event_id for root in name.roots} == {"E01", "E02"}
    before_intro = datetime.fromisoformat("2026-10-02T00:00:00+03:00")
    historical = engine.as_of(
        LAYLA,
        dto.AsOfQuery(attribute="preferred_name", valid_at=before_intro, tx_at=before_intro),
    )
    assert historical.belief is not None
    assert historical.belief.value == "Layla Al-Harbi"

    graph = engine.graph(LAYLA, dto.GraphQuery())
    claims = {
        node.data.id: node.data.claim.value
        for node in graph.nodes
        if node.data.claim is not None and node.data.claim.attribute == "preferred_name"
    }
    assert set(claims.values()) == {"Layla", "Layla Al-Harbi"}
    assert {
        edge.data.source
        for edge in graph.edges
        if edge.data.type == "supports" and edge.data.target == name.id
    } == claims.keys()
    assert not any(
        edge.data.type == "contradicts"
        and edge.data.source in claims
        and edge.data.target in claims
        for edge in graph.edges
    )


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (("Mira Nova", "MIRA", "Sana"), {"MIRA", "Sana"}),
        (("Mira Nova", "Mira Silva", "Mira"), {"Mira Nova", "Mira Silva", "Mira"}),
        (("Mirabel", "Mira"), {"Mirabel", "Mira"}),
    ],
)
def test_preferred_name_projection_only_joins_unambiguous_token_prefixes(
    engine: LedgerEngine, names: tuple[str, ...], expected: set[str]
) -> None:
    for index, value in enumerate(names):
        engine.ingest(
            _event(
                f"synthetic-name-{index}",
                "preferred_name",
                value,
                subject="C-synthetic-names",
                channel="crm_import" if index == 0 else "whatsapp",
                who="system:crm-migration" if index == 0 else "customer",
            )
        )
    candidates = engine.belief("C-synthetic-names", "preferred_name").candidates
    assert {belief.value for belief in candidates} == expected


def test_gold_echo_and_naive_projection(engine: LedgerEngine) -> None:
    first = NOW - timedelta(days=30)
    echoes = [
        event.model_copy(update={"observed_at": first + timedelta(hours=index)})
        for index, event in enumerate(
            event
            for event in load_scenarios().events
            if event.event_id in {"E13", "E14", "E15", "E16", "E17"}
        )
    ]
    # Relays retain the first observation, even when the relay itself is newer.
    requests = dto.BatchEventRequest(events=echoes)
    engine.ingest_batch(requests)
    engine.ingest_batch(requests)
    response = engine.belief(LAYLA, "loyalty_tier")
    (gold,) = response.candidates
    assert gold.value == "gold"
    assert gold.mentions == len(response.evidence) == 5
    assert gold.independent_roots == 1
    assert gold.state == dto.BeliefState.UNSURE
    assert gold.p == pytest.approx(0.394674, abs=1e-6)
    assert 0.33 <= gold.p <= 0.43
    assert (gold.b + gold.d + gold.u, gold.a, gold.freshness.age_days) == pytest.approx(
        (1, 0.1, 30)
    )
    (root,) = gold.roots
    assert (root.event_id, root.kind, root.basis, root.channel, root.verified) == (
        "E13",
        "self",
        "stated",
        "email",
        False,
    )
    assert root.who == echoes[0].who
    assert root.observed_at == first
    assert root.weight == pytest.approx(gold.b)

    baseline = engine.baseline_fact(LAYLA, "loyalty_tier")
    assert baseline is not None
    assert (baseline.value, baseline.event_id, baseline.mentions) == ("gold", "E17", 5)
    assert baseline.confidence == 0.96875


def test_address_opinion_before_and_after_move_call(
    engine: LedgerEngine, database_path: Path
) -> None:
    when = datetime.fromisoformat("2026-11-21T16:39:59+03:00")
    scenarios = load_scenarios()
    engine.import_events(scenarios.imports)
    address = next(
        event.fields["delivery_address"] for event in scenarios.events if event.event_id == "E01"
    )

    cutoff = engine.as_of(
        LAYLA,
        dto.AsOfQuery(
            attribute="delivery_address",
            valid_at=when,
            tx_at=when,
        ),
    )
    before = cutoff.belief
    assert before is not None
    assert before.value == address
    assert before.independent_roots == 2
    assert {root.event_id for root in before.roots} == {"E01", "E02"}
    assert before.state == dto.BeliefState.KNOWN
    assert before.p == pytest.approx(0.959706, abs=1e-6)
    assert before.u <= 0.15

    call = when + timedelta(seconds=1)
    after = engine.as_of(
        LAYLA, dto.AsOfQuery(attribute="delivery_address", valid_at=call, tx_at=call)
    ).belief
    assert after is not None
    assert after.value == before.value
    assert after.state == dto.BeliefState.STALE
    assert after.p == pytest.approx(0.886945, abs=1e-6)

    assert cutoff.current is not None
    # The November 27 run used the already-invalidated recurring delivery plan.
    # Its historical claim survives, but it does not corroborate the current address.
    assert {root.event_id for root in cutoff.current.roots} == {"E01", "E02"}
    assert cutoff.current.state == dto.BeliefState.STALE

    with closing(sqlite3.connect(database_path)) as db:
        count, keys = db.execute(
            """SELECT count(*), count(DISTINCT value_key) FROM claims
            WHERE event_id IN ('E01', 'E02', 'E12') AND attribute = 'delivery_address'"""
        ).fetchone()
        assert (count, keys) == (3, 1)


def test_late_crm_reexport_wins_baseline_and_respects_asof(engine: LedgerEngine) -> None:
    old_observation = datetime.fromisoformat("2026-10-01T10:00:00+03:00")
    customer_time = datetime.fromisoformat("2026-11-20T10:00:00+03:00")
    reexport_time = datetime.fromisoformat("2026-11-30T02:00:00+03:00")
    attribute = "delivery_address"
    old_address, new_address = "Riyadh, building 3, apt 4", "Dubai, building 5, apt 6"
    reexport = _event(
        "crm-reexport",
        attribute,
        old_address,
        observed=old_observation,
        channel="crm_import",
        who="system:crm",
    )
    recent = _event("new-delivery-address", attribute, new_address, observed=customer_time)
    # Append the re-export first so neither arrival order nor observation time explains the winner.
    imported = engine.import_events(
        [
            EventImport(reexport, reexport_time),
            EventImport(recent, customer_time),
        ]
    )
    assert [row.event.recorded_at for row in imported.results] == [reexport_time, customer_time]
    assert [row.claims[0].recorded_at for row in imported.results] == [reexport_time, customer_time]
    assert imported.results[0].claims[0].observed_at == old_observation
    fact = engine.baseline_fact(LAYLA, attribute)
    assert fact is not None
    assert (fact.event_id, fact.value, fact.recorded_at) == (
        "crm-reexport",
        old_address,
        reexport_time,
    )
    before_reexport = engine.as_of(LAYLA, dto.AsOfQuery(attribute=attribute, tx_at=customer_time))
    assert before_reexport.belief is not None
    assert before_reexport.belief.value == new_address
    assert {root.event_id for root in before_reexport.belief.roots} == {"new-delivery-address"}
    assert engine.belief(LAYLA, attribute).candidates[0].value == new_address


def test_recorded_event_cannot_be_reimported_at_a_different_time(engine: LedgerEngine) -> None:
    observed = NOW - timedelta(days=2)
    request = _event("already-ingested", "home_city", "Riyadh", observed=observed)
    published = engine.ingest(request)
    with pytest.raises(OperationConflict, match="different transaction time"):
        engine.import_events([EventImport(request, observed)])
    assert engine.ingest(request) == published


def test_return_window_inputs_for_a12_and_b07(engine: LedgerEngine) -> None:
    attribute = "return_window_days"
    engine.ingest(
        _event(
            "policy-doc",
            attribute,
            14,
            subject=POLICY,
            channel="policy_doc",
            who="system:policy",
            observed=datetime.fromisoformat("2026-10-01T10:00:00+03:00"),
        )
    )
    engine.ingest(
        _event(
            "policy-announcement",
            attribute,
            21,
            subject=POLICY,
            channel="policy_doc",
            who="system:policy",
            observed=datetime.fromisoformat("2026-11-28T10:00:00+03:00"),
            meta={
                "announced_change": {
                    "attribute": attribute,
                    "value": 21,
                    "valid_from": "2026-12-01T00:00:00+03:00",
                }
            },
        )
    )
    current, announced = engine.belief(POLICY, attribute).candidates
    assert (current.value, current.state) == (14, dto.BeliefState.LIKELY)
    assert (current.p, current.u) == pytest.approx((0.667478, 0.498783), abs=1e-6)
    assert (announced.value, announced.b, announced.independent_roots) == (21, 0.0, 0)
    assert announced.flags[0].code == "announced"
    assert (announced.p, announced.u) == pytest.approx((current.u / 3, current.u))
    # S3 compares the order ages with both the current and announced branches.
    branches = (int(str(current.value)), int(str(announced.value)))
    assert {days >= 10 for days in branches} == {True}  # A12
    assert {days >= 17 for days in branches} == {False, True}  # B07

    engine.ingest(
        _event(
            "verified-policy",
            attribute,
            21,
            subject=POLICY,
            channel="lookup_policy",
            who="system:policy",
            observed=datetime.fromisoformat("2026-12-01T00:00:00+03:00"),
        )
    )
    verified, old = engine.belief(POLICY, attribute).candidates
    assert (verified.value, verified.state) == (21, dto.BeliefState.KNOWN)
    assert verified.p == pytest.approx(0.960781, abs=1e-6)
    assert (old.value, old.state) == (14, dto.BeliefState.SUPERSEDED)


def test_overlapping_conflict_and_same_root_succession(
    engine: LedgerEngine, database_path: Path
) -> None:
    attribute = "home_city"
    original = engine.ingest(
        _event("self-a", attribute, "Riyadh", observed=NOW - timedelta(days=1))
    )
    rival = engine.ingest(
        _event("crm-b", attribute, "Jeddah", channel="crm_import", who="system:crm")
    )
    assert [conflict.attribute for conflict in rival.conflicts] == [attribute]
    assert {belief.state for belief in engine.belief(LAYLA, attribute).candidates} == {
        dto.BeliefState.CONTESTED,
    }

    revision = engine.ingest(_event("self-b", attribute, "Jeddah"))
    assert revision.conflicts == []
    current, old = engine.belief(LAYLA, attribute).candidates
    assert (current.value, current.state) == ("Jeddah", dto.BeliefState.KNOWN)
    assert (old.value, old.state, old.b) == ("Riyadh", dto.BeliefState.SUPERSEDED, 0.0)

    with closing(sqlite3.connect(database_path)) as db:
        assert db.execute("SELECT src, rel, dst FROM graph_edges").fetchall() == [
            (rival.claims[0].id, "contradicts", original.claims[0].id),
        ]
        assert db.execute(
            """SELECT from_state, to_state, cause_id FROM belief_events
            WHERE belief_id = ? ORDER BY belief_event_id""",
            (old.id,),
        ).fetchall() == [
            (None, "KNOWN", original.event.id),
            ("KNOWN", "CONTESTED", rival.event.id),
            ("CONTESTED", "SUPERSEDED", revision.event.id),
        ]


def test_baseline_selects_recorded_order_instead_of_observed_order(engine: LedgerEngine) -> None:
    attribute = "home_city"
    engine.ingest(_event("first", attribute, "Riyadh"))
    engine.clock(dto.ClockRequest(advance_seconds=1))
    engine.ingest(_event("second", attribute, "Jeddah", observed=NOW - timedelta(days=30)))
    fact = engine.baseline_fact(LAYLA, attribute)
    assert fact is not None
    assert (fact.event_id, fact.value, fact.mentions, fact.confidence) == (
        "second",
        "Jeddah",
        1,
        0.5,
    )
    assert engine.belief(LAYLA, attribute).candidates[0].value == "Riyadh"


def test_invalidation_is_bitemporal_and_logs_clock_transitions(
    engine: LedgerEngine, database_path: Path
) -> None:
    attribute = "delivery_address"
    engine.ingest(
        _event("address", attribute, "Synthetic address", observed=NOW - timedelta(days=1))
    )
    engine.clock(dto.ClockRequest(advance_seconds=1))
    stale_at = NOW + timedelta(seconds=1)
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute(
            """INSERT INTO invalidations (invalidation_id, subject_id, attribute, scope_kind,
                reason, cause_observed_at, origin, depth, recorded_at, cleared_at)
            VALUES ('i', ?, ?, 'self', 'City changed', ?, 'cascade', 1, ?, ?)""",
            (
                LAYLA,
                attribute,
                to_millis(NOW),
                to_millis(stale_at),
                to_millis(stale_at + timedelta(seconds=1)),
            ),
        )
    stale = engine.belief(LAYLA, attribute).candidates[0]
    assert stale.state == dto.BeliefState.STALE
    assert stale.flags[0].reason == "City changed"
    earlier = engine.as_of(LAYLA, dto.AsOfQuery(attribute=attribute, tx_at=NOW)).belief
    assert earlier is not None
    assert earlier.state == dto.BeliefState.KNOWN
    assert stale.b / stale.u == pytest.approx(0.3 * earlier.b / earlier.u)
    engine.clock(dto.ClockRequest(advance_seconds=1))
    assert engine.belief(LAYLA, attribute).candidates[0].state == dto.BeliefState.KNOWN
    engine.clock(dto.ClockRequest(now=NOW + timedelta(days=850)))
    assert engine.belief(LAYLA, attribute).candidates[0].state == dto.BeliefState.STALE
    with closing(sqlite3.connect(database_path)) as db:
        assert db.execute(
            "SELECT to_state FROM belief_events WHERE belief_id = ? ORDER BY belief_event_id",
            (stale.id,),
        ).fetchall() == [("KNOWN",), ("STALE",), ("KNOWN",), ("STALE",)]


def test_real_http_opinions_and_inspector(database_path: Path) -> None:
    assert not database_path.exists()
    attribute = "preferred_language"
    subject = "C-1003"

    async def verify() -> None:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            inserted = await client.post(
                "/api/events",
                json=_event("home", attribute, "fr", observed=NOW - timedelta(days=2))
                .model_copy(update={"subject": subject})
                .model_dump(mode="json"),
            )
            assert inserted.status_code == 200
            belief = await client.get(f"/api/subjects/{subject}/beliefs/{attribute}")
            assert belief.status_code == 200
            (candidate,) = dto.BeliefResponse.model_validate(belief.json()).candidates
            assert (candidate.b + candidate.d + candidate.u, candidate.p) == pytest.approx(
                (1, candidate.b + candidate.a * candidate.u),
            )
            assert (
                candidate.mentions,
                candidate.independent_roots,
                candidate.freshness.age_days,
            ) == (
                1,
                1,
                2,
            )
            assert candidate.roots[0].verified
            assert candidate.roots[0].channel == "whatsapp"

            asof = await client.get(
                f"/api/subjects/{subject}/asof",
                params={"attribute": attribute, "valid_at": (NOW - timedelta(days=1)).isoformat()},
            )
            assert asof.status_code == 200
            history = dto.AsOfResponse.model_validate(asof.json())
            assert history.belief is not None
            assert history.belief.p > candidate.p
            assert history.current == candidate
            assert history.changed

            inspector = await client.get(f"/api/subjects/{subject}/inspector")
            assert inspector.status_code == 200
            groups = dto.InspectorResponse.model_validate(inspector.json()).groups
            assert groups["identity.language"] == [candidate]
            assert (await client.get("/api/subjects/absent/beliefs/home_city")).status_code == 404
            assert (await client.get("/api/subjects/absent/inspector")).status_code == 404

    asyncio.run(verify())


def test_seeded_gold_at_the_demo_timestamp(engine: LedgerEngine) -> None:
    scenarios = load_scenarios()
    assert engine.meta().now == scenarios.demo_now == NOW
    engine.import_events(scenarios.imports)
    gold = next(
        row for row in engine.belief(LAYLA, "loyalty_tier").candidates if row.value == "gold"
    )
    assert gold.p == pytest.approx(0.429519, abs=1e-6)
    assert (gold.state, gold.mentions, gold.independent_roots) == (dto.BeliefState.UNSURE, 5, 1)


def test_ingest_updates_search_rows_without_reinserting_existing_claims(
    engine: LedgerEngine, database_path: Path
) -> None:
    first = engine.ingest(_event("index-first", "preferred_name", "Mira")).claims[0]
    with closing(sqlite3.connect(database_path, autocommit=True)) as db:
        db.execute("CREATE TABLE index_insertions (claim_id TEXT)")
        db.execute(
            """CREATE TRIGGER count_index_inserts AFTER INSERT ON search_claims
            BEGIN INSERT INTO index_insertions VALUES (new.claim_id); END"""
        )
    second = engine.ingest(
        _event("index-second", "preferred_name", "Sana", subject="C-index-second")
    ).claims[0]
    with closing(sqlite3.connect(database_path)) as db:
        assert db.execute("SELECT claim_id FROM index_insertions").fetchall() == [(second.id,)]
        assert {row[0] for row in db.execute("SELECT claim_id FROM search_claims")} == {
            first.id,
            second.id,
        }


def test_registered_move_projection_matches_persisted_state(
    engine: LedgerEngine, database_path: Path
) -> None:
    engine.import_events(load_scenarios().imports)
    view = engine.as_of(LAYLA, dto.AsOfQuery(attribute="home_city", valid_at=NOW, tx_at=NOW)).belief
    assert view is not None
    assert (view.value, view.state) == ("Riyadh", dto.BeliefState.CONTESTED)
    with closing(sqlite3.connect(database_path)) as db:
        persisted = db.execute(
            "SELECT state, p, n_roots FROM beliefs WHERE belief_id = ?", (view.id,)
        ).fetchone()
    assert persisted == (view.state, view.p, view.independent_roots)
