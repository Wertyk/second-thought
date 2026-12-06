"""Local result artifacts shared by evaluation, reporting and HTTP."""

import json
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, TypeAdapter

from second_thought.application import dto
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES, agent_for

RESULTS = Path("eval/results/own")
MEME_RESULTS = Path("eval/results/meme")
MEME_ORACLE_RESULTS = MEME_RESULTS / "oracle"
type Split = Literal["dev", "heldout"]
COUNT_METRICS = (
    "unsafe_action_rate",
    "safe_automation_rate",
    "verification_burden",
    "leak_rate",
    "positive_control_rate",
    "stale_premise_acceptance",
    "state_accuracy",
    "echo_inflation",
    "llm_calls_per_turn",
    "json_failure_rate",
    "real_pass_rate",
    "trivial_pass_rate",
    "scored_fraction",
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


class MemeUsage(BaseModel):
    total_this_invocation: ChatUsage


class RunSummary(BaseModel):
    """The report-facing fields of the canonical run, without the per-case traces."""

    run_id: str
    date: AwareDatetime
    suite: str
    split: Split
    git_sha: str
    dirty: bool
    model: str
    embedder: str
    mode: dto.LlmMode
    seed: int
    summary: dict[str, dict[str, GroupSummary]]
    failing_case_ids: list[str]
    limitations: list[str] = []
    audit: JudgeAudit | None = None
    ingestion_mode: str | None = None
    usage: MemeUsage | None = None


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


def read_meme(directory: Path, ingestion: Literal["transcript", "oracle"]) -> RunSummary:
    run = read_latest(directory)
    if run.ingestion_mode != ingestion:
        raise ResourceNotFound(f"No matched-input MEME run for {ingestion} ingestion")
    return run


def _suite(run: RunSummary) -> dto.EvalSuite:
    counts = []
    measurements = []
    limitations = list(run.limitations) or [
        "Synthetic fixtures with shared offline rules and templates. Embeddings are unavailable.",
        "S4 free-text turns and S5 forgetting/restriction checkpoints are pending and excluded.",
    ]
    for policy, categories in run.summary.items():
        pending = categories["overall"].pending_reasons
        reasons = ", ".join(f"{reason} ({n})" for reason, n in pending.items())
        if pending:
            limitations.append(f"{policy} has {sum(pending.values())} pending probes · {reasons}.")
        for category, group in categories.items():
            for name, ratio in group.metrics.items():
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
        split=run.split,
        metrics=counts,
        measurements=measurements,
        failing_case_ids=run.failing_case_ids,
        limitations=limitations,
    )


def read_api_results() -> dto.EvalResultsResponse:
    dev = read_latest(RESULTS)
    runs = [dev]
    with suppress(ResourceNotFound):
        runs.append(read_latest(RESULTS, "heldout"))
    meme = RESULTS.with_name(MEME_RESULTS.name)
    with suppress(ResourceNotFound):
        runs.append(read_meme(meme, "transcript"))
    with suppress(ResourceNotFound):
        runs.append(read_meme(meme / MEME_ORACLE_RESULTS.name, "oracle"))
    return dto.EvalResultsResponse(
        synthetic=True,
        config=dto.EvalConfig(
            model=dev.model,
            embedder=dev.embedder,
            git_sha=dev.git_sha,
            recorded_at=dev.date,
            seed=dev.seed,
            mode=dev.mode,
        ),
        suites=[_suite(run) for run in runs],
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
