"""Second Thought command-line entry point."""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path

from second_thought.bootstrap import check_sqlite, run_llm_smoke
from second_thought.interfaces.http.app import create_app


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="second-thought")
    commands = parser.add_subparsers(dest="command", required=True)
    selfcheck = commands.add_parser("selfcheck", help="check SQLite runtime capabilities")
    selfcheck.add_argument("--build", action="store_true", help="fail if required checks fail")
    commands.add_parser("export-openapi", help="write openapi.json from the project root")
    commands.add_parser("llm-smoke", help="measure Ollama Cloud extraction validity and latency")
    args = parser.parse_args(argv)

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
