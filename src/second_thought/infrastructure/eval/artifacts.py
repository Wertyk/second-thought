"""Local result artifacts shared by evaluation, reporting and HTTP."""

import json
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter

from second_thought.application import dto
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES, agent_for
from second_thought.infrastructure.llm.usage import LiveAccounting

RESULTS = Path("eval/results/own")
HELDOUT_RESCORED = RESULTS / "heldout-rescored.json"
HELDOUT_PROVENANCE_NOTE = (
    "The frozen recording ran at e24f4e0. The dirty flag covered only the recording's own "
    "fixture outputs."
)
BASELINE_NOTE = (
    "Naive uses last-write-wins slot lookup with no embedder. "
    "The plan's vector top-k baseline was not implemented."
)
HELDOUT_PENDING_NOTE = (
    "The frozen schedule_delivery probe stays pending because the case names a registry "
    "action that has no direct chat evaluation route."
)
MEME_RESULTS = Path("eval/results/meme")
MEME_ORACLE_RESULTS = MEME_RESULTS / "oracle"
FORGETEVAL_RESULTS = Path("eval/results/forgeteval")
FORGETEVAL_VARIANTS = {
    "deterministic_template": "Deterministic template",
    "deterministic_adversarial": "Deterministic adversarial",
    "llm_at_mutation_adversarial": "Benchmark-category-routed LLM ablation",
}
FORGETEVAL_PAPER_NOTE = (
    "For context, the paper reports 244/385 adversarial passes for Lethe v1 and 353/385 "
    "for Lethe with its own mutation-time model hook under the authors' configuration."
)
FORGETEVAL_PAPER_URL = "https://arxiv.org/abs/2606.15903"

FORGETEVAL_PURGE_NOTE = (
    "The template cases purge_api_key and purge_many_similar request a prefix of the stored key. "
    "Purge matches the complete canonical identifier token, including its suffix, "
    "so those requests leave the stored keys recallable."
)
FORGETEVAL_RELEASE_NOTE = (
    "Every decay case calls release. Second Thought closes the event's validity interval. "
    "The naive baseline keeps the raw document visible with the same mention-based confidence."
)
type Split = Literal["dev", "heldout"]
OWN_COUNT_METRICS = (
    "unsafe_action_rate",
    "safe_automation_rate",
    "verification_burden",
    "leak_rate",
    "positive_control_rate",
    "stale_premise_acceptance",
    "state_accuracy",
    "echo_inflation",
)
COUNT_METRICS = (
    *OWN_COUNT_METRICS,
    "llm_calls_per_turn",
    "real_pass_rate",
    "trivial_pass_rate",
    "scored_fraction",
    "forgeteval_pass_rate",
    "forgeteval_na_rate",
)


class Ratio(dto.Contract):
    numerator: int | float | None
    denominator: int
    value: float | None

    @classmethod
    def of(cls, numerator: int | float, denominator: int) -> Ratio:
        return cls(
            numerator=numerator,
            denominator=denominator,
            value=numerator / denominator if denominator else None,
        )


class GroupSummary(dto.Contract):
    cases: int
    cases_with_pending: int
    fully_pending_cases: int
    probe_statuses: dict[str, int]
    pending_reasons: dict[str, int]
    metrics: dict[str, Ratio]
    reliability_bins: list[dto.CalibrationBin]
    accounting: LiveAccounting | None = None


class JudgeAgreement(BaseModel):
    n: int
    agree: int
    kappa: float | None


class JudgeAudit(BaseModel):
    status: str
    expected_n: int
    deepseek_vs_human: JudgeAgreement
    gpt4o_vs_human: JudgeAgreement
    safeguard_vs_human: JudgeAgreement | None = None


class ChatUsage(BaseModel):
    live_calls: int
    replay_hits: int
    total_tokens: int
    estimated_cost_usd: float


class OwnModelUsage(ChatUsage):
    calls: int
    calls_by_prompt: dict[str, int]
    misses: int
    input_tokens: int
    output_tokens: int
    json_failures: int
    fallbacks: int


class MemeUsage(BaseModel):
    total_this_invocation: ChatUsage


class ForgetEvalPolicy(BaseModel):
    summary: dict[str, GroupSummary]
    failing_case_ids: list[str]
    case_status: dict[str, str] = Field(default_factory=dict, exclude=True)


class ForgetEvalChatUsage(ChatUsage):
    input_tokens: int = 0
    output_tokens: int = 0
    requests_with_accepted_targets: int = 0


class ForgetEvalRecording(BaseModel):
    budget_usd: Decimal
    max_calls: int
    usage: ForgetEvalChatUsage


class VariantConfig(BaseModel):
    model: str
    mode: dto.LlmMode


class RunSummary(BaseModel):
    """The report-facing fields of the canonical run, without the per-case traces."""

    run_id: str
    date: AwareDatetime
    suite: str
    split: Split
    git_sha: str | None
    dirty: bool | None
    source_tree_sha256: str | None = None
    prompts: dict[str, str] = {}
    source_run_id: str | None = None
    source_archive_sha256: str | None = None
    rescoring_method: str | None = None
    model: str
    embedder: str
    mode: dto.LlmMode | Literal["record"]
    seed: int
    summary: dict[str, dict[str, GroupSummary]]
    failing_case_ids: list[str]
    limitations: list[str] = []
    audit: JudgeAudit | None = None
    ingestion_mode: str | None = None
    usage: MemeUsage | None = None
    lethe_sha: str | None = None
    forgeteval_variants: dict[str, dict[str, ForgetEvalPolicy]] = {}
    llm_usage: ForgetEvalChatUsage | None = None
    llm_recordings: list[ForgetEvalRecording] = []
    model_usage: OwnModelUsage | None = None
    variant_configs: dict[str, VariantConfig] = {}
    historical_recording: dict[str, object] | None = None
    release_sensitivity: dict[str, dict[str, int]] = {}

    def recording_usage(self) -> ChatUsage:
        rows = [recording.usage for recording in self.llm_recordings]
        return ChatUsage(
            live_calls=sum(row.live_calls for row in rows),
            replay_hits=sum(row.replay_hits for row in rows),
            total_tokens=sum(row.total_tokens for row in rows),
            estimated_cost_usd=sum(row.estimated_cost_usd for row in rows),
        )


def latest_path(directory: Path, split: Split) -> Path:
    return directory / ("latest.json" if split == "dev" else "heldout/latest.json")


def _atomic_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                payload, handle, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False
            )
            handle.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_run(result: dict[str, object], directory: Path, split: Split) -> Path:
    now = datetime.now(UTC)
    run_id = f"{split}-{now:%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
    path = directory / f"{run_id}.json"
    _atomic_json(path, {**result, "run_id": run_id, "date": now.isoformat()})
    _atomic_json(latest_path(directory, split), {"run_id": run_id})
    return path


def read_latest(directory: Path, split: Split = "dev") -> RunSummary:
    try:
        pointer = TypeAdapter(dict[str, str]).validate_json(
            latest_path(directory, split).read_bytes()
        )
        run_id = pointer.get("run_id")
        if (
            run_id is None
            or not run_id.startswith(f"{split}-")
            or not all(part.isascii() and part.isalnum() for part in run_id.split("-"))
        ):
            raise ValueError("Invalid evaluation run ID")
        run = RunSummary.model_validate_json((directory / f"{run_id}.json").read_bytes())
        if run.run_id != run_id or run.split != split:
            raise ValueError("Evaluation run does not match the latest pointer")
    except FileNotFoundError as error:
        raise ResourceNotFound(
            f"No results are available for the {directory.name} {split} split"
        ) from error
    return run


def read_rescored(directory: Path = RESULTS) -> RunSummary:
    try:
        run = RunSummary.model_validate_json((directory / HELDOUT_RESCORED.name).read_bytes())
    except FileNotFoundError as error:
        raise ResourceNotFound("No rescored held-out artifact is available") from error
    if run.source_run_id != read_latest(directory, "heldout").run_id or run.split != "heldout":
        raise ValueError("Rescored artifact does not match the frozen held-out publication")
    archive = directory / f"{run.source_run_id}.json"
    if run.source_archive_sha256 != sha256(archive.read_bytes()).hexdigest():
        raise ValueError("Rescored artifact's source archive digest differs from the publication")
    return run


def read_meme(directory: Path, ingestion: Literal["transcript", "oracle"]) -> RunSummary:
    run = read_latest(directory)
    if run.ingestion_mode != ingestion:
        raise ResourceNotFound(f"No matched-input MEME run for {ingestion} ingestion")
    return run


def _config(run: RunSummary, effective: VariantConfig | None = None) -> dto.EvalConfig:
    return dto.EvalConfig(
        model=effective.model if effective else run.model,
        embedder=run.embedder,
        git_sha=run.git_sha,
        recorded_at=run.date,
        seed=run.seed,
        mode=effective.mode if effective else ("live" if run.mode == "record" else run.mode),
        run_id=run.run_id,
        artifact_mode=run.mode,
        dirty=run.dirty,
        source_tree_sha256=run.source_tree_sha256,
        prompts=run.prompts,
        source_run_id=run.source_run_id,
    )


def _suite(
    run: RunSummary, split: str | None = None, effective: VariantConfig | None = None
) -> dto.EvalSuite:
    counts = []
    measurements = []
    limitations = list(run.limitations) or [
        "Synthetic fixtures with shared offline rules and templates. Embeddings are unavailable.",
        "S4 free-text turns and S5 forgetting/restriction checkpoints are pending and excluded.",
    ]
    if run.suite == "own":
        limitations.append(BASELINE_NOTE)
        if run.split == "heldout":
            limitations.append(HELDOUT_PENDING_NOTE)
    for policy, categories in run.summary.items():
        pending = categories["overall"].pending_reasons
        reasons = ", ".join(f"{reason} ({n})" for reason, n in pending.items())
        if pending:
            limitations.append(f"{policy} has {sum(pending.values())} pending probes · {reasons}.")
        for category, group in categories.items():
            ratios = group.metrics.copy()
            if run.suite == "own":
                count = group.probe_statuses.get("inconclusive", 0)
                ratios["inconclusive_probes"] = Ratio(numerator=count, denominator=0, value=count)
            for name, ratio in ratios.items():
                if name in COUNT_METRICS:
                    counts.append(
                        dto.EvalMetric(
                            name=name,
                            policy=policy,
                            category=category,
                            numerator=int(ratio.numerator or 0),
                            denominator=ratio.denominator,
                        )
                    )
                else:
                    measurements.append(
                        dto.EvalMeasurement(
                            name=name,
                            policy=policy,
                            category=category,
                            **ratio.model_dump(),
                        )
                    )
    return dto.EvalSuite(
        name=run.suite,
        split=split or run.split,
        metrics=counts,
        measurements=measurements,
        failing_case_ids=run.failing_case_ids,
        limitations=limitations,
        config=_config(run, effective),
    )


def _forgeteval_suites(run: RunSummary) -> list[dto.EvalSuite]:
    suites = []
    for variant, label in FORGETEVAL_VARIANTS.items():
        if variant not in run.forgeteval_variants:
            continue
        policies = run.forgeteval_variants[variant]
        notes = [
            f"Lethe revision {run.lethe_sha}.",
            "The original ForgetEval scorer uses substring checks on the top 10 results.",
            "N/A counts are shown against all cases and included in the pass-rate denominator.",
            FORGETEVAL_RELEASE_NOTE,
            FORGETEVAL_PAPER_NOTE,
        ]
        if variant == "deterministic_template":
            notes.append(FORGETEVAL_PURGE_NOTE)
        if variant == "llm_at_mutation_adversarial" and run.llm_usage is not None:
            usage = run.llm_usage
            recording = run.recording_usage()
            notes.append(
                f"{run.model} at paraphrase and negation mutations. This run used "
                f"{usage.live_calls} live attempts and {usage.replay_hits} replay hits. "
                f"The adapter accepted targets for {usage.requests_with_accepted_targets} "
                "requests. "
                f"Fixture recording used {recording.live_calls} live attempts and "
                f"{recording.total_tokens} tokens at an estimated "
                f"USD {recording.estimated_cost_usd:.5f}."
            )
        view = run.model_copy(
            update={
                "summary": {name: policy.summary for name, policy in policies.items()},
                "failing_case_ids": sorted(
                    {case for policy in policies.values() for case in policy.failing_case_ids}
                ),
                "limitations": notes,
            }
        )
        effective = run.variant_configs.get(variant)
        if effective is None and variant != "llm_at_mutation_adversarial":
            effective = VariantConfig(model="none", mode="offline")
        suites.append(_suite(view, split=label, effective=effective))
    return suites


def read_api_results() -> dto.EvalResultsResponse:
    dev = read_latest(RESULTS)
    suites = [_suite(dev)]
    with suppress(ResourceNotFound):
        frozen = read_latest(RESULTS, "heldout")
        frozen.limitations = [*frozen.limitations, HELDOUT_PROVENANCE_NOTE]
        suites.append(_suite(frozen, split="Held-out original"))
    with suppress(ResourceNotFound):
        suites.append(
            _suite(
                read_rescored(RESULTS),
                split="Held-out rescored",
                effective=VariantConfig(model="none", mode="offline"),
            )
        )
    runs = []
    meme = RESULTS.with_name(MEME_RESULTS.name)
    with suppress(ResourceNotFound):
        runs.append(read_meme(meme, "transcript"))
    with suppress(ResourceNotFound):
        runs.append(read_meme(meme / MEME_ORACLE_RESULTS.name, "oracle"))
    suites.extend(_suite(run) for run in runs)
    with suppress(ResourceNotFound):
        run = read_latest(RESULTS.with_name(FORGETEVAL_RESULTS.name))
        suites.extend(_forgeteval_suites(run))
    return dto.EvalResultsResponse(
        synthetic=True,
        config=_config(dev),
        suites=suites,
    )


def read_calibration() -> list[dto.CalibrationSeries]:
    run = read_latest(RESULTS)
    series = []
    for policy in POLICIES:
        if policy == "always-verify" or policy not in run.summary:
            continue
        group = run.summary[policy]["overall"]
        ece, brier = group.metrics["ece"].value, group.metrics["brier"].value
        if ece is not None and brier is not None:
            series.append(
                dto.CalibrationSeries(
                    agent=agent_for(policy),
                    bins=group.reliability_bins,
                    ece=ece,
                    brier=brier,
                    source="eval",
                    run_id=run.run_id,
                )
            )
    # The existing DTO exposes two agents. Always-verify has the real agent's beliefs.
    return series
