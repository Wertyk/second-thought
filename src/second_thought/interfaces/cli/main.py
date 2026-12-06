"""Second Thought command-line entry point."""

import sys
from argparse import ArgumentParser

from second_thought.bootstrap import check_sqlite


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(prog="second-thought")
    commands = parser.add_subparsers(dest="command", required=True)
    selfcheck = commands.add_parser("selfcheck", help="check SQLite runtime capabilities")
    selfcheck.add_argument("--build", action="store_true", help="fail if required checks fail")
    args = parser.parse_args(argv)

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
