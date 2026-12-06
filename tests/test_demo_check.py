"""Verify clean-demo fixture provenance without building the SPA."""

import json
import subprocess
from pathlib import Path

import pytest

from second_thought import bootstrap

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts import demo_check


def _git(directory: Path, *args: str) -> str:
    return subprocess.check_output(("git", *args), cwd=directory, text=True).strip()


def test_clean_demo_uses_git_blobs_and_excludes_untracked_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "source"
    fixtures = repo / "data/fixtures/replay"
    fixtures.mkdir(parents=True)
    tracked = fixtures / ("0" * 64 + ".json")
    tracked.write_text('{"response":"audited response"}', encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    tree = _git(repo, "write-tree")
    tracked.write_text('{"response":"working tree response"}', encoding="utf-8")
    untracked = fixtures / ("1" * 64 + ".json")
    untracked.write_text('{"response":"untracked response"}', encoding="utf-8")
    monkeypatch.setattr(demo_check, "ROOT", repo)
    monkeypatch.setenv("DEMO_CHECK_TREE", tree)

    destination = tmp_path / "checkout"
    demo_check.copy_tracked_tree(destination)
    archived = destination / "data/fixtures/replay"
    assert sorted(path.name for path in archived.iterdir()) == [tracked.name]
    assert json.loads((archived / tracked.name).read_bytes()) == {"response": "audited response"}


def test_export_refreshes_generated_manifest_and_preserves_supplemental_fixtures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retired, supplemental, generated = ("0" * 64, "1" * 64, "2" * 64)
    spool = tmp_path / "spool.json"
    spool.write_text(json.dumps({generated: "updated response"}), encoding="utf-8")
    fixtures = tmp_path / "data/fixtures"
    replay = fixtures / "replay"
    replay.mkdir(parents=True)
    manifest = fixtures / "recorded_keys.json"
    manifest.write_text(json.dumps([retired, supplemental]), encoding="utf-8")
    (fixtures / "supplemental_keys.json").write_text(json.dumps([supplemental]), encoding="utf-8")
    for key in (retired, supplemental):
        (replay / f"{key}.json").write_text('{"response":"old response"}', encoding="utf-8")
    monkeypatch.setattr(bootstrap, "RECORDING", spool)
    monkeypatch.setattr(bootstrap, "_FIXTURES", fixtures)

    assert bootstrap.export_replay() == 0
    assert json.loads(manifest.read_bytes()) == [generated]
    assert sorted(path.stem for path in replay.iterdir()) == [supplemental, generated]
    demo_check.check_replay_manifest(fixtures)
    (replay / f"{generated}.json").unlink()
    with pytest.raises(ValueError, match="missing"):
        demo_check.check_replay_manifest(fixtures)
    (replay / f"{generated}.json").write_text('{"response":"restored"}', encoding="utf-8")
    (replay / f"{retired}.json").write_text('{"response":"unexpected"}', encoding="utf-8")
    with pytest.raises(ValueError, match="unlisted"):
        demo_check.check_replay_manifest(fixtures)


def test_checked_in_replay_manifest_covers_every_response() -> None:
    demo_check.check_replay_manifest(Path("data/fixtures"))
