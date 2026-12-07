import json
import logging
from pathlib import Path
from typing import Literal

import httpx
import pytest

from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.llm.ollama_chat import OllamaChat, OllamaChatError

_MESSAGES: list[dict[str, object]] = [{"role": "user", "content": "Synthetic support request."}]
_SENTINEL = "synthetic-ollama-bearer-sentinel"


@pytest.mark.parametrize(
    ("endpoint", "configured_model", "wire_model", "wire_url"),
    [
        (
            "local_daemon",
            None,
            "deepseek-v4.1-flash:1017-cloud",
            "http://127.0.0.1:11434/api/chat",
        ),
        (
            "direct",
            None,
            "deepseek-v4.1-flash:1017",
            "https://ollama.com/api/chat",
        ),
        (
            "local_daemon",
            "deepseek-v4.1-flash",
            "deepseek-v4.1-flash:cloud",
            "http://127.0.0.1:11434/api/chat",
        ),
        (
            "local_daemon",
            "deepseek-v4.1-flash:1017",
            "deepseek-v4.1-flash:1017-cloud",
            "http://127.0.0.1:11434/api/chat",
        ),
        (
            "direct",
            "deepseek-v4.1-flash:cloud",
            "deepseek-v4.1-flash",
            "https://ollama.com/api/chat",
        ),
        (
            "direct",
            "deepseek-v4.1-flash:1017-cloud",
            "deepseek-v4.1-flash:1017",
            "https://ollama.com/api/chat",
        ),
    ],
)
def test_chat_uses_selected_endpoint_and_model(
    monkeypatch: pytest.MonkeyPatch,
    endpoint: Literal["local_daemon", "direct"],
    configured_model: str | None,
    wire_model: str,
    wire_url: str,
) -> None:
    monkeypatch.setenv("OLLAMA_API_KEY", _SENTINEL)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_ENDPOINT", raising=False)

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == wire_url
        assert request.headers.get("Authorization") == (
            f"Bearer {_SENTINEL}" if endpoint == "direct" else None
        )
        assert json.loads(request.content) == {
            "model": wire_model,
            "messages": _MESSAGES,
            "stream": False,
            "think": False,
            "options": {"temperature": 0},
        }
        return httpx.Response(
            200,
            json={
                "message": {"content": "response"},
                "prompt_eval_count": 40,
                "eval_count": 15,
                "total_duration": 250_000_000,
            },
        )

    settings = (
        Settings(_env_file=None)
        if endpoint == "local_daemon" and configured_model is None
        else Settings(_env_file=None, llm_endpoint=endpoint)
    )
    if configured_model is not None:
        settings.llm_model = configured_model
    assert settings.llm_endpoint == endpoint
    with OllamaChat(settings, transport=httpx.MockTransport(respond)) as client:
        result = client.chat(_MESSAGES, think=False, options={"temperature": 0})

    assert result.text == "response"
    assert result.tool_calls == ()
    assert result.input_tokens == 40
    assert result.output_tokens == 15
    assert result.server_latency_seconds == 0.250
    assert result.latency_seconds > 0


def test_local_chat_accepts_url_override_without_key_and_parses_tool_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    tools: list[dict[str, object]] = [
        {
            "type": "function",
            "function": {"name": "submit_claims", "parameters": {"type": "object"}},
        }
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:12345/api/chat"
        assert "Authorization" not in request.headers
        payload = json.loads(request.content)
        assert payload["model"] == "deepseek-v4.1-flash:1017-cloud"
        assert payload["tools"] == tools
        assert payload["think"] == "low"
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": "",
                    "thinking": "synthetic reasoning",
                    "tool_calls": [
                        {"function": {"name": "submit_claims", "arguments": {"claims": []}}}
                    ],
                },
                "eval_count": 21,
            },
        )

    settings = Settings(_env_file=None, llm_url="http://127.0.0.1:12345/api/chat")
    assert settings.llm_endpoint == "local_daemon"
    with OllamaChat(settings, transport=httpx.MockTransport(respond)) as client:
        result = client.chat(_MESSAGES, model="deepseek-v4.1-flash:1017", think="low", tools=tools)

    assert result.text == ""
    (call,) = result.tool_calls
    assert call.name == "submit_claims"
    assert call.arguments == {"claims": []}
    assert result.input_tokens is None
    assert result.output_tokens == 21
    assert result.server_latency_seconds is None


@pytest.mark.usefixtures("test_dotenv")
def test_direct_chat_never_logs_or_prints_key_from_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    Path(".env").write_text(f"OLLAMA_API_KEY={_SENTINEL}\n", encoding="utf-8")
    caplog.set_level(logging.DEBUG)
    requests: list[httpx.URL] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url)
        assert request.headers["Authorization"] == f"Bearer {_SENTINEL}"
        return httpx.Response(
            307,
            headers={"Location": "https://example.test/redirect"},
            json={"error": _SENTINEL},
        )

    settings = Settings(llm_endpoint="direct")
    with (
        OllamaChat(settings, transport=httpx.MockTransport(respond)) as client,
        pytest.raises(OllamaChatError, match="Ollama returned HTTP 307") as error,
    ):
        client.chat(_MESSAGES)

    assert requests == [httpx.URL("https://ollama.com/api/chat")]
    output = capsys.readouterr()
    assert _SENTINEL not in output.out + output.err + caplog.text
    assert _SENTINEL not in str(error.value)


def test_direct_chat_rejects_missing_key_and_off_origin_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    with pytest.raises(OllamaChatError, match="requires OLLAMA_API_KEY"):
        OllamaChat(Settings(_env_file=None, llm_endpoint="direct"))

    monkeypatch.setenv("OLLAMA_API_KEY", _SENTINEL)
    with pytest.raises(OllamaChatError, match=r"requires https://ollama\.com/api/chat"):
        OllamaChat(
            Settings(_env_file=None, llm_endpoint="direct", llm_url="https://example.test/api/chat")
        )


@pytest.mark.parametrize(
    ("configured_url", "wire_url"),
    [
        ("http://127.0.0.1:12345/api/chat", "http://127.0.0.1:12345/api/chat"),
        ("http://localhost:12345/api/chat", "http://127.0.0.1:12345/api/chat"),
        ("http://[::1]:12345/api/chat", "http://[::1]:12345/api/chat"),
    ],
)
def test_local_chat_accepts_loopback_with_custom_port(configured_url: str, wire_url: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == wire_url
        return httpx.Response(200, json={"message": {"content": "response"}})

    settings = Settings(_env_file=None, llm_endpoint="local_daemon", llm_url=configured_url)
    with OllamaChat(settings, transport=httpx.MockTransport(respond)) as client:
        assert client.chat(_MESSAGES).text == "response"


@pytest.mark.parametrize(
    ("llm_url", "ollama_host"),
    [
        ("https://example.test/api/chat", "http://127.0.0.1:11434"),
        ("http://127.0.0.1.example.test:12345/api/chat", "http://127.0.0.1:11434"),
        ("http://localhost@example.test/api/chat", "http://127.0.0.1:11434"),
        ("https://ollama.com/api/chat", "http://192.0.2.1:12345"),
    ],
)
def test_local_chat_rejects_remote_origins_before_request(llm_url: str, ollama_host: str) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        pytest.fail("The daemon transport attempted an outbound request")

    settings = Settings(
        _env_file=None, llm_endpoint="local_daemon", llm_url=llm_url, ollama_host=ollama_host
    )
    with pytest.raises(OllamaChatError, match="requires a loopback URL"):
        OllamaChat(settings, transport=httpx.MockTransport(respond))
