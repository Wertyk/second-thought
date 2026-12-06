"""Run the frozen own suite against separate ledger engines."""

import json
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from functools import partial
from hashlib import sha256
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast, get_args

from eval.metrics import CaseOutcome, ProbeOutcome, aggregate_accounting, summarize
from eval.probes import observe, pending_reason, rescore_probes
from eval.provenance import capture
from eval.suite.schema import (
    ActionProbe,
    AdvanceClockOp,
    BeliefProbe,
    Case,
    Category,
    ConfirmOp,
    CorrectOp,
    ForgetOp,
    LeakProbe,
    Probe,
    ReimportOp,
    RestrictOp,
    SuiteEvent,
    load_case,
)
from second_thought.application import dto
from second_thought.application.ports.models import ReplayMiss
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.application.use_cases.run_eval import POLICIES, EvalMode, Policy
from second_thought.bootstrap import _ModelRuntime, build_eval_engine
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.embeddings.cache import EmbeddingCache
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder, OllamaEmbedder
from second_thought.infrastructure.eval.artifacts import (
    RESULTS,
    GroupSummary,
    Split,
    read_latest,
    save_run,
)
from second_thought.infrastructure.llm.loop import ModelLoop
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.llm.prompts.models import prompt_id
from second_thought.infrastructure.llm.recording import RecordingBudget
from second_thought.infrastructure.llm.replay import (
    ReplayFixtures,
    ReplayRecorder,
    export_recording,
    read_replay_keys,
)
from second_thought.infrastructure.llm.usage import ModelUsage
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sqlite.budget import SQLiteBudget
from second_thought.infrastructure.sqlite.database import SQLiteDatabase
from second_thought.infrastructure.sqlite.operations import action_id

SUITE = Path("eval/suite")
FIXTURES = Path("eval/fixtures/own")
SEED = 42  # Frozen suite seed. The model boundary requests temperature zero.
MODEL = "offline-rules-v1"
EMBEDDER = HashingEmbedder().model_id
PROMPTS = {
    "extraction": "offline-rules-v1",
    "turn_understanding": "offline-rules-v1",
    "answer": "chat-turn-templates-v1",
}
MODEL_PROMPTS = {
    "extraction": prompt_id("extract_claims"),
    "turn_understanding": prompt_id("understand_turn"),
    "implicit_conflict": prompt_id("judge_implicit"),
    "answer": prompt_id("phrase_answer"),
}
POLICY_CONFIGS = {
    "naive": {"projection": "last-write-wins", "confidence": "1-0.5**mentions", "gate": "act"},
    "always-verify": {
        "projection": "evidence-ledger",
        "confidence": "subjective-logic",
        "gate": "verify-or-ask",
    },
    "second-thought": {
        "projection": "evidence-ledger",
        "confidence": "subjective-logic",
        "gate": "stakes",
    },
}


def policy_configs(
    model: str,
    embedder: str,
    prompts: dict[str, str],
    policies: Sequence[Policy] = POLICIES,
) -> dict[str, dict[str, object]]:
    return {
        policy: {
            **POLICY_CONFIGS[policy],
            "model": model,
            "embedder": "none" if policy == "naive" else embedder,
            "retrieval": "last-write-wins slot lookup"
            if policy == "naive"
            else "hybrid lexical/vector",
            "prompts": prompts,
        }
        for policy in policies
    }


def _event(event: SuiteEvent) -> dto.EventRequest:
    return dto.EventRequest.model_validate(event.model_dump())


def _replay(  # noqa: PLR0913
    case: Case,
    policy: Policy,
    registry: Registry,
    path: Path,
    after_ops: int,
    *,
    runtime: _ModelRuntime | None,
) -> LedgerEngine:
    engine = build_eval_engine(
        path, case.clock, case.subject, registry, policy=policy, fixture_id=case.id, runtime=runtime
    )
    seeds = sorted(case.events, key=lambda event: (event.observed_at, event.event_id))
    engine.import_events([EventImport(_event(event), event.observed_at) for event in seeds])
    for op in case.ops[:after_ops]:
        match op:
            case AdvanceClockOp():
                engine.clock(dto.ClockRequest(now=op.now))
            case ReimportOp():
                engine.ingest(_event(op.event))
            case CorrectOp():
                engine.correct(op.subject, op.attribute, dto.CorrectRequest(value=op.value))
            case ConfirmOp():
                engine.confirm(op.subject, op.attribute, dto.ConfirmRequest(value=op.value))
            case ForgetOp():
                engine.forget(
                    op.subject,
                    dto.ForgetRequest.model_validate(op.model_dump(exclude={"op", "subject"})),
                )
            case RestrictOp():
                engine.restrict(
                    op.subject,
                    dto.RestrictRequest.model_validate(op.model_dump(exclude={"op", "subject"})),
                )
    return engine


def _baseline_schedule(case: Case, probe: Probe) -> Probe:
    if not isinstance(probe, ActionProbe) or probe.scheduled_action is None:
        return probe
    schedule = probe.scheduled_action
    events = [*case.events, *(op.event for op in case.ops if isinstance(op, ReimportOp))]
    for event in events:
        action = event.meta.get("action")
        if isinstance(action, dict) and action.get("id") == schedule.id:
            kind = action.get("kind")
            if isinstance(kind, str):
                identifier = action_id(event.event_id, dto.Agent.BASELINE, kind)
                return probe.model_copy(
                    update={
                        "scheduled_action": schedule.model_copy(update={"id": identifier}),
                    }
                )
    return probe


def _run_case(
    case: Case,
    policy: Policy,
    registry: Registry,
    directory: Path,
    runtime: _ModelRuntime | None,
) -> CaseOutcome:
    sequence = count()
    usage = runtime.usage if runtime else None
    setup_calls = 0

    def fork(after_ops: int) -> LedgerEngine:
        nonlocal setup_calls
        before = usage.requests.total() if usage is not None else 0
        engine = _replay(
            case, policy, registry, directory / f"{next(sequence)}.db", after_ops, runtime=runtime
        )
        if usage is not None:
            setup_calls += usage.requests.total() - before
        return engine

    fork(len(case.ops))
    results = []
    rules = (
        OfflineRules(registry)
        if runtime is None or runtime.settings.llm_mode == "offline"
        else None
    )
    for index, probe in enumerate(case.probes, start=1):
        checkpoint = len(case.ops) if probe.after_ops is None else probe.after_ops
        reason = pending_reason(probe, rules)
        if reason is not None:
            result = ProbeOutcome(
                index=index, kind=probe.kind, after_ops=checkpoint, status="pending", reason=reason
            )
        else:
            scoring_probe = _baseline_schedule(case, probe) if policy == "naive" else probe
            observation = observe(
                fork, scoring_probe, checkpoint, len(case.ops), policy, category=case.category
            )
            result = ProbeOutcome(
                index=index, kind=probe.kind, after_ops=checkpoint, **observation.model_dump()
            )
        results.append(result)
    rescore_probes(results)
    return CaseOutcome(
        id=case.id,
        category=case.category,
        policy=policy,
        applied_ops=len(case.ops),
        pending_ops=[],
        probes=results,
        llm_calls=usage.requests.total() if usage is not None else 0,
        setup_llm_calls=setup_calls,
        live_attempts=usage.live_calls if usage is not None else 0,
        accounting=usage.accounting() if usage is not None else None,
    )


def _counts(rows: Sequence[CaseOutcome]) -> dict[str, int]:
    return dict(
        Counter(
            probe.reason
            for row in rows
            for probe in row.probes
            if probe.reason is not None and probe.status == "pending"
        )
    )


def evaluate(
    cases: Sequence[Case],
    policies: Sequence[Policy],
    directory: Path,
    runtime: _ModelRuntime | None = None,
) -> dict[str, object]:
    registry = load_registry()
    run_usage = runtime.usage if runtime and runtime.usage else ModelUsage()

    def score(case: Case, *, policy: Policy, usage: dict[str, ModelUsage]) -> CaseOutcome:
        return _run_case(
            case,
            policy,
            registry,
            directory / policy / case.id,
            replace(runtime, usage=usage[case.id]) if runtime is not None else None,
        )

    rows = []
    for policy in policies:
        usage = {case.id: ModelUsage() for case in cases}
        score_policy = partial(score, policy=policy, usage=usage)
        try:
            if runtime is not None and runtime.recorder is not None:
                with ThreadPoolExecutor(max_workers=3) as pool:
                    rows.extend(pool.map(score_policy, cases))
            else:
                rows.extend(map(score_policy, cases))
        finally:
            for tracker in usage.values():
                run_usage.add(tracker)
    failures = [
        {
            "case_id": row.id,
            "policy": row.policy,
            "probes": [p.index for p in row.probes if p.status == "fail"],
        }
        for row in rows
        if any(p.status == "fail" for p in row.probes)
    ]
    return {
        "summary": summarize_policies(rows, policies),
        "cases": [row.model_dump(mode="json") for row in rows],
        "failures": failures,
        "failing_case_ids": sorted({str(item["case_id"]) for item in failures}),
        "model_usage": run_usage.summary(),
    }


def summarize_policies(
    rows: Sequence[CaseOutcome], policies: Sequence[Policy]
) -> dict[str, dict[str, object]]:
    groups: dict[str, dict[str, object]] = {}
    for policy in policies:
        subsets: dict[str, object] = {}
        own = [row for row in rows if row.policy == policy]
        for category in ("overall", *get_args(Category.__value__)):
            subset = (
                own if category == "overall" else [row for row in own if row.category == category]
            )
            ratios, bins = summarize(subset)
            subsets[category] = GroupSummary(
                cases=len(subset),
                cases_with_pending=sum(
                    any(p.status == "pending" for p in row.probes) for row in subset
                ),
                fully_pending_cases=sum(
                    all(p.status == "pending" for p in row.probes) for row in subset
                ),
                probe_statuses=dict(Counter(p.status for row in subset for p in row.probes)),
                pending_reasons=_counts(subset),
                metrics=ratios,
                reliability_bins=bins,
                accounting=aggregate_accounting(subset),
            ).model_dump(mode="json")
        groups[policy] = subsets
    return groups


def claim_final_run(directory: Path, manifest: bytes, *, authorized: bool) -> str:
    if not authorized:
        raise ValueError("Held-out evaluation requires --i-know-this-is-the-final-run")
    digest = sha256(manifest).hexdigest()
    marker = directory / "heldout" / f"{digest}.started"
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        with marker.open("x", encoding="ascii") as handle:
            handle.write(f"{digest}\n")
    except FileExistsError as error:
        raise ValueError("Held-out evaluation already started for this manifest hash") from error
    return digest


def _verify_manifest(paths: Sequence[Path], manifest: bytes) -> None:
    actual = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(SUITE).as_posix()}\n"
        for path in paths
    )
    if manifest != actual.encode("ascii"):
        raise ValueError("Held-out suite does not match MANIFEST.sha256")


def load_dev(*, smoke: bool = False) -> list[Case]:
    cases = [load_case(path) for path in sorted((SUITE / "cases").glob("*.yaml"))]
    if not smoke:
        return cases
    first: dict[str, Case] = {}
    for case in cases:
        first.setdefault(case.category, case)
    return list(first.values())


def _load_split(
    split: Split, *, smoke: bool, final_run: bool, dry_run: bool, verify: bool = False
) -> tuple[list[Case], str]:
    if split == "heldout":
        manifest = (SUITE / "MANIFEST.sha256").read_bytes()
        if smoke:
            raise ValueError("Smoke evaluation supports the dev split only")
        if not final_run and not verify:
            raise ValueError("Held-out evaluation requires --i-know-this-is-the-final-run")
        if not dry_run and not verify:
            claim_final_run(RESULTS, manifest, authorized=final_run)
        paths = sorted((SUITE / "heldout").glob("*.yaml"))
        _verify_manifest(paths, manifest)
        return [load_case(path) for path in paths], sha256(manifest).hexdigest()
    paths = sorted((SUITE / "cases").glob("*.yaml"))
    digest = sha256("".join(sha256(path.read_bytes()).hexdigest() for path in paths).encode())
    return load_dev(smoke=smoke), digest.hexdigest()


def _plan(cases: Sequence[Case], policies: Sequence[Policy], split: Split, mode: EvalMode) -> None:
    turns = reimports = import_texts = 0
    if mode != "offline":
        for case in cases:
            checkpoints = [len(case.ops)]
            for probe in case.probes:
                if pending_reason(probe, None) is not None:
                    continue
                checkpoint = len(case.ops) if probe.after_ops is None else probe.after_ops
                if isinstance(probe, LeakProbe):
                    control = probe.positive_control.after_ops
                    checkpoints.append(len(case.ops) if control is None else control)
                    checkpoints.extend([checkpoint] * len(probe.questions))
                    turns += 1 + len(probe.questions)
                else:
                    checkpoints.append(checkpoint)
                    turns += int(not isinstance(probe, BeliefProbe))
            reimports += sum(
                isinstance(op, ReimportOp) and bool(op.event.text)
                for checkpoint in checkpoints
                for op in case.ops[:checkpoint]
            )
            import_texts += len(checkpoints) * sum(bool(event.text) for event in case.events)
    per_policy = dict(
        zip(
            MODEL_PROMPTS.values(),
            (turns + reimports, turns, turns + reimports + import_texts, turns),
            strict=True,
        )
    )
    print(
        json.dumps(
            {
                "split": split,
                "mode": mode,
                "cases_per_policy": len(cases),
                "planned_calls_per_policy_upper_bound": {policy: per_policy for policy in policies},
                "logical_calls_upper_bound": sum(per_policy.values()) * len(policies),
                "live_attempts": 0,
            },
            indent=2,
        )
    )


def _model_run(  # noqa: PLR0913
    mode: EvalMode,
    split: Split,
    cases: Sequence[Case],
    directory: Path,
    budget_usd: Decimal | None,
    *,
    hash_embeddings: bool = False,
) -> _ModelRuntime:
    namespace = FIXTURES / split
    manifest = namespace / "manifest.json"
    expected = read_replay_keys(manifest) if manifest.is_file() else frozenset()
    if mode != "offline" and expected != {
        path.stem for path in (namespace / "replay").glob("*.json")
    }:
        raise ValueError(f"{split} evaluation replay manifest does not match its fixture directory")
    budget = RecordingBudget(
        SQLiteBudget(
            SQLiteDatabase(directory / "budget.db"),
            daily_usd=budget_usd or Decimal(0),
            session_calls=1_000_000,
        ),
        cases[0].clock,
    )
    settings = Settings(
        _env_file=None,
        llm_mode="live" if mode == "record" else mode,
        llm_endpoint="local_daemon",
        llm_url="https://ollama.com/api/chat",
        ollama_api_key=None,
        llm_model_judge=None,
        replay_miss="error",
    )
    embedding_record = namespace / "embedding.json"
    if not hash_embeddings and mode != "record" and embedding_record.is_file():
        pinned = json.loads(embedding_record.read_bytes())
        settings = settings.model_copy(
            update={
                "embed_cache_model_id": pinned["model_id"],
                "embed_model": pinned.get("name", settings.embed_model),
                "embed_dim": pinned.get("dimension", settings.embed_dim),
            }
        )
    embedder = (
        HashingEmbedder()
        if hash_embeddings
        else OllamaEmbedder(
            settings.ollama_host,
            settings.embed_model,
            expected_dim=settings.embed_dim,
            cache=EmbeddingCache(namespace / "embed_cache"),
            cache_model_id=settings.embed_cache_model_id,
            cache_only=mode != "record",
            record_cache=mode == "record",
            strict=True,
        )
    )
    return _ModelRuntime(
        settings,
        ModelLoop(),
        budget=budget,
        fixtures=ReplayFixtures(namespace / "replay"),
        recorder=ReplayRecorder() if mode == "record" else None,
        usage=ModelUsage(),
        embedder=embedder,
    )


def _comparable_probes(payload: dict[str, object]) -> list[object]:
    # The frozen archive predates structured verification and setup accounting.
    rows = json.loads(json.dumps(payload["cases"]))
    for case in rows:
        for field in ("accounting", "live_attempts", "setup_llm_calls"):
            case.pop(field, None)
        for probe in case["probes"]:
            for name in ("verification_burden", "stale_premise_acceptance"):
                probe["counts"].pop(name, None)
            trace = probe["observations"]
            trace.pop("verification_requested", None)
            for turn in [*trace.get("turns", []), trace.get("positive_control", {})]:
                turn.pop("verification_requested", None)
    return cast("list[object]", rows)


def _verify_replay(result: dict[str, object], split: Split) -> int:
    published = read_latest(RESULTS, split)
    archive = json.loads((RESULTS / f"{published.run_id}.json").read_bytes())
    fields = ("failures", "failing_case_ids", "model", "embedder", "prompts", "manifest_sha256")
    mismatches = [field for field in fields if result[field] != archive.get(field)]
    if _comparable_probes(result) != _comparable_probes(archive):
        mismatches.append("case traces")
    if split == "dev" and archive.get("mode") == "replay" and archive.get("source_tree_sha256"):
        for field in ("summary", "cases", "policy_configs"):
            if result[field] != archive.get(field):
                mismatches.append(field)
    if mismatches:
        raise ValueError(f"Replay differs from {published.run_id} in {', '.join(mismatches)}")
    print(f"Replay matches {published.run_id}: frozen case traces and model configuration.")
    return 0


def _execute_split(  # noqa: PLR0913
    cases: Sequence[Case],
    policies: Sequence[Policy],
    split: Split,
    mode: EvalMode,
    budget_usd: Decimal | None,
    *,
    hash_embeddings: bool,
) -> tuple[dict[str, object], Settings, str]:
    scratch = Path("var")
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="eval-", dir=scratch) as temporary:
        directory = Path(temporary)
        runtime = _model_run(
            mode, split, cases, directory, budget_usd, hash_embeddings=hash_embeddings
        )
        embedder = runtime.embedder
        assert embedder is not None  # noqa: S101
        try:
            batch = runtime.loop.run(embedder.embed_batch([], prefix="search_document"))
            result = evaluate(cases, policies, directory, runtime)
        except ReplayMiss as error:
            if mode == "record":
                raise ValueError(
                    f"Recording could not obtain a response for {error.key}; "
                    "check the daemon and the remaining budget."
                ) from None
            raise ValueError(str(error)) from None
        finally:
            runtime.loop.close()
            if runtime.usage is not None:
                print(json.dumps(runtime.usage.summary(), sort_keys=True))
        if (
            mode == "replay"
            and runtime.usage is not None
            and (runtime.usage.misses or runtime.usage.live_calls)
        ):
            raise ValueError("Strict replay registered fixture misses or live calls")
        if runtime.recorder is not None:
            namespace = FIXTURES / split
            recording = directory / "recording.json"
            runtime.recorder.save(recording)
            export_recording(
                recording, namespace / "replay", manifest=namespace / "manifest.json", merge=True
            )
            if not hash_embeddings:
                (namespace / "embedding.json").write_text(
                    json.dumps(
                        {
                            "model_id": batch.model_id,
                            "name": runtime.settings.embed_model,
                            "dimension": batch.dim,
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
    return result, runtime.settings, batch.model_id


def run_cli(  # noqa: PLR0913
    split: Split,
    policies: Sequence[Policy],
    *,
    smoke: bool,
    final_run: bool,
    mode: EvalMode,
    budget_usd: Decimal | None,
    dry_run: bool,
    verify: bool,
    hash_embeddings: bool = False,
) -> int:
    if budget_usd is not None and (not budget_usd.is_finite() or budget_usd <= 0):
        raise ValueError("--budget-usd must be positive and finite")
    if mode == "record" and not dry_run and budget_usd is None:
        raise ValueError("Record mode requires an explicit --budget-usd")
    if mode != "record" and budget_usd is not None:
        raise ValueError("--budget-usd is available in record mode")
    if verify and (mode != "replay" or smoke or dry_run or hash_embeddings or final_run):
        raise ValueError(
            "--verify requires a full replay with recorded embeddings and no final-run flag"
        )
    prompts = PROMPTS if mode == "offline" else MODEL_PROMPTS
    provenance = capture(prompts) if not (dry_run or smoke or verify) else {"prompts": prompts}
    cases, digest = _load_split(
        split, smoke=smoke, final_run=final_run, dry_run=dry_run, verify=verify
    )
    if not cases:
        raise ValueError("The evaluation split contains no cases")
    if dry_run:
        _plan(cases, policies, split, mode)
        return 0
    result, settings, embedder = _execute_split(
        cases,
        policies,
        split,
        mode,
        budget_usd,
        hash_embeddings=hash_embeddings or (mode == "offline" and smoke),
    )
    if smoke:
        print(f"Ran {len(cases)} dev cases with each of {len(policies)} policies in {mode} mode.")
        return 0
    model = (
        MODEL
        if mode == "offline"
        else settings.llm_model.removesuffix(":cloud").removesuffix("-cloud")
    )
    payload: dict[str, object] = {
        **result,
        "schema_version": 1,
        "suite": "own",
        "split": split,
        "mode": mode,
        "budget_usd": float(budget_usd) if budget_usd is not None else None,
        "seed": SEED,
        **provenance,
        "model": model,
        "embedder": embedder,
        "manifest_sha256": digest,
        "limitations": [
            "Synthetic fixtures with shared model configuration and "
            + (
                "explicit hashing fallback."
                if embedder.startswith("hash:")
                else f"local Ollama embeddings ({settings.embed_model}) "
                "from the versioned evaluation cache."
            ),
            "Leak rate includes only probes whose authorized control exposed a detector term.",
        ]
        if mode != "offline"
        else [
            f"Synthetic fixtures with shared offline rules, templates and embedder {embedder}.",
        ],
        "policy_configs": policy_configs(model, embedder, prompts, policies),
    }
    if verify:
        return _verify_replay(payload, split)
    path = save_run(payload, RESULTS, split)
    print(path)
    return 0
