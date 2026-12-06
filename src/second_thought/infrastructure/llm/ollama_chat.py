"""Non-streaming chat with Ollama Cloud, via the daemon or the direct API."""

from asyncio import timeout
from dataclasses import dataclass, field
from time import perf_counter
from typing import Literal, Self

import httpx
from pydantic import BaseModel, ConfigDict, NonNegativeInt, TypeAdapter, ValidationError

from second_thought.infrastructure.config import Settings

type Think = Literal[False, "low", "high", "max"]
type JsonObject = dict[str, object]

_DIRECT_URL = httpx.URL("https://ollama.com/api/chat")
_NANOSECONDS_PER_SECOND = 1_000_000_000
_NOT_FOUND = 404
_CHAT_TIMEOUT = httpx.Timeout(connect=5.0, read=40.0, write=10.0, pool=20.0)
_TOTAL_CHAT_SECONDS = 45.0


class OllamaChatError(Exception):
    """A safe error message that excludes request headers and response bodies."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        timed_out: bool = False,
        invalid_response: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.timed_out = timed_out
        self.invalid_response = invalid_response


class ToolCall(BaseModel):
    name: str
    arguments: object


class _ToolCallEnvelope(BaseModel):
    function: ToolCall


class _Message(BaseModel):
    content: str = ""
    tool_calls: tuple[_ToolCallEnvelope, ...] = ()


class _ChatResponse(BaseModel):
    model_config = ConfigDict(strict=True)

    message: _Message
    prompt_eval_count: NonNegativeInt | None = None
    eval_count: NonNegativeInt | None = None
    total_duration: NonNegativeInt | None = None


class _ModelTag(BaseModel):
    name: str
    digest: str


class _TagsResponse(BaseModel):
    models: list[_ModelTag]


@dataclass(frozen=True, slots=True)
class ChatResult:
    text: str = field(repr=False)
    tool_calls: tuple[ToolCall, ...]
    input_tokens: int | None
    output_tokens: int | None
    latency_seconds: float
    server_latency_seconds: float | None = None


class OllamaChat:
    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self._local = settings.llm_endpoint == "local_daemon"
        headers: dict[str, str] = {}
        try:
            url = httpx.URL(settings.llm_url)
            # The stock .env used this URL before endpoint selection was introduced.
            if self._local and url == _DIRECT_URL:
                url = httpx.URL(f"{settings.ollama_host.rstrip('/')}/api/chat")
        except httpx.InvalidURL:
            raise OllamaChatError("Invalid Ollama chat URL.") from None

        if self._local:
            if (
                url.scheme not in {"http", "https"}
                or url.host not in {"localhost", "127.0.0.1", "::1"}
                or url.userinfo
            ):
                raise OllamaChatError("Ollama daemon chat requires a loopback URL.")
            if url.host == "localhost":
                url = url.copy_with(host="127.0.0.1")
        else:
            if url != _DIRECT_URL:
                raise OllamaChatError("Direct Ollama chat requires https://ollama.com/api/chat.")
            if settings.ollama_api_key is None or not settings.ollama_api_key.get_secret_value():
                raise OllamaChatError("Direct Ollama chat requires OLLAMA_API_KEY.")
            headers["Authorization"] = f"Bearer {settings.ollama_api_key.get_secret_value()}"

        self._url = url
        self._model = self._model_name(settings.llm_model)
        self._headers = headers
        self._transport = transport
        self._http: httpx.Client | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None

    @property
    def model(self) -> str:
        return self._model

    def _model_name(self, model: str) -> str:
        base = model.removesuffix(":cloud").removesuffix("-cloud")
        if not self._local:
            return base
        cloud_suffix = "-cloud" if ":" in base.rsplit("/", 1)[-1] else ":cloud"
        return f"{base}{cloud_suffix}"

    def _request(
        self, method: str, url: httpx.URL, *, payload: JsonObject | None = None
    ) -> httpx.Response:
        if self._http is None:
            self._http = httpx.Client(
                headers=self._headers, transport=self._transport, timeout=60, trust_env=False
            )
        try:
            response = self._http.request(method, url, json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise OllamaChatError(f"Ollama returned HTTP {status}.", status_code=status) from None
        except httpx.RequestError, httpx.InvalidURL:
            raise OllamaChatError("Ollama request failed.") from None
        return response

    def chat(
        self,
        messages: list[JsonObject],
        *,
        model: str | None = None,
        think: Think = "high",
        tools: list[JsonObject] | None = None,
        options: JsonObject | None = None,
    ) -> ChatResult:
        payload = self._payload(messages, model=model, think=think, tools=tools, options=options)
        started = perf_counter()
        response = self._request("POST", self._url, payload=payload)
        return self._parse(response, perf_counter() - started)

    async def chat_async(
        self,
        messages: list[JsonObject],
        *,
        model: str,
        options: JsonObject,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> ChatResult:
        payload = self._payload(messages, model=model, think=False, tools=None, options=options)
        started = perf_counter()
        try:
            async with (
                timeout(_TOTAL_CHAT_SECONDS),
                httpx.AsyncClient(
                    headers=self._headers,
                    transport=transport,
                    timeout=_CHAT_TIMEOUT,
                    trust_env=False,
                    follow_redirects=False,
                ) as client,
            ):
                response = await client.post(self._url, json=payload)
                response.raise_for_status()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise OllamaChatError(f"Ollama returned HTTP {status}.", status_code=status) from None
        except TimeoutError, httpx.TimeoutException:
            raise OllamaChatError("Ollama chat timed out.", timed_out=True) from None
        except httpx.RequestError, httpx.InvalidURL:
            raise OllamaChatError("Ollama request failed.") from None
        return self._parse(response, perf_counter() - started)

    def _payload(
        self,
        messages: list[JsonObject],
        *,
        model: str | None,
        think: Think,
        tools: list[JsonObject] | None,
        options: JsonObject | None,
    ) -> JsonObject:
        payload: JsonObject = {
            "model": self._model_name(model) if model is not None else self.model,
            "messages": messages,
            "stream": False,
            "think": think,
        }
        if tools is not None:
            payload["tools"] = tools
        if options is not None:
            payload["options"] = options
        return payload

    @staticmethod
    def _parse(response: httpx.Response, elapsed: float) -> ChatResult:
        try:
            parsed = _ChatResponse.model_validate_json(response.content)
        except ValidationError:
            raise OllamaChatError("Invalid Ollama chat response.", invalid_response=True) from None
        return ChatResult(
            text=parsed.message.content,
            tool_calls=tuple(call.function for call in parsed.message.tool_calls),
            input_tokens=parsed.prompt_eval_count,
            output_tokens=parsed.eval_count,
            latency_seconds=elapsed,
            server_latency_seconds=(
                parsed.total_duration / _NANOSECONDS_PER_SECOND
                if parsed.total_duration is not None
                else None
            ),
        )

    def _daemon_url(self, path: str) -> httpx.URL:
        if not self._local:
            raise OllamaChatError("Model discovery requires the local Ollama daemon.")
        return self._url.copy_with(path=path, query=None, fragment=None)

    def local_tags(self) -> dict[str, str]:
        response = self._request("GET", self._daemon_url("/api/tags"))
        try:
            tags = _TagsResponse.model_validate_json(response.content)
        except ValidationError:
            raise OllamaChatError("Invalid Ollama tag listing.") from None
        return {tag.name: tag.digest for tag in tags.models}

    def show_local_model(self, model: str) -> JsonObject | None:
        try:
            response = self._request(
                "POST", self._daemon_url("/api/show"), payload={"model": model}
            )
        except OllamaChatError as error:
            if error.status_code == _NOT_FOUND:
                return None
            raise
        try:
            return TypeAdapter(JsonObject).validate_json(response.content)
        except ValidationError:
            raise OllamaChatError("Invalid Ollama model metadata.") from None
