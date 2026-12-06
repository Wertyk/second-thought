"""Render the README and developer report from the published evaluation runs."""

from contextlib import suppress
from pathlib import Path

from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES
from second_thought.infrastructure.eval.artifacts import (
    BASELINE_NOTE,
    FORGETEVAL_PAPER_NOTE,
    FORGETEVAL_PAPER_URL,
    FORGETEVAL_PURGE_NOTE,
    FORGETEVAL_RELEASE_NOTE,
    FORGETEVAL_RESULTS,
    FORGETEVAL_VARIANTS,
    HELDOUT_PENDING_NOTE,
    HELDOUT_PROVENANCE_NOTE,
    HELDOUT_RESCORED,
    MEME_ORACLE_RESULTS,
    MEME_RESULTS,
    RESULTS,
    GroupSummary,
    JudgeAgreement,
    Ratio,
    RunSummary,
    read_latest,
    read_meme,
    read_rescored,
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
    "positive_control_rate",
    "inconclusive_probes",
    "stale_premise_acceptance",
    "ece",
    "brier",
    "state_accuracy",
    "echo_inflation",
    "llm_calls_per_turn",
    "cost_per_case_usd",
    "json_failure_rate",
    "p50_latency_ms",
    "p95_latency_ms",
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
    if value is None:
        return "not measured"
    if n is None:
        return f"{value:.6g} ({d} samples)"
    if d == 0:
        return f"{n:g}"
    return f"{value:.6g} ({n:.6g}/{d})"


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
    if run.release_sensitivity:
        lines.extend(
            [
                "",
                "| Release wording sensitivity | Original wording | Paraphrased wording |",
                "| --- | ---: | ---: |",
            ]
        )
        for policy, scores in run.release_sensitivity.items():
            n = scores["total"]
            lines.append(
                f"| {policy} | {scores['original_passes']}/{n} | "
                f"{scores['paraphrased_passes']}/{n} |"
            )
        lines.extend(
            [
                "",
                "[Separate release sensitivity report]"
                f"({FORGETEVAL_RESULTS.as_posix()}/release-sensitivity.json)",
            ]
        )
    lines.extend(
        [
            "",
            f"{FORGETEVAL_PAPER_NOTE} "
            f"[Control-Plane Placement Shapes Forgetting]({FORGETEVAL_PAPER_URL})",
            "",
            f"[Family and category scores, case outcomes, and usage]"
            f"({FORGETEVAL_RESULTS.as_posix()}/{run.run_id}.json)",
        ]
    )
    return "\n".join(lines)


def _headline_value(group: GroupSummary, metric: str) -> str:
    if metric == "inconclusive_probes":
        return str(group.probe_statuses.get("inconclusive", 0))
    ratio = group.metrics.get(metric)
    return _ratio(ratio) if ratio is not None else "not measured"


def _headline(run: RunSummary, label: str, *, prefix: Path = Path()) -> list[str]:
    policies = [name for name in POLICIES if name in run.summary]
    overall = {name: run.summary[name]["overall"] for name in policies}
    count = max(group.cases for group in overall.values())
    filename = HELDOUT_RESCORED.name if run.source_run_id is not None else f"{run.run_id}.json"
    report = [
        f"### {label}",
        "",
        f"{count} synthetic cases per policy. "
        + (
            "Corrected metrics from stored traces."
            if run.source_run_id is not None
            else f"{run.mode} mode."
        ),
        "",
        "| Metric | " + " | ".join(policies) + " |",
        "| --- | " + " | ".join("---:" for _ in policies) + " |",
        *(
            "| "
            + metric.replace("_", " ")
            + " | "
            + " | ".join(_headline_value(overall[name], metric) for name in policies)
            + " |"
            for metric in _HEADLINES
        ),
        "",
        "| Probe status | " + " | ".join(policies) + " |",
        "| --- | " + " | ".join("---:" for _ in policies) + " |",
        *(
            "| "
            + status
            + " | "
            + " | ".join(str(group.probe_statuses.get(status, 0)) for group in overall.values())
            + " |"
            for status in ("pass", "fail", "pending")
        ),
        "",
        f"[{run.run_id}]({(prefix / RESULTS / filename).as_posix()})",
    ]
    if label == "Held-out original":
        report.extend(["", HELDOUT_PROVENANCE_NOTE])
    if run.split == "heldout":
        report.extend(["", HELDOUT_PENDING_NOTE])
    return report


def write_report(root: Path = Path()) -> int:
    run = read_latest(root / RESULTS)
    if not run.summary:
        raise ValueError("Evaluation run has no policy summaries")
    policies = [name for name in POLICIES if name in run.summary]
    heldout = []
    with suppress(ResourceNotFound):
        heldout.append((read_latest(root / RESULTS, "heldout"), "Held-out original"))
    with suppress(ResourceNotFound):
        heldout.append((read_rescored(root / RESULTS), "Held-out rescored"))
    headline = [BASELINE_NOTE, "", *_headline(run, "Development")]
    for publication, label in heldout:
        headline.extend(["", *_headline(publication, label)])
    headline.extend(
        [
            "",
            "[Full results and coverage](docs/results.md) · [Metric definitions](eval/METRICS.md)",
        ]
    )
    detail = [
        "# Evaluation results",
        "",
        BASELINE_NOTE,
        "",
        f"Run `{run.run_id}` · Git `{run.git_sha}` · "
        f"dirty `{str(run.dirty).lower()}` · mode `{run.mode}` · "
        f"model `{run.model}` · embedder `{run.embedder}`.",
        "",
        "Metrics show the value followed by numerator/denominator where applicable.",
        "",
        "[Metric definitions](../eval/METRICS.md)",
        "",
        *_headline(run, "Development", prefix=Path("..")),
    ]
    for publication, label in heldout:
        detail.extend(["", *_headline(publication, label, prefix=Path(".."))])
        if (recording := publication.historical_recording) is not None:
            cost = Ratio.model_validate(recording["cost_per_case_usd"])
            errors = Ratio.model_validate(recording["json_failure_rate"])
            detail.extend(
                [
                    "",
                    f"Historical recording across all policies · {recording['live_calls']} "
                    "live attempts · "
                    f"{recording['total_tokens']} tokens · estimated USD "
                    f"{recording['estimated_cost_usd']} · "
                    f"USD per case and policy {_ratio(cost)} · JSON failure rate "
                    f"{_ratio(errors)} · "
                    "live latency not measured. Historical usage by policy or category "
                    "is unavailable.",
                ]
            )
    if (usage := run.model_usage) is not None:
        detail.extend(
            [
                "",
                f"{usage.calls} model requests · {usage.live_calls} live attempts · "
                f"{usage.replay_hits} replay hits · {usage.misses} fixture misses.",
                (
                    f"{usage.input_tokens:,} input and {usage.output_tokens:,} output tokens · "
                    f"estimated cost USD {usage.estimated_cost_usd:.7f} · "
                    f"{usage.json_failures} live JSON failures."
                    if usage.live_calls
                    else "Live latency, JSON failure rate and live cost per case were not measured."
                ),
                f"{usage.fallbacks} fallbacks.",
            ]
        )
    for policy in policies:
        group = run.summary[policy]["overall"]
        detail.extend(["", f"## {policy}", "", _outcome_text(group.probe_statuses), ""])
        detail.extend(
            f"- {count} pending probes · {reason}."
            for reason, count in group.pending_reasons.items()
        )
        categories = run.summary[policy]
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
            if (accounting := values.accounting) is not None:
                detail.extend(
                    [
                        "",
                        f"{accounting.live_calls} live attempts · "
                        f"{accounting.input_tokens:,} input tokens · "
                        f"{accounting.output_tokens:,} output tokens.",
                    ]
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
        forgeteval = _forgeteval_report(evaluation)
        updated = _replace_markers(updated, forgeteval, _FORGETEVAL_START, _FORGETEVAL_END)
        detail.extend(["", "## ForgetEval", "", forgeteval.replace("](eval/", "](../eval/")])
    docs = root / "docs/results.md"
    docs.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(updated, encoding="utf-8")
    docs.write_text("\n".join(detail) + "\n", encoding="utf-8")
    return 0
