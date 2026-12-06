"""Keep replay fixtures safe to distribute with a keyless checkout."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

FIXTURES = Path("data/fixtures")
EXAMPLE_DOMAINS = {"example.com", "example.net", "example.org"}
EMAIL = re.compile(r"[\w.+%-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.I)
LOCAL_PATH = re.compile(
    r"(?<![\w:/])/(?!/)[\w.~%-]+"
    r"|(?<!\w)[a-z]:[\\/][^\s\x22]+"
    r"|\\\\[\w.-]+\\[\w.-]+"
    r"|file:///",
    re.I,
)
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-(?:proj-|ant-)?)[\w-]{20,}"
    r"|\b(?:AIza|npm_|pypi-)[\w-]{30,}"
    r"|\beyJ[\w-]{6,}\.[\w-]{8,}\.[\w-]{8,}"
    r"|\b(?i:Bearer)\s+[\w./+-]{16,}"
    r"|\b(?i:[\w-]*(?:(?:api|access)[_-]?key|secret|password|token))"
    r"[\x22']?\s*[:=]\s*[\x22']?[\w./+-]{16,}"
)


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
        # The model response field can itself be a serialized JSON object.
        if value.lstrip().startswith(("{", "[")):
            try:
                nested = json.loads(value)
            except json.JSONDecodeError:
                return
            yield from _strings(nested)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)


def _findings(text: str) -> set[str]:
    result = set()
    if SECRET.search(text):
        result.add("secret-like value")
    if LOCAL_PATH.search(text):
        result.add("absolute local path")
    if any(domain.lower() not in EXAMPLE_DOMAINS for domain in EMAIL.findall(text)):
        result.add("non-example e-mail domain")
    return result


def test_replay_fixtures_contain_only_synthetic_data() -> None:
    violations = []
    for path in sorted(FIXTURES.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        findings = _findings(text)
        if path.suffix == ".json":
            for value in _strings(json.loads(text)):
                findings.update(_findings(value))
        if findings:
            violations.append(f"{path}: {', '.join(sorted(findings))}")
    assert not violations, "Fixture hygiene violations:\n" + "\n".join(violations)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ssh-ed25519 test@example.org", set()),
        ("demo@EXAMPLE.NET", set()),
        ("mailto:demo@example.com", set()),
        ("https://example.com/data/fixtures", set()),
        ("C-1001; Asia/Dubai; 0/12", set()),
        ("demo@tamramarket.example", {"non-example e-mail domain"}),
        ("/Users/demo/local-data", {"absolute local path"}),
        ("Z:\\Demo\\Local", {"absolute local path"}),
        ("-----BEGIN " + "PRIVATE KEY-----", {"secret-like value"}),
        ("OLLAMA_API_KEY=" + "a" * 24, {"secret-like value"}),
        ("gh" + "p_" + "a" * 36, {"secret-like value"}),
    ],
)
def test_fixture_hygiene_recognizes_sensitive_patterns(text: str, expected: set[str]) -> None:
    assert _findings(text) == expected
