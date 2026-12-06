"""Render the README and developer report from the latest dev run."""

from contextlib import suppress
from pathlib import Path

from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES
from second_thought.infrastructure.eval.artifacts import (
    MEME_ORACLE_RESULTS,
    MEME_RESULTS,
    RESULTS,
    JudgeAgreement,
    Ratio,
    RunSummary,
    read_latest,
    read_meme,
)

_START = "<!-- RESULTS:START -->"
_END = "<!-- RESULTS:END -->"
_MEME_START = "<!-- MEME:START -->"
_MEME_END = "<!-- MEME:END -->"
_HEADLINES = (
    "unsafe_action_rate",
    "safe_automation_rate",
    "verification_burden",
    "leak_rate",
    "state_accuracy",
    "echo_inflation",
)


def _ratio(metric: Ratio) -> str:
    n, d, value = metric.numerator, metric.denominator, metric.value
    if n is None:
        return "— (null/0)"
    fraction = f"{n:.6g}/{d}"
    if value is None:
        return f"— ({fraction})"
    return f"{value:.6g} ({fraction})"


def _replace_block(readme: str, body: str) -> str:
    if _START not in readme and _END not in readme:
        separator = "\n" if readme.endswith("\n") else "\n\n"
        readme = f"{readme}{separator}## Evaluation\n\n{_START}\n{_END}\n"
    return _replace_markers(readme, body, _START, _END)


def _replace_markers(readme: str, body: str, start: str, end: str) -> str:
    if (
        readme.count(start) != 1
        or readme.count(end) != 1
        or readme.index(start) > readme.index(end)
    ):
        raise ValueError("README must have one ordered pair of results markers")
    left, _, rest = readme.partition(start)
    _, _, right = rest.partition(end)
    return f"{left}{start}\n{body}\n{end}{right}"


def _agreement(score: JudgeAgreement) -> str:
    kappa = "—" if score.kappa is None else f"{score.kappa:.3f}"
    return f"{score.agree}/{score.n} (κ {kappa})"


def _meme_report(run: RunSummary, path: Path, *, include_audit: bool) -> str:
    lines = [
        f"MEME nofiller, seed {run.seed}, {run.mode} mode.",
        "",
        "| Task | Policy | N | Scored | Real passes | Trivial passes | Pending |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for task in ("Cas", "Abs", "Del", "ER"):
        for policy, categories in run.summary.items():
            group = categories[task]
            counts = group.probe_statuses
            pending = counts.get("pending", 0)
            real = str(counts.get("real_pass", 0)) if group.cases > pending else "—"
            trivial = str(counts.get("trivial_pass", 0)) if group.cases > pending else "—"
            lines.append(
                f"| {task} | {policy} | {group.cases} | {group.cases - pending} | "
                f"{real} | {trivial} | {pending} |"
            )
    if run.usage is not None:
        usage = run.usage.total_this_invocation
        lines += [
            "",
            f"Chat usage was {usage.live_calls:,} live attempts, "
            f"{usage.replay_hits:,} replay hits, and {usage.total_tokens:,} live tokens "
            f"at an estimated USD {usage.estimated_cost_usd:.5f}.",
        ]
    if include_audit and run.audit is not None:
        audit = run.audit
        lines += [
            "",
            f"Judge audit ({audit.status}, {audit.expected_n} items). "
            f"DeepSeek vs human {_agreement(audit.deepseek_vs_human)}. "
            f"Published GPT-4o vs human {_agreement(audit.gpt4o_vs_human)}.",
        ]
        if audit.safeguard_vs_human is not None:
            lines.append(f"With deterministic checks {_agreement(audit.safeguard_vs_human)}.")
    for limitation in run.limitations:
        lines.extend(["", limitation])
    lines.extend(["", f"[Run artifact and usage]({path.as_posix()}/{run.run_id}.json)"])
    return "\n".join(lines)


def _meme_section(root: Path, *, prefix: Path = Path()) -> str:
    parts = ["#### Headline comparison — raw transcripts"]
    try:
        transcript = read_meme(root / MEME_RESULTS, "transcript")
    except ResourceNotFound:
        parts.append("The matched transcript run is pending.")
    else:
        parts.append(_meme_report(transcript, prefix / MEME_RESULTS, include_audit=True))
    with suppress(ResourceNotFound):
        oracle = read_meme(root / MEME_ORACLE_RESULTS, "oracle")
        parts.extend(
            [
                "#### Ablation — oracle ingestion (gold annotations)",
                _meme_report(oracle, prefix / MEME_ORACLE_RESULTS, include_audit=False),
            ]
        )
    return "\n\n".join(parts)


def _outcome_text(statuses: dict[str, int]) -> str:
    return (
        ", ".join(
            f"{statuses.get(status, 0)} {status}"
            for status in ("pass", "fail", "pending", "inconclusive")
        )
        + "."
    )


def write_report(root: Path = Path()) -> int:
    run = read_latest(root / RESULTS)
    summary = run.summary
    if not summary:
        raise ValueError("Evaluation run has no policy summaries")
    policies = [name for name in POLICIES if name in summary]
    overall = {name: summary[name]["overall"] for name in policies}
    count = max(group.cases for group in overall.values())
    headline = [
        f"Offline results from {count} synthetic development cases per policy.",
        "",
        "| Metric | " + " | ".join(policies) + " |",
        "| --- | " + " | ".join("---:" for _ in policies) + " |",
        *(
            "| "
            + metric.replace("_", " ")
            + " | "
            + " | ".join(_ratio(overall[name].metrics[metric]) for name in policies)
            + " |"
            for metric in _HEADLINES
        ),
        "",
        "Pending probes per policy",
        "",
        *(
            f"- {name} has {group.probe_statuses.get('pending', 0)} pending probes across "
            f"{group.cases_with_pending} cases ({group.fully_pending_cases} fully pending)."
            for name, group in overall.items()
        ),
        "",
        "[Full results and coverage](docs/results.md) · [Metric definitions](eval/METRICS.md)",
    ]
    detail = [
        "# Evaluation results",
        "",
        f"Run `{run.run_id}` · Git `{run.git_sha}` · "
        f"dirty `{str(run.dirty).lower()}` · model `{run.model}` · embedder `{run.embedder}`.",
        "",
        "Metrics show the value followed by numerator/denominator. A dash marks missing coverage.",
        "",
        f"[Result artifact](../{RESULTS.as_posix()}/{run.run_id}.json) · "
        "[Metric definitions](../eval/METRICS.md)",
    ]
    for policy in policies:
        group = overall[policy]
        detail.extend(["", f"## {policy}", "", _outcome_text(group.probe_statuses), ""])
        detail.extend(
            f"- {count} pending probes · {reason}."
            for reason, count in group.pending_reasons.items()
        )
        categories = summary[policy]
        for category in ("overall", *(name for name in categories if name != "overall")):
            values = categories[category]
            detail.extend(
                [
                    "",
                    f"### {category}",
                    "",
                    f"{values.cases} cases. {_outcome_text(values.probe_statuses)}",
                    "",
                    "| Metric | Value (n/d) |",
                    "| --- | ---: |",
                ]
            )
            detail.extend(
                f"| {metric.replace('_', ' ')} | {_ratio(ratio)} |"
                for metric, ratio in values.metrics.items()
            )
    readme = root / "README.md"
    updated = _replace_block(readme.read_text(encoding="utf-8"), "\n".join(headline))
    if (
        _MEME_START in updated
        or _MEME_END in updated
        or (root / MEME_RESULTS / "latest.json").is_file()
    ):
        meme_section = _meme_section(root)
        if _MEME_START in updated or _MEME_END in updated:
            updated = _replace_markers(updated, meme_section, _MEME_START, _MEME_END)
        else:
            updated += f"\n## MEME\n\n{_MEME_START}\n{meme_section}\n{_MEME_END}\n"
        detail.extend(["", "## MEME", "", _meme_section(root, prefix=Path(".."))])
    docs = root / "docs/results.md"
    docs.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(updated, encoding="utf-8")
    docs.write_text("\n".join(detail) + "\n", encoding="utf-8")
    return 0
