"""Load only the English benchmark from the verified Lethe checkout."""

import subprocess
import sys
from collections.abc import Callable, Sequence
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

from eval.forgeteval.adapter import ForgetEvalAdapter

LETHE_SHA = "b6053b7bdacc78a91b9ea4bb25f32edad278c495"
VENDOR = Path("eval/_vendor/lethe")
SEED = 42
N_PER_FAMILY = 200
DISTRACTORS = 4
TEMPLATE_CASES = 1000
ADVERSARIAL_CASES = 385
FILES = (
    "LICENSE",
    "bench/__init__.py",
    "bench/forgeteval/__init__.py",
    "bench/forgeteval/generate.py",
    "bench/forgeteval/adversarial.py",
    "bench/forgeteval/adversarial_generated.py",
    "bench/forgeteval/adapter.py",
    "bench/forgeteval/tests.py",
    "bench/forgeteval/run.py",
)


class Case(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def family(self) -> str: ...
    @property
    def setup_facts(self) -> Sequence[str]: ...
    @property
    def mutations(self) -> Sequence[tuple[str, ...]]: ...
    def run(self, adapter: ForgetEvalAdapter) -> bool: ...


def _git(*args: str) -> bytes:
    return subprocess.check_output(  # noqa: S603
        ("git", "-C", str(VENDOR), *args),  # noqa: S607
        stderr=subprocess.DEVNULL,
    )


def load() -> tuple[list[Case], list[Case], Callable[[str], str]]:
    if not (VENDOR / ".forgeteval-sha").is_file():
        raise FileNotFoundError("Run make fetch-bench to install ForgetEval")
    if (VENDOR / ".forgeteval-sha").read_text().strip() != LETHE_SHA:
        raise ValueError("Unexpected Lethe checkout. Run make fetch-bench")
    for path in FILES:
        if (VENDOR / path).read_bytes() != _git("show", f"{LETHE_SHA}:{path}"):
            raise ValueError(f"Lethe checkout differs from the pin at {path}. Run make fetch-bench")

    root = str(VENDOR.resolve())
    if not sys.path or sys.path[0] != root:
        sys.path.insert(0, root)
    for name in ("bench", "bench.forgeteval", "bench.forgeteval.generate"):
        _load_module(name, root)
    _load_module("bench.forgeteval.adversarial_generated", root)
    generate = import_module("bench.forgeteval.generate").generate
    adversarial = _load_module("bench.forgeteval.adversarial", root)
    template = cast("list[Case]", generate(N_PER_FAMILY, seed=SEED, distractors=DISTRACTORS))
    attacks = cast("list[Case]", adversarial.ADVERSARIAL_TESTS)
    if (len(template), len(attacks)) != (TEMPLATE_CASES, ADVERSARIAL_CASES):
        raise ValueError("Unexpected case counts for the pinned ForgetEval suites")
    return template, attacks, cast("Callable[[str], str]", adversarial.case_to_attack_category)


def _load_module(name: str, root: str) -> ModuleType:
    existing = sys.modules.get(name)
    if existing is not None and not Path(existing.__file__ or "").is_relative_to(root):
        raise ImportError(f"{name} already loaded from outside the pinned Lethe checkout")
    module = import_module(name)
    if not Path(module.__file__ or "").is_relative_to(root):
        raise ImportError(f"{name} resolved outside the pinned Lethe checkout")
    return module
