"""Fingerprint the executing project before a run can write any outputs."""

import os
import subprocess
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_OUTPUTS = (
    "eval/results",
    "docs/results.md",
    "eval/fixtures/own",
    "eval/fixtures/forgeteval/replay-v1.json",
)
_SEALED = "eval/suite/heldout/"


def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL)  # noqa: S603, S607


def capture(
    prompts: Mapping[str, str], *, root: Path | None = None, require_clean: bool = False
) -> dict[str, object]:
    root = _ROOT if root is None else root
    paths = (".", *(f":(exclude){path}" for path in _OUTPUTS))
    try:
        revision = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
        dirty = bool(_git(root, "status", "--porcelain", "--untracked-files=all", "--", *paths))
        entries = _git(
            root,
            "ls-files",
            "-z",
            "--cached",
            "--stage",
            "--others",
            "--exclude-standard",
            "--",
            *paths,
        )
    except OSError, subprocess.CalledProcessError:
        if require_clean:
            raise ValueError(
                "Replay publication requires Git and a committed source tree"
            ) from None
        return {
            "git_sha": None,
            "dirty": None,
            "source_tree_sha256": None,
            "prompts": dict(prompts),
        }
    if require_clean and dirty:
        raise ValueError("Replay publication requires a clean source tree")
    files = {}
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        metadata, separator, name = entry.partition(b"\t")
        path = os.fsdecode(name if separator else entry)
        if path.startswith(_SEALED):
            # Use the frozen Git index identity. Never open a held-out case here.
            files[path] = metadata
        else:
            source = root / path
            if source.is_symlink():
                files[path] = b"link:" + os.fsencode(source.readlink())
            elif source.is_file():
                files[path] = sha256(source.read_bytes()).digest()
    digest = sha256()
    for path, content in sorted(files.items()):
        digest.update(os.fsencode(path) + b"\0" + sha256(content).digest())
    return {
        "git_sha": revision,
        "dirty": dirty,
        "source_tree_sha256": digest.hexdigest(),
        "prompts": dict(prompts),
    }
