import asyncio
import json
from base64 import b64encode
from functools import partial
from pathlib import Path
from secrets import token_bytes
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


@pytest.fixture
def embed_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBED_PROBE", "1")
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    monkeypatch.setenv("EMBED_MODEL", "nomic-embed-text:v1.5")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())
    monkeypatch.delenv("EMBED_DIM", raising=False)


@pytest.mark.usefixtures("embed_environment")
@pytest.mark.parametrize(
    ("upstream", "status", "dimension", "configured_dimension"),
    [
        (httpx.Response(200, json={"embeddings": [[0.1] * 768]}), "ollama:ok", 768, None),
        (
            httpx.Response(200, json={"embeddings": [[0.1] * 767]}),
            "ollama:wrong_dimension",
            767,
            None,
        ),
        (httpx.Response(200, json={"embeddings": [[0.1] * 3]}), "ollama:ok", 3, 3),
        (httpx.Response(200, json={"embeddings": [[]]}), "ollama:wrong_dimension", 0, None),
        (httpx.Response(200, json={"embeddings": [["0.1"]]}), "ollama:unavailable", None, None),
        (httpx.Response(503), "ollama:unavailable", None, None),
        (
            httpx.Response(307, headers={"location": "https://ollama.com/api/embed"}),
            "ollama:unavailable",
            None,
            None,
        ),
        (httpx.ReadTimeout("Ollama probe timed out"), "ollama:unavailable", None, None),
    ],
)
def test_readyz_starts_one_background_probe_and_healthz_only_reads_it(
    monkeypatch: pytest.MonkeyPatch,
    upstream: httpx.Response | httpx.ReadTimeout,
    status: str,
    dimension: int | None,
    configured_dimension: int | None,
) -> None:
    if configured_dimension is not None:
        monkeypatch.setenv("EMBED_DIM", str(configured_dimension))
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
        transport = httpx.ASGITransport(app=create_app(engine_mode="real"))
        async with (
            asyncio.timeout(3),
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            try:
                pending = await client.get("/healthz")
                assert pending.status_code == 200
                assert pending.json()["embedder"] == "ollama:pending"
                assert "embedder_dimension" not in pending.json()
                assert not requests
                ready = await client.get("/readyz")
                assert ready.status_code == 200
                assert ready.json()["ollama"] == "pending"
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
            ready = await client.get("/readyz")
            assert ready.json()["ollama"] == status.removeprefix("ollama:")
            assert ready.json()["embedder"] == status

    asyncio.run(verify_health())

    (request,) = requests
    assert request.method == "POST"
    assert request.url == "http://127.0.0.1:11434/api/embed"
    assert json.loads(request.content) == {
        "model": "nomic-embed-text:v1.5",
        "input": "Second Thought health probe",
    }
