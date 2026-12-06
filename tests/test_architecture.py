import os
import subprocess
import sys
from pathlib import Path
from shutil import copytree, ignore_patterns

import pytest

PROJECT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("package", "statement", "broken_contract"),
    [
        (
            "domain/services",
            "import second_thought.application",
            "Clean Architecture layers",
        ),
        *(
            (
                "domain/model",
                f"import {module}",
                "Domain stays independent of frameworks and I/O adapters",
            )
            for module in ("pydantic", "yaml", "sqlite3", "httpx", "fastapi", "cryptography")
        ),
        (
            "interfaces/http",
            "from second_thought.infrastructure import config",
            "Interfaces reach infrastructure through bootstrap",
        ),
    ],
)
def test_import_linter_rejects_forbidden_dependencies(
    tmp_path: Path, package: str, statement: str, broken_contract: str
) -> None:
    src = tmp_path / "src"
    copytree(PROJECT / "src", src, ignore=ignore_patterns("__pycache__"))
    (src / "second_thought" / package / "violation.py").write_text(
        f"{statement}\n", encoding="utf-8"
    )

    result = subprocess.run(
        [Path(sys.executable).with_name("lint-imports"), "--config", PROJECT / "pyproject.toml"],
        cwd=tmp_path,
        env=os.environ | {"PYTHONPATH": str(src)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0, result.stdout
    assert f"{broken_contract} BROKEN" in result.stdout, result.stdout + result.stderr
    assert ".violation" in result.stdout
