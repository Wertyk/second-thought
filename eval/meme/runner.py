"""Run the pinned MEME judge audit and 30-episode nofiller comparison."""

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import cast, get_args

from eval.meme.audit import audit_plan, batches, load_audit, run_audit, token_estimate
from eval.meme.extraction import (
    EDGES,
    EXTRACT,
    Extraction,
    Ingestion,
    MemoryInput,
    extract_episode,
    plan_texts,
)
from eval.meme.fixtures import EMBEDDER, unpack
from eval.meme.inputs import (
    COMMIT,
    DATA_REVISION,
    DATA_SHA256,
    SEED,
    TASKS,
    VENDOR,
    Episode,
    load_episodes,
    sample,
)
from eval.meme.judge import MULTI, VERDICT
from eval.meme.model import HOST, MODEL, Mode, ModelSession
from eval.meme.subset import (
    ANSWER,
    TOP_K,
    TrialResult,
    baseline_documents,
    prepare,
    run_subset,
    summarize,
)
from eval.provenance import capture
from second_thought.infrastructure.embeddings.cache import EmbeddingCache
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder, OllamaEmbedder
from second_thought.infrastructure.eval.artifacts import save_run

RESULTS = Path("eval/results/meme")
AUDIT_RECORD = VENDOR / "meme-latest-audit.json"
REFERENCE = {
    "transcript": RESULTS / "dev-20261206T160914Z-9d6cd6aa.json",
    "oracle": RESULTS / "oracle/dev-20261206T161052Z-52f18fc6.json",
}
RUNNER_REASON = "The upstream CLI has a fixed agent list that excludes Second Thought."
RUNNER_REPLACES = [
    "Agent selection and checkpoint construction for transcript and oracle ingestion",
    "Receipt and raw-turn retrieval with a shared embedding space",
    "Answer and judge transport through the project model boundary",
    "Trial pairing and reporting with the pinned judge templates",
]


def print_plan(name: str, calls: int, inputs: int, outputs: int) -> None:
    print(
        f"{name}: {calls} planned model calls before replay; "
        f"~{inputs:,} input tokens, up to {outputs:,} output tokens before repairs. "
        "The run cap includes retries.",
        flush=True,
    )


def trace(row: TrialResult) -> dict[str, object]:
    trial = row.trial
    question = trial.after.question
    item = {
        "episode": trial.episode,
        "policy": trial.policy,
        "task": question.task_type,
        "entity": question.entity,
        "classification": row.classification,
        "before": asdict(row.before) if row.before else None,
        "after": asdict(row.after),
    }
    if trial.deletion is not None:
        item["forgetting"] = {**asdict(trial.deletion), "issues": trial.deletion.issues}
    return item


def score_plan(episodes: Sequence[Episode], ingestion: Ingestion) -> tuple[int, int, int]:
    calls = inputs = outputs = 0
    for episode in episodes:
        corpus = (
            [MemoryInput.from_annotations(s) for s in episode.sessions]
            if ingestion == "oracle"
            else [MemoryInput(s.transcript()) for s in episode.sessions]
        )
        for before, phase in ((True, episode.before_questions), (False, episode.after_questions)):
            documents = [
                doc
                for memory in corpus[: phase.position_after_session + 1]
                for doc in baseline_documents(memory, ingestion)
            ]
            raw_tokens = sum(sorted(map(token_estimate, documents), reverse=True)[:TOP_K])
            for question in phase.questions:
                if question.task_type not in TASKS or (before and question.task_type == "ER"):
                    continue
                for context_tokens in (raw_tokens, TOP_K * 36):
                    calls += 1
                    inputs += context_tokens + token_estimate(question.question) + 60
                    outputs += ANSWER.max_tokens
                    if question.task_type != "ER":
                        calls += 1
                        inputs += 420 if before else 390
                        outputs += VERDICT.max_tokens
    return calls, inputs, outputs


def extraction_plan(episodes: Sequence[Episode]) -> tuple[int, int, int]:
    jobs = [
        item
        for episode in episodes
        for session in episode.sessions
        for item in plan_texts(session.transcript())
    ]
    # Include room for existing slots in the second and later requests.
    return (
        len(jobs),
        sum(token_estimate(text) + 400 for _, text in jobs),
        sum(prompt.max_tokens for prompt, _ in jobs),
    )


async def prepare_inputs(
    model: ModelSession, episodes: Sequence[Episode], ingestion: Ingestion
) -> list[Extraction]:
    if ingestion == "oracle":
        return [
            Extraction(tuple(MemoryInput.from_annotations(s) for s in e.sessions), Counter())
            for e in episodes
        ]

    async def invoke(episode: Episode) -> Extraction:
        end = episode.after_questions.position_after_session + 1
        return await extract_episode(
            model, episode.episode_id, [s.transcript() for s in episode.sessions[:end]]
        )

    return await batches(episodes, invoke)


def print_replay_plan(model: ModelSession, rows: Sequence[TrialResult]) -> None:
    # A missing answer can hide a second miss. Once the live answer arrives the judge may replay.
    deferred = sum(
        result is not None
        and result.answer is None
        and result.reason == "replay fixture unavailable"
        for row in rows
        if row.trial.after.question.task_type != "ER"
        for result in (row.before, row.after)
    )
    misses = model.replay_misses.total()
    inputs = (model.missing_input_bytes + 3) // 4 + 20 * misses + 420 * deferred
    outputs = model.missing_output_token_caps + VERDICT.max_tokens * deferred
    print(
        f"Replay dry run found {misses} known fixture misses and up to {deferred} "
        f"judge calls whose answers are not cached. Up to {misses + deferred} new logical "
        f"calls, about {inputs:,} input tokens and up to {outputs:,} output tokens before repairs.",
        flush=True,
    )
    print(
        f"Replay fixture misses by prompt: {dict(sorted(model.replay_misses.items()))}", flush=True
    )


def verify_classifications(
    actual: Sequence[Mapping[str, object]], expected: Sequence[Mapping[str, object]]
) -> None:
    fields = ("episode", "policy", "task", "entity", "classification")
    if not actual or not expected or any(row["classification"] == "pending" for row in actual):
        raise ValueError("MEME replay has incomplete trial coverage")
    actual_labels = [tuple(row[key] for key in fields) for row in actual]
    expected_labels = [tuple(row[key] for key in fields) for row in expected]
    if actual_labels != expected_labels:
        raise ValueError("MEME replay differs from the published trial classifications")


def effective_prompts(args: argparse.Namespace, ingestion: Ingestion) -> dict[str, str]:
    if args.mode == "offline":
        return {}
    prompts = {"judge": VERDICT.id, "multi_judge": MULTI.id}
    if not args.audit_only:
        prompts["answer"] = ANSWER.id
        if ingestion == "transcript":
            prompts.update(extraction=EXTRACT.id, dependencies=EDGES.id)
    return prompts


def evaluation_embedder(mode: Mode, scratch: Path) -> HashingEmbedder | OllamaEmbedder:
    if mode == "replay":
        return OllamaEmbedder(
            HOST,
            cache=EmbeddingCache(unpack("embeddings", scratch / "embeddings")),
            cache_model_id=EMBEDDER,
            cache_only=True,
            strict=True,
        )
    return HashingEmbedder() if mode == "offline" else OllamaEmbedder(HOST)


def validate_replay(
    ingestion: Ingestion,
    audit: Mapping[str, object],
    extractions: Sequence[Extraction],
    traces: Sequence[Mapping[str, object]],
    *,
    live_calls: int | float,
) -> None:
    reference = json.loads(REFERENCE[ingestion].read_bytes())
    if not all(extraction.complete for extraction in extractions):
        raise ValueError("MEME replay has incomplete ingestion coverage")
    if (
        audit["status"] != "complete"
        or audit["verdicts"] != reference["audit"]["verdicts"]
        or live_calls
    ):
        raise ValueError("MEME replay did not reproduce the full recorded judge audit")
    verify_classifications(traces, reference["cases"])


async def run(args: argparse.Namespace, scratch: Path) -> None:  # noqa: PLR0912, PLR0915
    started = perf_counter()
    ingestion = cast("Ingestion", args.ingestion)
    provenance = capture(effective_prompts(args, ingestion))
    episodes = load_episodes()
    audit_file, cases = load_audit(episodes)
    selected = sample(episodes)
    plan = {}
    if not args.subset_only:
        plan["Judge audit"] = audit_plan(cases)
    if not args.audit_only:
        plan["Answer and judge"] = score_plan(selected, ingestion)
        if ingestion == "transcript":
            plan["Transcript extraction and rule proposals (upper bound)"] = extraction_plan(
                selected
            )
    for name, estimate in plan.items():
        print_plan(name, *estimate)
    call_cap = sum(calls for calls, _, _ in plan.values())
    print(f"Outbound attempt cap for this invocation {call_cap}.", flush=True)
    if args.dry_run and args.mode == "offline":
        return

    if args.mode == "live" and not args.dry_run:
        print(f"Estimated spend cap USD {args.budget_usd}.", flush=True)
    mode = "replay" if args.dry_run else cast("Mode", args.mode)
    replay_dir = unpack("responses", scratch / "replay") if mode == "replay" else None
    strict_replay = mode == "replay" and not args.dry_run
    model = ModelSession(
        scratch / "model.db",
        mode,
        args.budget_usd,
        call_cap,
        replay_dir=replay_dir,
        strict_replay=strict_replay,
    )
    if args.subset_only:
        audit = json.loads(AUDIT_RECORD.read_text(encoding="utf-8"))
    else:
        audit = await run_audit(model, audit_file, cases)
        audit_summary = {key: value for key, value in audit.items() if key != "verdicts"}
        print(json.dumps(audit_summary), flush=True)
        if args.audit_only:
            if args.dry_run:
                print_replay_plan(model, [])
            else:
                AUDIT_RECORD.write_text(json.dumps(audit) + "\n", encoding="utf-8")
            return

    extractions = await prepare_inputs(model, selected, ingestion)
    print(
        f"Prepared {len(extractions)} {ingestion} episodes. "
        f"{sum(e.complete for e in extractions)} have complete ingestion.",
        flush=True,
    )
    embedder = evaluation_embedder(mode, scratch)
    prepared = [
        await prepare(
            episode,
            scratch / f"{episode.episode_id}.db",
            embedder,
            inputs=extraction.inputs,
            ingestion=ingestion,
            extraction_complete=extraction.complete,
        )
        for episode, extraction in zip(selected, extractions, strict=True)
    ]
    trials = [trial for episode in prepared for trial in episode.trials]
    rows = await run_subset(model, trials, use_safeguard=audit["safeguard_used"] is True)
    if args.dry_run:
        print_replay_plan(model, rows)
        return
    if not strict_replay:
        print(
            "MEME candidate evaluated. Publication requires classification-verified strict replay."
        )
        return
    traces = [trace(row) for row in rows]
    validate_replay(ingestion, audit, extractions, traces, live_calls=model.usage()["live_calls"])
    if args.verify:
        print(f"MEME replay matched {len(traces)} trial classifications and the judge audit.")
        return
    embeds = Counter(item.embedder for item in prepared)
    limitations = [
        "Both policies ingest raw transcript turns. Second Thought extracts claims and "
        "dependency rules through the model boundary."
        if ingestion == "transcript"
        else "Both policies receive the same gold annotations and transcript turns. "
        "This ablation measures reasoning with supplied structure."
    ]
    directory = RESULTS if ingestion == "transcript" else RESULTS / "oracle"
    path = save_run(
        {
            "schema_version": 3,
            "ingestion_mode": ingestion,
            "suite": "meme" if ingestion == "transcript" else "meme-oracle",
            "split": "dev",
            "mode": args.mode,
            "seed": SEED,
            **provenance,
            "model": MODEL,
            "embedder": ", ".join(sorted(embeds)),
            "limitations": limitations,
            "config": {
                "ingestion_mode": ingestion,
                "verified_against": REFERENCE[ingestion].stem,
                "extraction_prompts": [EXTRACT.id, EDGES.id] if ingestion == "transcript" else [],
                "planned_chat": {
                    name: {"calls": n, "estimated_prompt_tokens": i, "output_token_cap_sum": o}
                    for name, (n, i, o) in plan.items()
                },
                "episode_ids": [episode.episode_id for episode in selected],
                "domain_counts": dict(Counter(episode.episode_id[:2] for episode in selected)),
                "data": "meme_nofiller.json",
                "data_revision": DATA_REVISION,
                "data_sha256": DATA_SHA256,
                "upstream_code_commit": COMMIT,
                "runner": "eval.meme.runner",
                "runner_reason": RUNNER_REASON,
                "runner_replaces": RUNNER_REPLACES,
                "chat_transport": "local signed-in Ollama daemon",
                "judge_substitution": "DeepSeek V4.1 Flash via the project model boundary",
                "answer_prompt": ANSWER.id,
                "judge_prompts": [VERDICT.id, MULTI.id],
                "embedding_episodes_by_model": dict(embeds),
                "top_k": TOP_K,
                "max_live_calls": call_cap,
                "budget_usd_cap": str(args.budget_usd),
                "audit_from_prior_invocation": args.subset_only,
                "real_pass": "after pass with a matching before pass; after-only for ER",
                "trivial_pass": "after pass without a matching before pass",
            },
            "audit": audit,
            "summary": summarize(rows),
            "extraction": {
                episode.episode_id: dict(extraction.diagnostics)
                for episode, extraction in zip(selected, extractions, strict=True)
            }
            if ingestion == "transcript"
            else None,
            "cases": traces,
            "failing_case_ids": sorted(
                {
                    row.trial.episode
                    for row in rows
                    if row.classification in {"fail", "knew_but_failed", "never_knew"}
                }
            ),
            "usage": {
                "total_this_invocation": model.usage(),
                "second-thought": {
                    stage: model.usage(f"subset/second-thought/{stage}")
                    for stage in ("extraction", "answer", "judge")
                },
                "raw-vector": {
                    stage: model.usage(f"subset/raw-vector/{stage}")
                    for stage in ("answer", "judge")
                },
            },
            "elapsed_seconds": round(perf_counter() - started, 2),
        },
        directory,
        "dev",
    )
    print(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=get_args(Mode.__value__), default="replay")
    parser.add_argument("--budget-usd", type=Decimal, default=Decimal(0))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--verify", action="store_true", help="Verify strict replay without publishing"
    )
    parser.add_argument("--ingestion", choices=get_args(Ingestion.__value__), default="transcript")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--audit-only", action="store_true")
    scope.add_argument("--subset-only", action="store_true", help="Use the last recorded audit")
    args = parser.parse_args()
    if (
        args.mode == "live"
        and not args.dry_run
        and (not args.budget_usd.is_finite() or args.budget_usd <= 0)
    ):
        parser.error("Live runs require an explicit positive --budget-usd")
    if args.verify and (
        args.mode != "replay" or args.dry_run or args.audit_only or args.subset_only
    ):
        parser.error("--verify requires the complete replay")
    if args.mode == "replay" and args.subset_only and not args.dry_run:
        parser.error("Replay publication requires the full judge audit")
    if not VENDOR.is_dir():
        parser.error("The benchmark inputs are missing. Run make fetch-bench.")
    if args.subset_only and not AUDIT_RECORD.is_file():
        parser.error("--subset-only needs a prior --audit-only run")
    with TemporaryDirectory(prefix="meme-run-", dir=VENDOR) as scratch:
        asyncio.run(run(args, Path(scratch)))


if __name__ == "__main__":
    main()
