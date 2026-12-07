"""Verify the README's executable examples and thesis word limit."""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "samples"


def test_readme_two_year_thesis_fits_word_limit() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = re.search(r"^## Two-year thesis\n(.*?)(?=^#{1,2} |\Z)", readme, re.M | re.S)
    assert section is not None, "Missing Two-year thesis section"

    result = subprocess.run(
        ["wc", "-w"], input=section[1], capture_output=True, text=True, timeout=5, check=True
    )
    words = int(result.stdout)
    assert 0 < words <= 300, f"Two-year thesis has {words} words (limit 300)"


def test_readme_failure_analysis_line_links_name_and_point_to_their_tests() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    checked = set()
    for heading in ("Where it breaks", "What forget means here"):
        start = readme.index(f"## {heading}\n")
        section = readme[start:].split("\n## ", maxsplit=1)[0]
        for label, source, line in re.findall(r"\[([^\]]+)\]\(([^ )]+)#L(\d+)\)", section):
            test = label.strip("`")
            file = ROOT / source
            definitions = {
                node.name: node.lineno
                for node in ast.parse(file.read_text(encoding="utf-8")).body
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
            }
            assert definitions.get(test) == int(line), (label, source, line)
            checked.add(test)
    assert {
        "test_implicit_replay_requires_verbatim_evidence_before_invalidation",
        "test_master_key_rotation_rewraps_live_keys_and_preserves_tombstones",
        "test_address_keys_use_aliases_and_keep_street_and_unit_identity",
    } <= checked


def test_readme_failure_transcript_matches_replay() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.failure_tests"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    _, marker, transcript = readme.partition("<!-- FAILURE-TESTS:START -->\n```text\n")
    expected, end, _ = transcript.partition("```\n<!-- FAILURE-TESTS:END -->")
    assert marker
    assert end
    assert result.stdout == expected

    echo = re.search(
        r"^FT-2 echo: Gold P=(\d\.\d{2}) .* vs naive (\d\.\d{2});", result.stdout, re.M
    )
    assert echo is not None
    assert f"| Gold loyalty tier | {echo[1]} | {echo[2]} |" in readme


def test_readme_receipts_verify_and_detect_a_changed_report() -> None:
    valid = SAMPLES / "forget-receipt.json"
    tampered = SAMPLES / "forget-receipt-tampered.json"
    original = json.loads(valid.read_text(encoding="utf-8"))
    assert original["synthetic"] is False
    assert original["hygiene"]["vacuumed"] is True
    original["hygiene"]["vacuumed"] = False
    assert json.loads(tampered.read_text(encoding="utf-8")) == original

    for path, code, output in ((valid, 0, "VALID\n"), (tampered, 1, "INVALID\n")):
        result = subprocess.run(
            [str(Path(sys.executable).with_name("second-thought")), "verify-receipt", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert (result.returncode, result.stdout) == (code, output), result.stderr
