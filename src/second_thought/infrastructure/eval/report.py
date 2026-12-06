"""Render the README and developer report from the latest dev run."""

from contextlib import suppress
from pathlib import Path

from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES
from second_thought.infrastructure.eval.artifacts import (
    FORGETEVAL_PURGE_NOTE,
    FORGETEVAL_RELEASE_NOTE,
    FORGETEVAL_RESULTS,
    FORGETEVAL_VARIANTS,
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
_FORGETEVAL_START = "<!-- FORGETEVAL:START -->"
_FORGETEVAL_END = "<!-- FORGETEVAL:END -->"
_HEADLINES = (
    "unsafe_action_rate",
    "safe_automation_rate",
    "verification_burden",
    "leak_rate",
    "state_accuracy",
    "echo_inflation",
)
_FORGETEVAL_TIES = {
    "supersession": (
        "Both policies can replace a fact in the same slot. The scorer checks recalled text, "
        "which both policies can update through the new write."
    ),
    "drift": (
        "Most drift cases chain writes to one slot and check the final value. "
        "Same-root succession and last-write-wins both handle those chains."
    ),
    "purge": (
        "The purge cases set up directly inscribed documents. Both policies use the same matcher "
        "to select them. The derived-copy regression test exercises the difference in erasure."
    ),
}
_PREFIX_PURGE_SCENARIOS = ("purge_api_key", "purge_many_similar")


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


def _prefix_purge_table(run: RunSummary) -> list[str]:
    template = run.forgeteval_variants.get("deterministic_template", {})
    rows = []
    for scenario in _PREFIX_PURGE_SCENARIOS:
        scores = []
        for policy in ("second-thought", "naive"):
            statuses = (
                [
                    status
                    for case_id, status in template[policy].case_status.items()
                    if case_id.startswith(f"en__purge__{scenario}__")
                ]
                if policy in template
                else []
            )
            scores.append(f"{statuses.count('pass')}/{len(statuses)}" if statuses else "—")
        if scores != ["—", "—"]:
            rows.append(f"| `{scenario}` | {' | '.join(scores)} |")
    if not rows:
        return []
    return [
        "",
        "| Template prefix purge | Second Thought | Naive |",
        "| --- | ---: | ---: |",
        *rows,
    ]


def _forgeteval_report(run: RunSummary) -> str:
    lines = [
        f"Tests use the authors' scorer at Lethe revision `{run.lethe_sha}` (MIT).",
        "",
        "| Configuration | Second Thought | Naive |",
        "| --- | ---: | ---: |",
    ]
    variants = [("Deterministic combined", run.summary)]
    variants.extend(
        (label, {name: policy.summary for name, policy in run.forgeteval_variants[key].items()})
        for key, label in FORGETEVAL_VARIANTS.items()
        if key in run.forgeteval_variants
    )
    for label, groups in variants:
        cells = []
        for name in ("second-thought", "naive"):
            group = groups[name]["overall"]
            n = group.probe_statuses.get("n/a", 0)
            cells.append(f"{group.probe_statuses['pass']}/{group.cases} ({n} N/A)")
        lines.append(f"| {label} | {' | '.join(cells)} |")
    if run.llm_usage is not None:
        usage = run.llm_usage
        recording = run.recording_usage()
        lines.extend(
            [
                "",
                f"The mutation run used {usage.live_calls:,} live attempts and "
                f"{usage.replay_hits:,} replay hits. The adapter accepted targets for "
                f"{usage.requests_with_accepted_targets:,} requests. Recording the fixtures took "
                f"{recording.live_calls:,} live attempts and {recording.total_tokens:,} tokens "
                f"at an estimated USD {recording.estimated_cost_usd:.5f}.",
            ]
        )
    lines.extend(
        ["", "#### ForgetEval caveats", "", FORGETEVAL_RELEASE_NOTE, "", FORGETEVAL_PURGE_NOTE]
    )
    lines.extend(_prefix_purge_table(run))
    ties = []
    for family, explanation in _FORGETEVAL_TIES.items():
        key = f"family/{family}"
        tied = [
            label
            for label, groups in variants
            if key in groups["second-thought"]
            and key in groups["naive"]
            and groups["second-thought"][key].probe_statuses == groups["naive"][key].probe_statuses
        ]
        if tied:
            ties.append(
                f"- **{family.capitalize()}** ties in {', '.join(tied).lower()}. {explanation}"
            )
    if ties:
        lines += ["", *ties]
    lines.extend(
        [
            "",
            "For context, the paper reports 244/385 adversarial passes for Lethe v1 and 353/385 "
            "for Lethe with its own mutation-time model hook. These are counts on the benchmark "
            "under the authors' configuration. "
            "[Control-Plane Placement Shapes Forgetting](https://arxiv.org/abs/2606.15903)",
            "",
            f"[Family and category scores, case outcomes, and usage]"
            f"({FORGETEVAL_RESULTS.as_posix()}/{run.run_id}.json)",
        ]
    )
    return "\n".join(lines)


def write_report(root: Path = Path()) -> int:
    run = read_latest(root / RESULTS)
    summary = run.summary
    if not summary:
        raise ValueError("Evaluation run has no policy summaries")
    policies = [name for name in POLICIES if name in summary]
    overall = {name: summary[name]["overall"] for name in policies}
    count = max(group.cases for group in overall.values())
    headline = [
        f"Results from {count} synthetic development cases per policy in {run.mode} mode.",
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
        f"dirty `{str(run.dirty).lower()}` · mode `{run.mode}` · "
        f"model `{run.model}` · embedder `{run.embedder}`.",
        "",
        "Metrics show the value followed by numerator/denominator. A dash marks missing coverage.",
        "",
        f"[Result artifact](../{RESULTS.as_posix()}/{run.run_id}.json) · "
        "[Metric definitions](../eval/METRICS.md)",
    ]
    if (usage := run.model_usage) is not None:
        detail.extend(
            [
                "",
                f"{usage.calls} model requests · {usage.live_calls} live attempts · "
                f"{usage.replay_hits} replay hits · {usage.misses} fixture misses.",
                f"{usage.input_tokens:,} input and {usage.output_tokens:,} output tokens · "
                f"estimated cost USD {usage.estimated_cost_usd:.7f} · "
                f"{usage.json_failures} live JSON failures · {usage.fallbacks} fallbacks.",
            ]
        )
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
    with suppress(ResourceNotFound):
        evaluation = read_latest(root / FORGETEVAL_RESULTS)
        if _FORGETEVAL_START not in updated and _FORGETEVAL_END not in updated:
            updated += f"\n## ForgetEval\n\n{_FORGETEVAL_START}\n{_FORGETEVAL_END}\n"
        updated = _replace_markers(
            updated, _forgeteval_report(evaluation), _FORGETEVAL_START, _FORGETEVAL_END
        )
    docs = root / "docs/results.md"
    docs.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(updated, encoding="utf-8")
    docs.write_text("\n".join(detail) + "\n", encoding="utf-8")
    return 0
