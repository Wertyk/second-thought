"""Keep the README's executable examples in sync with the real CLI."""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "samples"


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
