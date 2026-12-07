import hashlib
import os
import subprocess
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns, which

import pytest

PROJECT = Path(__file__).resolve().parents[1]
DOMAIN_INIT = Path("src/second_thought/domain/__init__.py")


@pytest.fixture
def installed_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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


@pytest.fixture
def checkout(installed_checkout: Path) -> Path:
    if which("gitleaks") is None:
        pytest.skip("Gitleaks is unavailable on PATH. Install gitleaks to run the hook checks.")
    return installed_checkout


def test_pre_commit_explains_how_to_install_missing_gitleaks(installed_checkout: Path) -> None:
    checkout = installed_checkout
    bin_dir = checkout / "test-bin"
    bin_dir.mkdir()
    for name in ("git", "dirname"):
        executable = which(name)
        assert executable is not None
        (bin_dir / name).symlink_to(executable)
    result = subprocess.run(
        [checkout / "scripts/pre-commit"],
        cwd=checkout,
        env=os.environ | {"PATH": str(bin_dir)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "install gitleaks" in result.stderr.lower()


@pytest.fixture
def linked_checkout(checkout: Path, tmp_path: Path) -> Path:
    _stage_project(checkout)
    baseline = _commit(checkout.parent, "Test baseline", "--no-verify")
    assert baseline.returncode == 0, baseline.stdout + baseline.stderr

    linked_root = tmp_path / "linked checkout"
    subprocess.run(
        ["git", "worktree", "add", "--quiet", "--detach", linked_root],
        cwd=checkout.parent,
        check=True,
    )
    return linked_root / checkout.name


def _stage_project(checkout: Path) -> None:
    for filename in (".python-version", "LICENSE", "README.md", "pyproject.toml", "uv.lock"):
        copy2(PROJECT / filename, checkout)
    copytree(PROJECT / "src", checkout / "src", ignore=ignore_patterns("__pycache__"))
    subprocess.run(["git", "add", "--", "."], cwd=checkout, check=True)


def _commit(root: Path, message: str, *options: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Hook Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            *options,
            "-m",
            message,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_synthetic_key_is_blocked(checkout: Path) -> None:
    synthetic_key = "ghp_" + hashlib.sha256(b"second-thought-hook-fixture").hexdigest()[:36]
    notes = checkout / "notes.md"
    notes.write_text(f"GITHUB_TOKEN={synthetic_key}\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", notes.name], cwd=checkout, check=True)
    notes.write_text("Clean working copy\n", encoding="utf-8")

    result = _commit(checkout.parent, "Try committing a synthetic key")
    output = result.stdout + result.stderr
    if synthetic_key in output:
        pytest.fail("Gitleaks printed the unredacted synthetic key", pytrace=False)
    assert result.returncode != 0, output
    assert "leaks found: 1" in output, output


def test_pre_commit_blocks_a_staged_synthetic_key(checkout: Path) -> None:
    _assert_synthetic_key_is_blocked(checkout)


def test_pre_commit_blocks_a_staged_synthetic_key_in_linked_worktree(linked_checkout: Path) -> None:
    _assert_synthetic_key_is_blocked(linked_checkout)


@pytest.mark.parametrize("legacy_symlink", [False, True])
def test_linked_installation_survives_removal_of_installing_worktree(
    checkout: Path, linked_checkout: Path, legacy_symlink: bool
) -> None:
    hook = checkout.parent / ".git/hooks/pre-commit"
    hook.unlink()
    if legacy_symlink:
        hook.symlink_to(linked_checkout / "scripts/pre-commit")
    subprocess.run(["make", "hooks"], cwd=linked_checkout, check=True)
    assert hook.is_file()
    assert not hook.is_symlink()
    subprocess.run(
        ["git", "worktree", "remove", linked_checkout.parent], cwd=checkout.parent, check=True
    )
    assert not linked_checkout.exists()
    _assert_synthetic_key_is_blocked(checkout)


def test_pre_commit_fails_closed_when_committing_worktree_checker_is_missing(
    installed_checkout: Path,
) -> None:
    checkout = installed_checkout
    (checkout / "scripts/pre-commit").unlink()
    result = _commit(checkout.parent, "Try committing without the checker", "--allow-empty")
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Second Thought pre-commit checker is missing or not executable" in output


def test_pre_commit_checks_the_staged_python_snapshot(checkout: Path) -> None:
    _stage_project(checkout)

    source = checkout / DOMAIN_INIT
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
    assert DOMAIN_INIT.as_posix() in output, output


def test_pre_commit_checks_staged_top_level_packages(checkout: Path) -> None:
    schema = checkout / "eval/suite/schema.py"
    schema.parent.mkdir(parents=True)
    schema.write_text("SCHEMA_VERSION = 1\n", encoding="utf-8")
    data = checkout / "data/fixtures.py"
    data.parent.mkdir()
    data.write_text('SAMPLE = "synthetic"\n', encoding="utf-8")
    imports = checkout / "tests/test_snapshot_imports.py"
    imports.parent.mkdir()
    imports.write_text(
        "from data.fixtures import SAMPLE\n"
        "from eval.suite.schema import SCHEMA_VERSION\n\n"
        "FIXTURE = (SAMPLE, SCHEMA_VERSION)\n",
        encoding="utf-8",
    )
    _stage_project(checkout)

    subprocess.run(["git", "update-index", "--skip-worktree", "--", data], cwd=checkout, check=True)
    data.unlink()
    schema.write_text("def broken_unstaged(\n", encoding="utf-8")
    clean_index = _commit(checkout.parent, "Commit the top-level packages")
    output = clean_index.stdout + clean_index.stderr
    assert clean_index.returncode == 0, output
    assert "ty check" in output
    assert "Contracts: 3 kept, 0 broken" in output

    subprocess.run(["git", "add", "--", schema], cwd=checkout, check=True)
    broken_index = _commit(checkout.parent, "Try committing the broken eval module")
    output = broken_index.stdout + broken_index.stderr
    assert broken_index.returncode != 0, output
    assert "eval/suite/schema.py" in output, output


def test_pre_commit_skips_fast_checks_for_changes_outside_the_project(checkout: Path) -> None:
    outside = checkout.parent / "outside.py"
    outside.write_text("def broken_outside_project(\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", outside], cwd=checkout.parent, check=True)

    result = _commit(checkout.parent, "Commit a change outside Second Thought")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "ruff format --check" not in output


def test_pre_commit_uses_the_linked_worktree_index(checkout: Path, linked_checkout: Path) -> None:
    (checkout / DOMAIN_INIT).write_text("def broken_in_main(\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", DOMAIN_INIT], cwd=checkout, check=True)

    source = linked_checkout / DOMAIN_INIT
    staged_source = '"""A clean change in the linked worktree."""\n'
    source.write_text(staged_source, encoding="utf-8")
    subprocess.run(["git", "add", "--", DOMAIN_INIT], cwd=linked_checkout, check=True)
    source.write_text("def broken_unstaged(\n", encoding="utf-8")

    result = _commit(linked_checkout.parent, "Commit the linked worktree change")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "ruff format --check" in output
    assert "Contracts: 3 kept, 0 broken" in output

    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{linked_checkout.name}/{DOMAIN_INIT.as_posix()}"],
        cwd=linked_checkout.parent,
        text=True,
    )
    assert committed == staged_source


def test_pre_commit_runs_directly_from_standalone_checkout(checkout: Path) -> None:
    subprocess.run(["git", "init", "--quiet", "--template="], cwd=checkout, check=True)
    _stage_project(checkout)

    result = subprocess.run(
        [checkout / "scripts/pre-commit"],
        cwd=checkout / "src",
        capture_output=True,
        text=True,
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "ruff format --check" in output
    assert "Contracts: 3 kept, 0 broken" in output
