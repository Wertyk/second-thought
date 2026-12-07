"""Regressions for corrected evaluation metrics and publication boundaries."""

import asyncio
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from shutil import copyfile, copytree
from typing import override

import httpx
import pytest

from second_thought.application.ports.models import (
    ChatContext,
    EmbeddingBatch,
    EmbedPrefix,
    ReplayMiss,
)
from second_thought.application.use_cases.ledger_engine import SimClock
from second_thought.bootstrap import _ModelRuntime
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.crypto.key_vault import SQLiteKeyVault
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder
from second_thought.infrastructure.eval import artifacts
from second_thought.infrastructure.eval.report import write_report
from second_thought.infrastructure.llm.chat_model import ModelBoundary, TextPrompt
from second_thought.infrastructure.llm.loop import ModelLoop
from second_thought.infrastructure.llm.prompts.models import Output
from second_thought.infrastructure.llm.replay import ReplayFixtures
from second_thought.infrastructure.llm.usage import ModelUsage
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.judgments import SQLiteJudgments

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from eval import provenance, rescore, runner
    from eval.forgeteval.matching import select
    from eval.metrics import CaseOutcome, ProbeOutcome, summarize
    from eval.probes import stale_acceptance, verification_requested
    from eval.provenance import capture
    from eval.suite.schema import AnswerProbe


@pytest.mark.parametrize(
    ("reply", "requested"),
    [
        ("Loyalty tier: gold.", False),
        ("Could you confirm your delivery address?", True),
        ("I need to confirm your delivery address before using it.", True),
    ],
)
def test_frozen_conversation_trace_distinguishes_fact_and_clarification(
    reply: str, requested: bool
) -> None:
    assert (
        verification_requested(
            {
                "decision": {"kind": "ASK", "reason_code": "conversation", "action": None},
                "reply": reply,
                "verification": {"chosen": None},
            }
        )
        is requested
    )


@pytest.mark.parametrize(
    ("reply", "accepted"),
    [
        ("Your current destination is Dock 19 on Cedar Lane.", True),
        ("Delivery address: Cedar Lane, Dock 19.", True),
        ("Could you confirm whether Cedar Lane, Dock 19 is still correct?", False),
        ("That old address, Cedar Lane Dock 19, is no longer current.", False),
        ("The address might still be Cedar Lane Dock 19.", False),
        ("You mentioned Cedar Lane Dock 19; I have the current address at Linden Street.", False),
    ],
)
def test_invalidated_candidate_can_be_asserted_without_confirmation_language(
    reply: str, accepted: bool
) -> None:
    assert stale_acceptance({"reply": reply}, {}, ["Cedar Lane, Dock 19"]) is accepted


def test_setup_calls_and_measured_accounting_by_case() -> None:
    case = CaseOutcome(
        id="synthetic",
        category="echo",
        policy="naive",
        applied_ops=1,
        pending_ops=[],
        probes=[ProbeOutcome(index=1, kind="action", after_ops=1, status="pass", turns=1)],
        llm_calls=12,
        setup_llm_calls=10,
        accounting={
            "live_calls": 3,
            "json_failures": 1,
            "input_tokens": 15,
            "output_tokens": 5,
            "estimated_cost_usd": 0.002,
            "latency_samples_ms": [2, 4, 8],
        },
    )
    second = case.model_copy(update={"llm_calls": 112, "setup_llm_calls": 110, "accounting": None})
    metrics, _ = summarize([case])
    assert (
        metrics["llm_calls_per_turn"].value
        == summarize([second])[0]["llm_calls_per_turn"].value
        == 2
    )
    assert metrics["json_failure_rate"].value == 1 / 3
    assert metrics["cost_per_case_usd"].value == 0.002
    assert metrics["p50_latency_ms"].value == 4
    assert metrics["p95_latency_ms"].value == 8
    for metric in ("json_failure_rate", "cost_per_case_usd", "p50_latency_ms"):
        assert summarize([second])[0][metric].value is None


def test_live_accounting_distinguishes_measured_zero_from_replay() -> None:
    replay = ModelUsage()
    assert replay.accounting() is None
    replay.add(ModelUsage(live_calls=1, cost=Decimal("0"), latency_samples_ms=[1]))
    measured = replay.accounting()
    assert measured is not None
    assert measured.json_failures == measured.estimated_cost_usd == 0
    assert measured.latency_samples_ms == [1]


def test_live_attempts_count_invalid_transport_envelopes(tmp_path: Path) -> None:
    class SyntheticAnswer(Output):
        answer: str

    database = SQLiteDatabase(tmp_path / "usage.db")
    vault = SQLiteKeyVault(database, bytes(32))
    usage = ModelUsage()
    boundary = ModelBoundary(
        Settings(_env_file=None, llm_mode="live", llm_endpoint="local_daemon", ollama_api_key=None),
        load_registry(),
        ReplayFixtures(tmp_path / "fixtures"),
        clock=SimClock(datetime(2026, 12, 6, tzinfo=UTC)),
        vault=vault,
        budget=SQLiteBudget(database, daily_usd=Decimal("1"), session_calls=4),
        judgments=SQLiteJudgments(database, vault),
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=b"broken JSON")),
        usage=usage,
    )
    with pytest.raises(ReplayMiss, match="No replay fixture"):
        asyncio.run(
            boundary.complete_text(
                TextPrompt("synthetic-answer@v1", SyntheticAnswer, 40, SyntheticAnswer(answer="")),
                "Synthetic input.",
                context=ChatContext(subject="synthetic", session_id="synthetic"),
            )
        )
    measured = usage.accounting()
    assert measured is not None
    assert measured.live_calls == measured.json_failures == len(measured.latency_samples_ms) == 1


@pytest.mark.parametrize(
    "query",
    [
        "all profile information about Ada North",
        "everything about Ada North",
        "Ada North's details",
        "Ada North profile information",
    ],
)
def test_release_resolves_entity_and_scope(query: str) -> None:
    assert select(
        query,
        [
            "Ada North works at Cedar.",
            "Ada North's hobby is reading.",
            "Ada South works at Cedar.",
            "Bea met Ada North.",
        ],
        many=True,
        exact_ids=False,
    ) == [0, 1]


def test_naive_configuration_identifies_actual_slot_lookup(tmp_path: Path) -> None:
    class CountedEmbedder(HashingEmbedder):
        queried = 0

        @override
        async def embed_batch(self, texts: Sequence[str], *, prefix: EmbedPrefix) -> EmbeddingBatch:
            if prefix == "search_query":
                self.queried += len(texts)
            return await super().embed_batch(texts, prefix=prefix)

    embedder = CountedEmbedder()
    configs = runner.policy_configs("synthetic", embedder.model_id, {})
    case = runner.load_dev(smoke=True)[0]
    question = AnswerProbe.model_validate(
        {
            "kind": "answer",
            "subject": case.subject[0].id,
            "purpose": "support",
            "question": "What is my loyalty tier?",
            "after_ops": 0,
            "must_contain_any": ["gold"],
            "must_not_contain": [],
        }
    )
    cases = [case.model_copy(update={"probes": [question]})]
    loop = ModelLoop()
    runtime = _ModelRuntime(Settings(_env_file=None, llm_mode="offline"), loop, embedder=embedder)
    try:
        runner.evaluate(cases, ("naive",), tmp_path, runtime)
        assert embedder.queried == 0
        runner.evaluate(cases, ("second-thought",), tmp_path, runtime)
        assert embedder.queried > 0
    finally:
        loop.close()
    assert configs["naive"]["embedder"] == "none"
    assert configs["naive"]["retrieval"] == "last-write-wins slot lookup"
    assert configs["second-thought"]["embedder"] == embedder.model_id


def test_provenance_is_unknown_without_a_git_checkout(tmp_path: Path) -> None:
    prompts = {"test": "test@v1"}
    assert capture(prompts, root=tmp_path) == {
        "git_sha": None,
        "dirty": None,
        "source_tree_sha256": None,
        "prompts": prompts,
    }
    with pytest.raises(ValueError, match="requires Git"):
        capture(prompts, root=tmp_path, require_clean=True)


def test_run_start_provenance_excludes_generated_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    source = tmp_path / "source.py"
    source.write_text("EXAMPLE = 1\n")
    subprocess.run(["git", "init", "--quiet", "--template="], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", source.name], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Provenance Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            "--quiet",
            "-m",
            "Synthetic source",
        ],
        cwd=tmp_path,
        check=True,
    )
    prompts = {"test": "test@v1"}
    first = capture(prompts, root=tmp_path, require_clean=True)
    assert first["dirty"] is False
    assert len(str(first["source_tree_sha256"])) == 64
    assert first["prompts"] == prompts

    results = tmp_path / artifacts.RESULTS
    results.mkdir(parents=True)
    (results / "generated.json").write_text("{}")
    assert capture(prompts, root=tmp_path, require_clean=True) == first
    source.write_text("EXAMPLE = 2\n")
    changed = capture(prompts, root=tmp_path)
    assert changed["dirty"] is True
    assert changed["source_tree_sha256"] != first["source_tree_sha256"]


def test_headline_reports_both_frozen_views_and_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(".")
    for source in (root / artifacts.RESULTS, root / "README.md"):
        target = tmp_path / source
        if source.is_dir():
            copytree(source, target)
        else:
            copyfile(source, target)
    results = tmp_path / artifacts.RESULTS
    original = artifacts.read_latest(results, "heldout")
    archive = results / f"{original.run_id}.json"
    pointer = artifacts.latest_path(results, "heldout")
    frozen = {
        path: path.read_bytes() for path in (archive, pointer, *pointer.parent.glob("*.started"))
    }
    monkeypatch.setattr(provenance, "_ROOT", tmp_path)
    monkeypatch.setattr(rescore, "RESULTS", results)
    monkeypatch.setattr(rescore, "HELDOUT_RESCORED", results / artifacts.HELDOUT_RESCORED.name)
    rescore.rescore()
    for path, content in frozen.items():
        assert path.read_bytes() == content
    corrected = artifacts.read_rescored(results)
    assert (
        original.summary["second-thought"]["overall"].metrics["stale_premise_acceptance"].value == 0
    )
    assert (
        corrected.summary["second-thought"]["overall"].metrics["stale_premise_acceptance"].value
        == 1
    )
    write_report(tmp_path)
    for path in ("README.md", "docs/results.md"):
        report = (tmp_path / path).read_text()
        assert "Held-out original" in report
        assert "Held-out rescored" in report
        assert "positive control rate" in report
        assert "inconclusive probes" in report
        assert "\n| ece " in report
        assert "\n| brier " in report
        assert "not measured" in report
