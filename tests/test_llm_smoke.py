import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Literal

import httpx
import pytest

from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.ollama_chat import ChatResult, ToolCall
from second_thought.infrastructure.llm.smoke import run_smoke, valid_extraction

_SNIPPET = "Customer: Deliver to Fernbridge next Monday."
_CLAIM = {
    "attribute": "delivery_city",
    "value": "Fernbridge",
    "polarity": "affirmed",
    "basis": "customer_report",
    "hedge": "certain",
    "valid_time": {"kind": "from", "expression": "next Monday"},
    "evidence_quote": "Deliver to Fernbridge next Monday.",
}
_ALIAS = "deepseek-v4.1-flash:cloud"
_DATED_TAG = "deepseek-v4.1-flash:1017-cloud"


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        (json.dumps({"claims": [_CLAIM]}), True),
        ('{"claims":[]}', True),
        ("invalid JSON", False),
        ('```json\n{"claims":[]}\n```', False),
        ('{"claims":[{"attribute":"delivery_city"}]}', False),
        ('{"claims":[],"extra":42}', False),
        (json.dumps({"claims": [{**_CLAIM, "evidence_quote": "Fictional quote"}]}), False),
        (json.dumps({"claims": [{**_CLAIM, "evidence_quote": " "}]}), False),
    ],
)
def test_prompt_json_scoring(text: str, valid: bool) -> None:
    response = ChatResult(text, (), 10, 5, 0.1)
    assert valid_extraction(response, _SNIPPET, "prompt JSON") is valid


@pytest.mark.parametrize(
    ("name", "arguments", "call_count", "valid"),
    [
        ("submit_claims", {"claims": [_CLAIM]}, 1, True),
        ("submit_claims", json.dumps({"claims": [_CLAIM]}), 1, True),
        ("submit_claims", "invalid JSON", 1, False),
        ("submit_claims", [], 1, False),
        ("submit_claims", {"claims": [{**_CLAIM, "evidence_quote": ""}]}, 1, False),
        ("submit_claims", {"claims": []}, 0, False),
        ("submit_claims", {"claims": []}, 2, False),
        ("other_tool", {"claims": []}, 1, False),
    ],
)
def test_tool_scoring_uses_one_named_calls_arguments(
    name: str, arguments: object, call_count: int, valid: bool
) -> None:
    response = ChatResult(
        '{"claims":[]}', (ToolCall(name=name, arguments=arguments),) * call_count, 10, 5, 0.1
    )
    assert valid_extraction(response, _SNIPPET, "tool call") is valid


@pytest.mark.parametrize("dated_manifest", ["same", "different", "unlisted"])
def test_smoke_compares_all_arms_and_writes_report(
    dated_manifest: Literal["same", "different", "unlisted"],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    arms: Counter[tuple[str, bool, bool]] = Counter()
    discovery: list[tuple[str, str]] = []
    expected_tag = _ALIAS if dated_manifest == "different" else _DATED_TAG

    def respond(request: httpx.Request) -> httpx.Response:
        assert "Authorization" not in request.headers
        if request.url.path == "/api/tags":
            assert request.method == "GET"
            models = [{"name": _ALIAS, "digest": "same"}]
            if dated_manifest != "unlisted":
                models.append({"name": _DATED_TAG, "digest": dated_manifest})
            return httpx.Response(200, json={"models": models})
        payload = json.loads(request.content)
        if request.url.path == "/api/show":
            discovery.append((request.method, payload["model"]))
            return httpx.Response(200, json={"model_info": {"general.architecture": "synthetic"}})

        assert request.url.path == "/api/chat"
        assert payload["model"] == expected_tag
        assert payload["think"] is False or payload["think"] == "low"
        assert "format" not in payload
        snippet = payload["messages"][-1]["content"]
        tool = "tools" in payload
        low = payload["think"] == "low"
        arms[snippet, tool, low] += 1
        message: dict[str, object] = {"content": "invalid JSON"}
        if tool and low:
            (function,) = (item["function"] for item in payload["tools"])
            assert function["parameters"]["required"] == ["claims"]
            message = {
                "tool_calls": [
                    {"function": {"name": function["name"], "arguments": {"claims": []}}}
                ]
            }
        return httpx.Response(
            200, json={"message": message, "prompt_eval_count": 100, "eval_count": 50}
        )

    settings = Settings(
        _env_file=None,
        llm_endpoint="local_daemon",
        llm_model=_ALIAS,
        llm_input_usd_per_million_tokens=Decimal("0.50"),
        llm_output_usd_per_million_tokens=Decimal("2"),
    )
    assert run_smoke(settings, transport=httpx.MockTransport(respond)) == 0
    assert len(arms) == 80
    assert set(arms.values()) == {1}
    assert len({snippet for snippet, _, _ in arms}) == 20
    assert discovery == (
        [("POST", _ALIAS), ("POST", _DATED_TAG)] if dated_manifest == "unlisted" else []
    )

    output = capsys.readouterr().out
    assert "20/20 (100%)" in output
    assert "0.003000" in output
    assert "Recommended JSON channel: tool call" in output
    assert 'Recommended think setting: "low"' in output
    assert f"Model tag to pin: {expected_tag}" in output

    report = json.loads(Path("var/llm-smoke.json").read_text(encoding="utf-8"))
    assert report["model_pin"]["tag"] == expected_tag
    assert report["samples_per_configuration"] == 20
    assert report["recommended"] == {"channel": "tool call", "think": "low"}
    assert [row["validity_rate"] for row in report["runs"]] == [0, 0, 0, 1]
    for row in report["runs"]:
        assert row["attempts"] == 20
        assert row["p95_seconds"] >= row["p50_seconds"]
        assert row["input_tokens"] == 2000
        assert row["output_tokens"] == 1000
        assert Decimal(row["estimated_cost_usd"]) == Decimal("0.003")
