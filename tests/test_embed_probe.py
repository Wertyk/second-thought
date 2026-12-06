import asyncio
import json
from functools import partial
from threading import Event

import httpx
import pytest

from second_thought.infrastructure.embeddings.ollama_probe import OllamaEmbeddingProbe
from second_thought.interfaces.http.app import create_app


@pytest.mark.parametrize(
    "host",
    [
        "http://ollama.com",
        "http://127.0.0.1.ollama.com",
        "http://localhost@ollama.com",
        "http://192.0.2.1:11434",
        "http://0.0.0.0:11434",
        "https://localhost:11434",
    ],
)
def test_probe_refuses_urls_outside_loopback_http(host: str) -> None:
    with pytest.raises(ValueError, match="requires a loopback HTTP URL"):
        OllamaEmbeddingProbe(host, "nomic-embed-text:v1.5")


@pytest.mark.parametrize(
    ("upstream", "status", "dimension"),
    [
        (httpx.Response(200, json={"embeddings": [[0.1] * 768]}), "ollama:ok", 768),
        (httpx.Response(200, json={"embeddings": [[]]}), "ollama:unavailable", None),
        (httpx.Response(200, json={"embeddings": [["0.1"]]}), "ollama:unavailable", None),
        (httpx.Response(503), "ollama:unavailable", None),
        (
            httpx.Response(307, headers={"location": "https://ollama.com/api/embed"}),
            "ollama:unavailable",
            None,
        ),
        (httpx.ReadTimeout("Ollama probe timed out"), "ollama:unavailable", None),
    ],
)
def test_healthz_caches_one_background_startup_probe(
    monkeypatch: pytest.MonkeyPatch,
    upstream: httpx.Response | httpx.ReadTimeout,
    status: str,
    dimension: int | None,
) -> None:
    monkeypatch.setenv("EMBED_PROBE", "1")
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    monkeypatch.setenv("EMBED_MODEL", "nomic-embed-text:v1.5")
    release_probe = Event()
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert release_probe.wait(timeout=5)
        if isinstance(upstream, httpx.ReadTimeout):
            raise upstream
        return upstream

    monkeypatch.setattr(
        "second_thought.bootstrap.OllamaEmbeddingProbe",
        partial(OllamaEmbeddingProbe, transport=httpx.MockTransport(handle)),
    )

    async def verify_health() -> None:
        transport = httpx.ASGITransport(app=create_app(engine_mode="fake"))
        async with (
            asyncio.timeout(3),
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            try:
                pending = await client.get("/healthz")
                assert pending.status_code == 200
                assert pending.json()["embedder"] == "ollama:pending"
                assert "embedder_dimension" not in pending.json()
            finally:
                release_probe.set()

            while True:
                response = await client.get("/healthz")
                if response.json()["embedder"] != "ollama:pending":
                    break
                await asyncio.sleep(0.01)

            assert response.status_code == 200
            assert response.json()["embedder"] == status
            if dimension is None:
                assert "embedder_dimension" not in response.json()
            else:
                assert response.json()["embedder_dimension"] == dimension
            assert (await client.get("/healthz")).json() == response.json()

    asyncio.run(verify_health())

    (request,) = requests
    assert request.method == "POST"
    assert request.url == "http://127.0.0.1:11434/api/embed"
    assert json.loads(request.content) == {
        "model": "nomic-embed-text:v1.5",
        "input": "Second Thought health probe",
    }
