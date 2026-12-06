"""Second Thought command-line entry point."""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path
from typing import cast

from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES, Policy
from second_thought.bootstrap import (
    check_sqlite,
    run_evaluation,
    run_llm_smoke,
    seed_ledger,
    write_report,
)
from second_thought.interfaces.http.app import create_app


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="second-thought")
    commands = parser.add_subparsers(dest="command", required=True)
    selfcheck = commands.add_parser("selfcheck", help="check SQLite runtime capabilities")
    selfcheck.add_argument("--build", action="store_true", help="fail if required checks fail")
    commands.add_parser("export-openapi", help="write openapi.json from the project root")
    commands.add_parser("llm-smoke", help="measure Ollama Cloud extraction validity and latency")
    commands.add_parser("seed", help="ingest the demo scenarios into the evidence ledger")
    evaluation = commands.add_parser("eval", help="run or publish offline evaluation results")
    eval_commands = evaluation.add_subparsers(dest="eval_command", required=True)
    run = eval_commands.add_parser("run", help="run the own evaluation suite")
    run.add_argument("--suite", choices=["own"], default="own")
    run.add_argument("--split", choices=["dev", "heldout"], default="dev")
    run.add_argument("--policies", default=",".join(POLICIES))
    run.add_argument("--mode", choices=["offline"], default="offline")
    run.add_argument(
        "--smoke", action="store_true", help="run one dev case per category without publishing"
    )
    run.add_argument("--i-know-this-is-the-final-run", action="store_true")
    eval_commands.add_parser(
        "report", help="render the README and full report from the latest dev run"
    )
    args = parser.parse_args(argv)

    if args.command == "eval":
        try:
            if args.eval_command == "report":
                return write_report()
            requested = args.policies.split(",")
            if len(set(requested)) != len(requested) or not set(requested).issubset(POLICIES):
                run.error(f"--policies must list distinct values from {', '.join(POLICIES)}")
            return run_evaluation(
                args.split,
                cast("list[Policy]", requested),
                smoke=args.smoke,
                final_run=args.i_know_this_is_the_final_run,
            )
        except (ValueError, ResourceNotFound) as error:
            evaluation.error(str(error))

    if args.command == "seed":
        seeded = seed_ledger()
        claims = sum(len(result.claims) for result in seeded.results)
        print(f"Seeded {len(seeded.results)} events with {claims} claims.")
        return 0

    if args.command == "llm-smoke":
        return run_llm_smoke()

    if args.command == "export-openapi":
        schema = create_app(engine_mode="fake").openapi()
        Path("openapi.json").write_text(
            json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return 0

    result = check_sqlite()
    print(f"SQLite {result.version}")
    if result.error is None:
        print("FTS5 contentless_delete and secure-delete: available")
    else:
        print(result.error, file=sys.stderr)

    if result.sqlite_vec_loaded:
        print("sqlite-vec: loaded")
    else:
        print("sqlite-vec: unavailable (NumPy fallback required)")

    return int(args.build and result.error is not None)
