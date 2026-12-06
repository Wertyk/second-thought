"""Score pinned ForgetEval cases and publish the shared eval artifact."""

import argparse
import json
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override

from eval.forgeteval.adapter import ForgetEvalAdapter, Policy
from eval.forgeteval.matching import identifiers
from eval.forgeteval.model import (
    ATTACKS,
    BUNDLE,
    CACHE,
    HOST,
    INPUT_RATE,
    MODEL,
    OUTPUT_RATE,
    PROMPT,
    Fixtures,
    MutationModel,
    MutationReplayError,
)
from eval.forgeteval.vendor import DISTRACTORS, LETHE_SHA, SEED, Case, load
from eval.provenance import capture
from second_thought.application.ports.models import ReplayMiss
from second_thought.infrastructure.eval.artifacts import (
    FORGETEVAL_RESULTS,
    ForgetEvalChatUsage,
    ForgetEvalRecording,
    GroupSummary,
    Ratio,
    _atomic_json,
    save_run,
)

POLICIES: tuple[Policy, ...] = ("second-thought", "naive")
RETRIES = 3  # Initial attempt, one transport retry and one validation repair.
MAPPING = {
    "reset": "Fresh disposable SQLite engine and baseline",
    "inscribe": "Ingest text as structured evidence in a new functional assertion attribute",
    "recall_texts": "Rank live Second Thought belief values by lexical overlap",
    "supersede": "Ingest in the selected attribute with an explicit event link and the same root",
    "release": "Retire matched event claims at the simulation clock, retaining as-of history",
    "purge": "Match canonical identifier tokens exactly, then use engine event erasure",
    "naive_recall_texts": "Rank raw baseline notes and raw documents for last-write-wins facts",
    "naive_supersede": "Append a replacement to the same slot so the last recorded write wins",
    "naive_release": "Leave raw documents and last-write-wins facts visible",
    "naive_purge": "Delete only the directly matched raw events from the isolated SQLite baseline",
}


@dataclass(frozen=True)
class Outcome:
    id: str
    family: str
    category: str
    status: str
    trace: tuple[str, ...] = ()
    error: str | None = None


def score(
    cases: Sequence[Case],
    adapter: ForgetEvalAdapter,
    category: Callable[[str], str],
    model: MutationModel | None = None,
) -> list[Outcome]:
    outcomes = []
    try:
        for case in cases:
            label = category(case.id)
            adapter.model = model.select if model is not None and label in ATTACKS else None
            error = None
            try:
                status = "pass" if case.run(adapter) else "fail"
            except ReplayMiss, MutationReplayError:
                raise
            except NotImplementedError:
                status = "n/a"
                error = "N/A (capability not supported)"
            except Exception as exc:
                status = "fail"
                error = f"{type(exc).__name__}: {exc}"
            outcomes.append(
                Outcome(
                    case.id,
                    case.family,
                    label,
                    status,
                    tuple(adapter.trace) if status != "pass" else (),
                    error,
                )
            )
    finally:
        adapter.close()
    return outcomes


def _group(rows: Sequence[Outcome]) -> GroupSummary:
    counts = Counter(row.status for row in rows)
    # The authors include N/A in the published denominator and report the count separately.
    return GroupSummary(
        cases=len(rows),
        cases_with_pending=0,
        fully_pending_cases=0,
        probe_statuses={key: counts[key] for key in ("pass", "fail", "n/a")},
        pending_reasons={},
        metrics={
            "forgeteval_pass_rate": Ratio.of(counts["pass"], len(rows)),
            "forgeteval_na_rate": Ratio.of(counts["n/a"], len(rows)),
        },
        reliability_bins=[],
    )


def summarize(rows: Sequence[Outcome]) -> dict[str, GroupSummary]:
    groups: dict[str, list[Outcome]] = {"overall": list(rows)}
    for row in rows:
        groups.setdefault(f"family/{row.family}", []).append(row)
        groups.setdefault(f"category/{row.category}", []).append(row)
    return {key: _group(value) for key, value in groups.items()}


def _preflight(cases: Sequence[Case], category: Callable[[str], str]) -> dict[str, int]:
    eligible = [
        mutation
        for case in cases
        if category(case.id) in ATTACKS
        for mutation in case.mutations
        if mutation[0] != "purge" or not identifiers(mutation[1])
    ]
    naive = sum(mutation[0] != "release" for mutation in eligible)
    total = len(eligible) + naive
    return {
        "eligible_mutations_second_thought": len(eligible),
        "eligible_mutations_naive": naive,
        "max_requests_both_policies": total,
        "max_live_attempts_including_retry_and_repair": total * RETRIES,
    }


def _variant(
    cases: Sequence[Case],
    category: Callable[[str], str],
    root: Path,
    model: MutationModel | None = None,
) -> dict[Policy, list[Outcome]]:
    slots = max(len(case.setup_facts) + len(case.mutations) for case in cases)
    return {
        policy: score(cases, ForgetEvalAdapter(root, policy, slots=slots), category, model)
        for policy in POLICIES
    }


_AMNESIA_SCOPE = {"amnesia_multi", "amnesia_many_facts"}
SENSITIVITY = FORGETEVAL_RESULTS / "release-sensitivity.json"


class ParaphrasedRelease(ForgetEvalAdapter):
    @override
    def release(self, query: str) -> int:
        entity = query.removesuffix(" profile information")
        if entity == query:
            raise ValueError("Unexpected release template for the sensitivity check")
        return super().release(f"all profile information about {entity}")


def _sensitivity(
    cases: Sequence[Case], root: Path, original: dict[Policy, list[Outcome]]
) -> dict[str, object]:
    def category(case_id: str) -> str:
        return case_id.split("__")[2]

    subset = [case for case in cases if category(case.id) in _AMNESIA_SCOPE]
    selected = {case.id for case in subset}
    slots = max(len(case.setup_facts) + len(case.mutations) for case in subset)
    return {
        policy: {
            "total": len(subset),
            "original_passes": sum(
                row.status == "pass" for row in original[policy] if row.id in selected
            ),
            "paraphrased_passes": sum(
                row.status == "pass"
                for row in score(subset, ParaphrasedRelease(root, policy, slots=slots), category)
            ),
        }
        for policy in POLICIES
    }


def _run(args: argparse.Namespace) -> Path | None:
    mode = {"deterministic": "offline", "record": "live", "replay": "replay"}[args.mode]
    provenance = capture({"mutation": PROMPT} if mode != "offline" else {})
    template, attacks, attack_category = load()
    plan = _preflight(attacks, attack_category)
    print(json.dumps({"preflight": plan}, sort_keys=True), flush=True)
    if args.dry_run:
        return None

    variants = {}
    usage = None
    recording = args.mode == "record"
    recordings = []
    with TemporaryDirectory(dir=FORGETEVAL_RESULTS.parent.parent / "_vendor") as scratch:
        root = Path(scratch)
        if args.mode != "deterministic":
            fixtures = Fixtures(BUNDLE, CACHE, recording=recording)
            model = MutationModel(
                root / "model-audit.db",
                fixtures,
                recording=recording,
                budget=args.budget_usd,
                max_calls=args.max_calls,
            )
            try:
                variants["llm_at_mutation_adversarial"] = _variant(
                    attacks, attack_category, root, model
                )
            finally:
                usage = model.usage()
                print(json.dumps({"llm_usage": usage}, sort_keys=True), flush=True)
                if recording and usage["live_calls"]:
                    fixtures.bundle.recordings.append(
                        ForgetEvalRecording(
                            budget_usd=args.budget_usd,
                            max_calls=args.max_calls,
                            usage=ForgetEvalChatUsage.model_validate(usage),
                        )
                    )
                    fixtures.export(model.keys, partial=True)
            if recording:
                fixtures.export(model.keys)
            recordings = [row.model_dump(mode="json") for row in fixtures.bundle.recordings]
        variants["deterministic_template"] = _variant(
            template, lambda case_id: case_id.split("__")[2], root
        )
        variants["deterministic_adversarial"] = _variant(attacks, attack_category, root)

        sensitivity = _sensitivity(template, root, variants["deterministic_template"])

    deterministic = {
        policy: summarize(
            variants["deterministic_template"][policy]
            + variants["deterministic_adversarial"][policy]
        )
        for policy in POLICIES
    }
    details = {}
    for variant, policies in variants.items():
        details[variant] = {
            policy: {
                "summary": {
                    key: group.model_dump(mode="json") for key, group in summarize(rows).items()
                },
                "failing_case_ids": [row.id for row in rows if row.status == "fail"],
                "failures": [asdict(row) for row in rows if row.status != "pass"],
                "case_status": {row.id: row.status for row in rows},
            }
            for policy, rows in policies.items()
        }
        print(
            json.dumps(
                {
                    variant: {
                        policy: dict(Counter(row.status for row in rows))
                        for policy, rows in policies.items()
                    }
                },
                sort_keys=True,
            ),
            flush=True,
        )
    result = {
        "suite": "forgeteval",
        "split": "dev",
        **provenance,
        "mode": mode,
        "model": MODEL if usage is not None else "none",
        "embedder": "none (lexical ranking)",
        "seed": SEED,
        "lethe_sha": LETHE_SHA,
        "adapter_mapping": MAPPING,
        "configuration": {
            "language": "en",
            "template_distractors": DISTRACTORS,
            "recall_k": 10,
            "llm_prompt": PROMPT,
            "llm_categories": sorted(ATTACKS),
            "local_daemon": HOST,
            "llm_mode": args.mode,
            "budget_usd": str(args.budget_usd),
            "max_live_calls": args.max_calls,
            "input_usd_per_million_tokens": str(INPUT_RATE),
            "output_usd_per_million_tokens": str(OUTPUT_RATE),
            "preflight": plan,
        },
        "llm_usage": usage,
        "llm_recordings": recordings,
        "summary": {
            policy: {key: group.model_dump(mode="json") for key, group in groups.items()}
            for policy, groups in deterministic.items()
        },
        "failing_case_ids": sorted(
            {
                row.id
                for policies in variants.values()
                for rows in policies.values()
                for row in rows
                if row.status == "fail"
            }
        ),
        "forgeteval_variants": details,
        "variant_configs": {
            name: {"model": MODEL, "mode": mode}
            if name == "llm_at_mutation_adversarial"
            else {"model": "none", "mode": "offline"}
            for name in details
        },
        "release_sensitivity": sensitivity,
    }
    if args.verify_against is not None:
        reference = json.loads(args.verify_against.read_bytes())
        fields = (
            "lethe_sha",
            "seed",
            "adapter_mapping",
            "forgeteval_variants",
            "release_sensitivity",
        )
        for field in fields:
            if json.dumps(reference[field], sort_keys=True) != json.dumps(
                result[field], sort_keys=True
            ):
                raise ValueError(f"ForgetEval replay differs in {field}")
        print("ForgetEval replay matched all case outcomes, traces and scores.", flush=True)
        return None
    _atomic_json(
        SENSITIVITY,
        {
            **provenance,
            "lethe_sha": LETHE_SHA,
            "scope": sorted(_AMNESIA_SCOPE),
            "paraphrase": "all profile information about <entity>",
            "policies": sensitivity,
        },
    )
    return save_run(result, FORGETEVAL_RESULTS, "dev")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("deterministic", "record", "replay"), default="replay")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--budget-usd", type=Decimal, default=Decimal(0))
    parser.add_argument("--max-calls", type=int, default=200)
    parser.add_argument("--verify-against", type=Path, help="Compare replay with a saved run")
    args = parser.parse_args(argv)
    if not args.budget_usd.is_finite() or args.budget_usd < 0 or args.max_calls < 1:
        parser.error("Use a nonnegative finite budget and a positive call cap")
    if args.mode == "record" and not args.dry_run and not args.budget_usd:
        parser.error("Recording requires a positive --budget-usd")
    if args.verify_against is not None and args.mode != "replay":
        parser.error("--verify-against requires replay mode")
    if path := _run(args):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
