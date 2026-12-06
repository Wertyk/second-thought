import hashlib
import os
import subprocess
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns

import pytest

PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "checkout"
    project = root / "second thought"
    project.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", "--template="], cwd=root, check=True)
    copy2(PROJECT / "Makefile", project)
    copytree(PROJECT / "scripts", project / "scripts")
    subprocess.run(["make", "hooks"], cwd=project, check=True)
    return project


def test_pre_commit_blocks_a_staged_synthetic_key(checkout: Path) -> None:
    synthetic_key = "ghp_" + hashlib.sha256(b"second-thought-hook-fixture").hexdigest()[:36]
    notes = checkout / "notes.md"
    notes.write_text(f"GITHUB_TOKEN={synthetic_key}\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", notes.name], cwd=checkout, check=True)
    notes.write_text("Clean working copy\n", encoding="utf-8")

    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Hook Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            "-m",
            "test",
        ],
        cwd=checkout.parent,
        capture_output=True,
        text=True,
        check=False,
    )

    output = result.stdout + result.stderr
    if synthetic_key in output:
        pytest.fail("Gitleaks printed the unredacted synthetic key", pytrace=False)
    assert result.returncode != 0, output
    assert "leaks found: 1" in output, output


def test_pre_commit_checks_the_staged_python_snapshot(checkout: Path) -> None:
    for filename in (".python-version", "LICENSE", "README.md", "pyproject.toml", "uv.lock"):
        copy2(PROJECT / filename, checkout)
    copytree(PROJECT / "src", checkout / "src", ignore=ignore_patterns("__pycache__"))
    subprocess.run(["git", "add", "--", "."], cwd=checkout, check=True)

    source = checkout / "src/second_thought/domain/__init__.py"
    source.write_text("def broken(\n", encoding="utf-8")
    hook = checkout.parent / ".git/hooks/pre-commit"
    clean_index = subprocess.run(
        [hook], cwd=checkout.parent, capture_output=True, text=True, check=False
    )
    assert clean_index.returncode == 0, clean_index.stdout + clean_index.stderr
    assert "ruff format --check" in clean_index.stdout
    assert "Contracts: 3 kept, 0 broken" in clean_index.stdout

    subprocess.run(["git", "add", "--", source], cwd=checkout, check=True)
    broken_index = subprocess.run(
        [hook], cwd=checkout.parent, capture_output=True, text=True, check=False
    )
    output = broken_index.stdout + broken_index.stderr
    assert broken_index.returncode != 0, output
    assert "src/second_thought/domain/__init__.py" in output, output
