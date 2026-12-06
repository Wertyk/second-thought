"""Second Thought command-line entry point."""

import json
import sys
from argparse import ArgumentParser, Namespace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast

from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.run_eval import POLICIES, EvalMode, Policy
from second_thought.bootstrap import (
    check_sqlite,
    export_replay,
    record_replay,
    rotate_session_master_key,
    run_evaluation,
    run_llm_smoke,
    seed_ledger,
    verify_receipt_file,
    write_report,
)
from second_thought.interfaces.http.app import create_app


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0911, PLR0912, PLR0915
    parser = ArgumentParser(prog="second-thought")
    commands = parser.add_subparsers(dest="command", required=True)
    selfcheck = commands.add_parser("selfcheck", help="check SQLite runtime capabilities")
    selfcheck.add_argument("--build", action="store_true", help="fail if required checks fail")
    commands.add_parser("export-openapi", help="write openapi.json from the project root")
    commands.add_parser("llm-smoke", help="measure Ollama Cloud extraction validity and latency")
    verify = commands.add_parser("verify-receipt", help="verify a signed forgetting receipt")
    verify.add_argument("file", type=Path)
    commands.add_parser(
        "rotate-master-key", help="rewrap the session keys while the server is stopped"
    )
    commands.add_parser("seed", help="ingest the demo scenarios into the evidence ledger")
    evaluation = commands.add_parser("eval", help="run or publish evaluation results")
    eval_commands = evaluation.add_subparsers(dest="eval_command", required=True)
    run = eval_commands.add_parser("run", help="run the own evaluation suite")
    run.add_argument("--suite", choices=["own"], default="own")
    run.add_argument("--split", choices=["dev", "heldout"], default="dev")
    run.add_argument("--policies", default=",".join(POLICIES))
    run.add_argument("--mode", choices=["offline", "replay", "record"], default="replay")
    run.add_argument("--budget-usd", help="maximum estimated spend in record mode")
    run.add_argument(
        "--hash-embeddings", action="store_true", help="use the labelled hashing fallback"
    )
    run.add_argument(
        "--dry-run", action="store_true", help="list planned calls without running cases"
    )
    run.add_argument(
        "--verify",
        action="store_true",
        help="compare replay with the published run without publishing",
    )
    run.add_argument(
        "--smoke", action="store_true", help="run one dev case per category without publishing"
    )
    run.add_argument("--i-know-this-is-the-final-run", action="store_true")
    eval_commands.add_parser(
        "report", help="render the README and full report from the latest dev run"
    )
    record = commands.add_parser(
        "record", help="record the synthetic scenario with the local daemon"
    )
    record.add_argument("--budget-usd", required=True, help="positive maximum spend for this run")
    record.add_argument("--dry-run", action="store_true", help="count calls with offline proposals")
    commands.add_parser("export-replay", help="export the isolated scenario recording")
    args = parser.parse_args(argv)

    if args.command == "eval":
        return _run_eval(args, evaluation, run)

    if args.command == "record":
        try:
            return record_replay(Decimal(args.budget_usd), dry_run=args.dry_run)
        except InvalidOperation, ValueError, OSError:
            print(
                "Replay recording failed. Check the per-run budget and local daemon.",
                file=sys.stderr,
            )
            return 1
    if args.command == "export-replay":
        try:
            return export_replay()
        except ValueError, OSError:
            print("Replay export failed. Run the scenario recorder first.", file=sys.stderr)
            return 1

    if args.command == "rotate-master-key":
        try:
            count = rotate_session_master_key()
        except ValueError as error:
            parser.error(str(error))
        print(f"Rewrapped {count} data keys.")
        return 0

    if args.command == "verify-receipt":
        try:
            valid = verify_receipt_file(args.file)
        except ValueError, OSError:
            valid = False
        print("VALID" if valid else "INVALID")
        return int(not valid)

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


def _run_eval(args: Namespace, evaluation: ArgumentParser, run: ArgumentParser) -> int:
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
            mode=cast("EvalMode", args.mode),
            budget_usd=Decimal(args.budget_usd) if args.budget_usd is not None else None,
            dry_run=args.dry_run,
            verify=args.verify,
            hash_embeddings=args.hash_embeddings,
        )
    except InvalidOperation:
        run.error("--budget-usd must be a decimal amount")
    except (ValueError, ResourceNotFound) as error:
        evaluation.error(str(error))
