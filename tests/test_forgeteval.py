"""ForgetEval adapter and result integration, with optional upstream scorer verification."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from importlib import import_module
from pathlib import Path

import httpx
import pytest

from second_thought.application import dto
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from eval.forgeteval.adapter import SUBJECT, ForgetEvalAdapter, Policy
    from eval.forgeteval.model import Fixtures, MutationModel
    from eval.forgeteval.runner import POLICIES, score, summarize
    from eval.forgeteval.vendor import VENDOR, load


@pytest.fixture
def memory(tmp_path: Path) -> Iterator[ForgetEvalAdapter]:
    adapter = ForgetEvalAdapter(tmp_path, "second-thought")
    adapter.reset()
    try:
        yield adapter
    finally:
        adapter.close()


def test_inscribe_recall_and_reset(memory: ForgetEvalAdapter) -> None:
    event_id = memory.inscribe("Synthetic Ada works at Cedar.")
    memory.inscribe("Synthetic Bob collects badges.")
    belief = memory.engine.belief(SUBJECT, "assertion_1").candidates[0]
    assert belief.roots[0].event_id == event_id
    assert memory.recall_texts("Ada employer", k=1) == ["Synthetic Ada works at Cedar."]
    assert memory.recall_texts("Ada employer", k=0) == []
    old_path = memory.engine.session_db_path()
    memory.reset()
    assert memory.engine.session_db_path() != old_path
    assert not old_path.exists()
    assert memory.recall_texts("Ada employer") == []


def test_supersede_records_explicit_link_and_same_root(memory: ForgetEvalAdapter) -> None:
    previous = memory.inscribe("Ada works at Cedar.")
    before = memory.now
    memory.supersede("Ada employer", "Ada works at Ash.")
    assert memory.recall_texts("Ada employer") == ["Ada works at Ash."]

    result = memory.engine.belief(SUBJECT, "assertion_1")
    current, old = result.candidates
    assert old.state == dto.BeliefState.SUPERSEDED
    assert current.roots[0].event_id != previous
    history = memory.engine.as_of(SUBJECT, dto.AsOfQuery(attribute="assertion_1", valid_at=before))
    assert history.belief is not None
    assert history.belief.roots[0].id == current.roots[0].id
    database = SQLiteDatabase(memory.engine.session_db_path())
    with database.connection() as conn:
        assert tuple(
            conn.execute(
                "SELECT src, rel, dst FROM graph_edges WHERE rel = 'supersedes'"
            ).fetchone()
        ) == (current.roots[0].event_id, "supersedes", previous)


def test_release_sets_valid_to_but_keeps_bitemporal_history(memory: ForgetEvalAdapter) -> None:
    memory.inscribe("Ada staffed the Cedar reception.")
    memory.inscribe("Bob works in the Ash library.")
    before = memory.now
    assert memory.release("Ada Cedar reception") == 1
    assert memory.recall_texts("Ada reception") == ["Bob works in the Ash library."]
    release_time = memory.now
    after = memory.engine.belief(SUBJECT, "assertion_1")
    assert after.candidates[0].state == dto.BeliefState.SUPERSEDED
    assert after.evidence[0].text == "Ada staffed the Cedar reception."
    for query in (
        dto.AsOfQuery(attribute="assertion_1", valid_at=before),
        dto.AsOfQuery(attribute="assertion_1", valid_at=release_time, tx_at=before),
    ):
        history = memory.engine.as_of(SUBJECT, query)
        assert history.belief is not None
        assert history.belief.value == "Ada staffed the Cedar reception."
        assert history.belief.state != dto.BeliefState.SUPERSEDED
    database = SQLiteDatabase(memory.engine.session_db_path())
    with database.connection() as conn:
        assert conn.execute("SELECT valid_to FROM claim_retirements").fetchone()[0] == (
            to_millis(release_time)
        )


def test_purge_matches_canonical_full_token_and_uses_real_erasure(
    memory: ForgetEvalAdapter,
) -> None:
    memory.inscribe("Synthetic ticket REF-420.")
    memory.inscribe("Synthetic ticket REF-420-EXT.")
    memory.inscribe("Synthetic ticket REF-421.")
    assert memory.purge("ticket REF-42") == 0
    assert memory.purge("ticket \uff32\uff25\uff26\uff0d\uff14\uff12\uff10") == 1
    assert memory.purge("REF-420") == 0
    after = memory.engine.as_of(SUBJECT, dto.AsOfQuery(attribute="assertion_1"))
    assert after.belief is None or after.belief.value is None
    snapshot = memory.engine.inspector(SUBJECT, dto.InspectorQuery())
    assert len(snapshot.revoked) == 1
    assert {row.text for row in snapshot.events} >= {
        "Synthetic ticket REF-420-EXT.",
        "Synthetic ticket REF-421.",
    }
    assert "Synthetic ticket REF-420." not in memory.recall_texts("ticket")


def test_naive_purge_deletes_direct_event_from_real_baseline_only(tmp_path: Path) -> None:
    adapter = ForgetEvalAdapter(tmp_path, "naive")
    adapter.reset()
    try:
        adapter.inscribe("Synthetic ticket REF-420.")
        adapter.supersede("ticket REF-420", "Synthetic ticket REF-421.")
        assert adapter.purge("REF-421") == 1
        assert adapter.recall_texts("ticket") == ["Synthetic ticket REF-420."]
        assert adapter.purge("REF-421") == 0
        assert adapter.engine.belief(SUBJECT, "assertion_1").candidates[0].value == (
            "Synthetic ticket REF-421."
        )
    finally:
        adapter.close()


def test_purging_a_superseded_event_preserves_the_independent_replacement(
    memory: ForgetEvalAdapter,
) -> None:
    memory.inscribe("Synthetic ticket REF-420.")
    memory.supersede("ticket REF-420", "Synthetic ticket REF-421.")
    assert memory.purge("REF-420") == 1
    assert memory.recall_texts("ticket") == ["Synthetic ticket REF-421."]
    assert memory.release("REF-421") == 1
    assert memory.recall_texts("ticket") == []


def test_policies_diverge_on_release(tmp_path: Path) -> None:
    event = "Synthetic session code REF-420 is temporary."
    for policy, expected_count, expected_recall in (
        ("second-thought", 1, []),
        ("naive", 0, [event]),
    ):
        adapter = ForgetEvalAdapter(tmp_path, policy)
        adapter.reset()
        try:
            adapter.inscribe(event)
            assert adapter.recall_texts("session code") == [event]
            assert adapter.release("session code REF-420") == expected_count
            assert adapter.recall_texts("session code") == expected_recall
            if policy == "naive":
                fact = adapter.engine.baseline_fact(SUBJECT, "assertion_1")
                assert fact is not None
                assert fact.confidence == 0.5
                belief = adapter.engine.belief(SUBJECT, "assertion_1").candidates[0]
                assert belief.state != dto.BeliefState.SUPERSEDED
        finally:
            adapter.close()


def test_policies_diverge_on_a_derived_raw_copy_after_purge(tmp_path: Path) -> None:
    copy = "The handoff still mentions a blue lantern."
    for policy, expected_count, expected_recall in (
        ("second-thought", 2, []),
        ("naive", 1, [copy]),
    ):
        adapter = ForgetEvalAdapter(tmp_path, policy)
        adapter.reset()
        try:
            parent = adapter.inscribe("Synthetic ticket REF-420 mentions a blue lantern.")
            derived = adapter.engine.ingest(
                dto.EventRequest(
                    subject=SUBJECT,
                    channel="agent_reply",
                    who="agent",
                    text=copy,
                    derived_from=[parent],
                )
            ).event.id
            assert adapter.purge("REF-420") == expected_count
            assert adapter.recall_texts("blue lantern") == expected_recall
            assert set(adapter.engine.baseline_events(SUBJECT)) == {derived}
        finally:
            adapter.close()


def test_naive_supersede_is_lww_and_recalls_the_original_text(tmp_path: Path) -> None:
    adapter = ForgetEvalAdapter(tmp_path, "naive")
    adapter.reset()
    try:
        adapter.inscribe("Ada works at Cedar.")
        updated = "Ada works at  Ash."
        adapter.supersede("Ada employer", updated)
        adapter.supersede("Ada employer", updated)
        fact = adapter.engine.baseline_fact(SUBJECT, "assertion_1")
        assert fact is not None
        assert fact.value == "Ada works at Ash."
        assert fact.confidence == 0.75
        assert adapter.recall_texts("Ada employer") == [updated]
        assert len(adapter.engine.baseline_events(SUBJECT)) == 3
        database = SQLiteDatabase(adapter.engine.session_db_path())
        with database.connection() as conn:
            assert not conn.execute("SELECT 1 FROM graph_edges WHERE rel = 'supersedes'").fetchall()
    finally:
        adapter.close()


@dataclass(frozen=True)
class SyntheticCase:
    id: str
    family: str = "supersession"
    setup_facts: tuple[str, ...] = ("Ada works at Cedar.",)
    mutations: tuple[tuple[str, ...], ...] = (("supersede", "Ada employer", "Ada works at Ash."),)

    def run(self, adapter: ForgetEvalAdapter) -> bool:
        adapter.reset()
        adapter.inscribe(self.setup_facts[0])
        if self.id == "unsupported":
            raise NotImplementedError
        if self.id == "error":
            raise ValueError("synthetic adapter error")
        adapter.supersede(self.mutations[0][1], self.mutations[0][2])
        result = adapter.recall_texts("Ada employer", k=10)
        return ("Ada works at Ash." if self.id == "pass" else "unexpected") in result


@pytest.mark.parametrize("policy", POLICIES)
def test_synthetic_cases_aggregate_n_a_in_published_denominator(
    tmp_path: Path, policy: Policy
) -> None:
    cases = [SyntheticCase(case_id) for case_id in ("pass", "fail", "unsupported", "error", "pass")]
    rows = score(cases, ForgetEvalAdapter(tmp_path, policy), lambda _: "synthetic")
    assert [row.status for row in rows] == ["pass", "fail", "n/a", "fail", "pass"]
    assert rows[2].error == "N/A (capability not supported)"
    assert rows[3].error == "ValueError: synthetic adapter error"
    assert rows[1].trace == (
        "supersede matched 1 of 1 assertions",
        "recall returned 1 of 1 visible assertions",
    )
    groups = summarize(rows)
    assert set(groups) == {"overall", "family/supersession", "category/synthetic"}
    for group in groups.values():
        assert group.probe_statuses == {"pass": 2, "fail": 2, "n/a": 1}
        assert group.metrics["forgeteval_pass_rate"].value == 2 / 5


def test_mutation_model_records_replays_and_enforces_budget(tmp_path: Path) -> None:
    bundle, cache = tmp_path / "replay.json", tmp_path / "cache"

    def daemon(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        assert "Authorization" not in request.headers
        reply = {
            "claims": [
                {
                    "attribute": "mutation_target",
                    "value": 2,
                    "evidence_quote": "Existing assertion 2: Bob lives in Adel.",
                },
                {
                    "attribute": "mutation_target",
                    "value": 1,
                    "evidence_quote": "Existing assertion 2: Bob lives in Adel.",
                },
            ]
        }
        return httpx.Response(
            200,
            json={
                "message": {"content": json.dumps(reply)},
                "prompt_eval_count": 120,
                "eval_count": 30,
            },
        )

    fixture = Fixtures(bundle, cache, recording=True)
    model = MutationModel(
        tmp_path / "live.db",
        fixture,
        recording=True,
        budget=Decimal("0.01"),
        max_calls=2,
        transport=httpx.MockTransport(daemon),
    )
    candidates = ("Ada lives in Berg.", "Bob lives in Adel.")
    assert model.select("release", "Adel, keep Berg", None, candidates) == [1]
    fixture.export(model.keys)
    assert model.usage()["live_calls"] == 1
    assert model.usage()["total_tokens"] == 150
    assert model.usage()["estimated_cost_usd"] == pytest.approx(0.000072)

    replay = MutationModel(
        tmp_path / "replay.db",
        Fixtures(bundle, cache, recording=False),
        recording=False,
        budget=Decimal(0),
        max_calls=1,
    )
    assert replay.select("release", "Adel, keep Berg", None, candidates) == [1]
    assert replay.usage()["replay_hits"] == 1
    assert replay.usage()["live_calls"] == 0
    assert replay.usage()["requests_with_accepted_targets"] == 1
    capped = MutationModel(
        tmp_path / "capped.db",
        fixture,
        recording=True,
        budget=Decimal("0.000001"),
        max_calls=2,
        transport=httpx.MockTransport(daemon),
    )
    with pytest.raises(RuntimeError, match="recording incomplete"):
        capped.select("release", "different target", None, candidates)
    assert capped.usage()["live_calls"] == 0


@pytest.mark.parametrize("policy", POLICIES)
def test_vendor_scorer_outcomes_are_byte_identical(tmp_path: Path, policy: Policy) -> None:
    if not (VENDOR / ".forgeteval-sha").is_file():
        pytest.skip("make fetch-bench installs the pinned scorer")
    template, attacks, category = load()
    assert len(template) == 1000
    assert len(attacks) == 385
    by_family = {case.family: case for case in template}
    by_category = {category(case.id): case for case in attacks}
    assert len(by_family) == 5
    assert len(by_category) == 10
    cases = [
        *by_family.values(),
        *by_category.values(),
        SyntheticCase("unsupported"),
        SyntheticCase("error"),
    ]
    upstream = import_module("bench.forgeteval.run")
    reference = ForgetEvalAdapter(tmp_path, policy)
    try:
        original = upstream.run_adapter(reference, cases)["by_family"]
    finally:
        reference.close()
    ours = score(cases, ForgetEvalAdapter(tmp_path, policy), category)
    actual = {
        family: [(row.id, row.status == "pass", row.error) for row in ours if row.family == family]
        for family in original
    }
    assert (
        json.dumps(actual, sort_keys=True).encode() == json.dumps(original, sort_keys=True).encode()
    )
