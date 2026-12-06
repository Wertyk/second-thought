"""Render the README and developer report from the latest dev run."""

from pathlib import Path

from second_thought.application.use_cases.run_eval import POLICIES
from second_thought.infrastructure.eval.artifacts import RESULTS, Ratio, read_latest

_START = "<!-- RESULTS:START -->"
_END = "<!-- RESULTS:END -->"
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
    if (
        readme.count(_START) != 1
        or readme.count(_END) != 1
        or readme.index(_START) > readme.index(_END)
    ):
        raise ValueError("README must have one ordered pair of results markers")
    left, _, rest = readme.partition(_START)
    _, _, right = rest.partition(_END)
    return f"{left}{_START}\n{body}\n{_END}{right}"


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
    docs = root / "docs/results.md"
    docs.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(updated, encoding="utf-8")
    docs.write_text("\n".join(detail) + "\n", encoding="utf-8")
    return 0
