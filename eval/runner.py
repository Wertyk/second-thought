"""Run the frozen own suite against separate offline ledger engines."""

import subprocess
from collections import Counter
from collections.abc import Sequence
from hashlib import sha256
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import get_args

from eval.metrics import CaseOutcome, ProbeOutcome, summarize
from eval.probes import observe, pending_reason
from eval.suite.schema import (
    ActionProbe,
    AdvanceClockOp,
    Case,
    Category,
    ConfirmOp,
    CorrectOp,
    ForgetOp,
    Probe,
    ReimportOp,
    RestrictOp,
    SuiteEvent,
    load_case,
)
from second_thought.application import dto
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.application.use_cases.run_eval import Policy
from second_thought.bootstrap import build_eval_engine
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.eval.artifacts import RESULTS, GroupSummary, Split, save_run
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.sqlite.operations import action_id

SUITE = Path("eval/suite")
SEED = 42  # No sampling or stochastic model calls in offline mode.
MODEL = "offline-rules-v1"
EMBEDDER = "none"
PROMPTS = {
    "extraction": "offline-rules-v1",
    "turn_understanding": "offline-rules-v1",
    "answer": "chat-turn-templates-v1",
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


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()  # noqa: S603, S607


def _event(event: SuiteEvent) -> dto.EventRequest:
    return dto.EventRequest.model_validate(event.model_dump())


def _replay(
    case: Case, policy: Policy, registry: Registry, path: Path, after_ops: int
) -> LedgerEngine:
    engine = build_eval_engine(
        path, case.clock, case.subject, registry, policy=policy, fixture_id=case.id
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
            case _:
                raise ValueError(f"Unavailable operation {op.op} reached replay")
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


def _run_case(case: Case, policy: Policy, registry: Registry, directory: Path) -> CaseOutcome:
    available = next(
        (index for index, op in enumerate(case.ops) if isinstance(op, (ForgetOp, RestrictOp))),
        len(case.ops),
    )
    sequence = count()

    def fork(after_ops: int) -> LedgerEngine:
        return _replay(case, policy, registry, directory / f"{next(sequence)}.db", after_ops)

    # Replay supported operations even when every final-checkpoint probe is pending.
    fork(available)
    results = []
    rules = OfflineRules(registry)
    for index, probe in enumerate(case.probes, start=1):
        checkpoint = len(case.ops) if probe.after_ops is None else probe.after_ops
        reason = pending_reason(probe, checkpoint, available, len(case.ops), rules)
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
    return CaseOutcome(
        id=case.id,
        category=case.category,
        policy=policy,
        applied_ops=available,
        pending_ops=[op.op for op in case.ops[available:]],
        probes=results,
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
    cases: Sequence[Case], policies: Sequence[Policy], directory: Path
) -> dict[str, object]:
    registry = load_registry()
    rows = [
        _run_case(case, policy, registry, directory / policy / case.id)
        for policy in policies
        for case in cases
    ]
    groups = {}
    for policy in policies:
        subsets = {}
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
            ).model_dump(mode="json")
        groups[policy] = subsets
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
        "summary": groups,
        "cases": [row.model_dump(mode="json") for row in rows],
        "failures": failures,
        "failing_case_ids": sorted({str(item["case_id"]) for item in failures}),
    }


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


def run_cli(split: Split, policies: Sequence[Policy], smoke: bool, final_run: bool) -> int:
    manifest = (SUITE / "MANIFEST.sha256").read_bytes()
    digest = sha256(manifest).hexdigest()
    if split == "heldout":
        if smoke:
            raise ValueError("Smoke evaluation supports the dev split only")
        claim_final_run(RESULTS, manifest, authorized=final_run)
        paths = sorted((SUITE / "heldout").glob("*.yaml"))
        _verify_manifest(paths, manifest)
        cases = [load_case(path) for path in paths]
    else:
        cases = load_dev(smoke=smoke)
    if not cases:
        raise ValueError("The evaluation split contains no cases")
    scratch = Path("var")
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="eval-", dir=scratch) as temporary:
        result = evaluate(cases, policies, Path(temporary))
    if smoke:
        print(f"Ran {len(cases)} dev cases with each of {len(policies)} policies offline.")
        return 0
    path = save_run(
        {
            **result,
            "schema_version": 1,
            "suite": "own",
            "split": split,
            "mode": "offline",
            "seed": SEED,
            "git_sha": _git("rev-parse", "HEAD"),
            "dirty": bool(
                _git(
                    "status",
                    "--porcelain",
                    "--",
                    ".",
                    ":(exclude)eval/results",
                    ":(exclude)README.md",
                    ":(exclude)docs/results.md",
                )
            ),
            "model": MODEL,
            "embedder": EMBEDDER,
            "prompts": PROMPTS,
            "manifest_sha256": digest,
            "policy_configs": {
                policy: {
                    **POLICY_CONFIGS[policy],
                    "model": MODEL,
                    "embedder": EMBEDDER,
                    "prompts": PROMPTS,
                }
                for policy in policies
            },
        },
        RESULTS,
        split,
    )
    print(path)
    return 0
