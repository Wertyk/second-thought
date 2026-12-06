"""Apply the audited metric definitions to the published held-out traces."""

import argparse
import json
from hashlib import sha256

from pydantic import TypeAdapter

from eval.metrics import CaseOutcome
from eval.probes import rescore_probes
from eval.provenance import capture
from eval.runner import policy_configs, summarize_policies
from second_thought.application.use_cases.run_eval import POLICIES
from second_thought.infrastructure.eval.artifacts import (
    HELDOUT_PROVENANCE_NOTE,
    HELDOUT_RESCORED,
    RESULTS,
    Ratio,
    _atomic_json,
    read_latest,
)


def rescore() -> None:
    source = read_latest(RESULTS, "heldout")
    raw = (RESULTS / f"{source.run_id}.json").read_bytes()
    archived = json.loads(raw)
    rows = TypeAdapter(list[CaseOutcome]).validate_python(archived["cases"])
    for row in rows:
        rescore_probes(row.probes)
    historical = source.model_usage
    if historical is None:
        raise ValueError("Held-out archive lacks historical recording totals")
    prompts = archived["prompts"]
    result = {
        **archived,
        "run_id": f"heldout-rescored-{source.run_id.removeprefix('heldout-')}",
        "source_run_id": source.run_id,
        "source_archive_sha256": sha256(raw).hexdigest(),
        "rescoring_method": "Stored probe traces only",
        "rescoring_provenance": capture({}),
        "policy_configs": policy_configs(source.model, source.embedder, prompts),
        "summary": summarize_policies(rows, POLICIES),
        "cases": [row.model_dump(mode="json") for row in rows],
        "model_usage": None,
        "historical_recording": {
            **historical.model_dump(mode="json"),
            "case_policy_units": len(rows),
            "cost_per_case_usd": Ratio.of(historical.estimated_cost_usd, len(rows)).model_dump(),
            "json_failure_rate": Ratio.of(
                historical.json_failures, historical.live_calls
            ).model_dump(),
            "latency": "not measured",
        },
        "limitations": [
            *source.limitations,
            HELDOUT_PROVENANCE_NOTE,
            "The original recording stores live usage only for the full invocation. Per-policy and "
            "category costs, JSON failure rates, setup calls and live timings are not measured.",
        ],
    }
    _atomic_json(HELDOUT_RESCORED, result)
    print(HELDOUT_RESCORED)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    rescore()
