import subprocess
from pathlib import Path
from shutil import which

import pytest

from second_thought.infrastructure.config import Settings

PROJECT = Path(__file__).resolve().parents[1]


def test_runtime_data_dir_default_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATA_DIR", raising=False)
    assert Settings().data_dir == Path("var/data")

    volume = tmp_path / "volume"
    monkeypatch.setenv("DATA_DIR", str(volume))
    assert Settings().data_dir == volume


def test_git_exposes_seed_fixtures_and_ignores_runtime_data() -> None:
    git = which("git")
    if git is None:
        pytest.skip("Git is unavailable")
    checkout = subprocess.run(
        [git, "rev-parse", "--is-inside-work-tree"],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    if checkout.returncode != 0 or checkout.stdout.strip() != "true":
        pytest.skip("Fixture ignore rules require a Git checkout")

    fixtures = [
        path.relative_to(PROJECT).as_posix()
        for folder in ("registry", "scenarios")
        for path in sorted((PROJECT / "data" / folder).rglob("*.yaml"))
    ]
    assert fixtures
    result = subprocess.run(
        [git, "check-ignore", "--no-index", "--", *fixtures],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr

    runtime = subprocess.run(
        [git, "check-ignore", "-q", "--no-index", "--", "var/data/probe.sqlite"],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert runtime.returncode == 0, runtime.stderr
