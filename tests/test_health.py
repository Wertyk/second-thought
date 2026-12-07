import asyncio
from base64 import b64encode
from importlib.metadata import version
from pathlib import Path
from secrets import token_bytes

import httpx
import pytest

from second_thought.bootstrap import EngineMode
from second_thought.interfaces.http.app import create_app


@pytest.mark.usefixtures("test_dotenv")
def test_healthz_uses_dotenv_and_reports_runtime_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_MODE", raising=False)
    (tmp_path / ".env").write_text("LLM_MODE=replay\n", encoding="utf-8")

    async def get_health() -> httpx.Response:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/healthz")

    response = asyncio.run(get_health())

    assert response.status_code == 200
    assert response.json() == {
        "version": version("second-thought"),
        "llm_mode": "replay",
        "embedder": "unconfigured",
    }


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("fake", (200, "fake", "fake")),
        ("real", (200, "unconfigured", "replay")),
        ("unconfigured", (503, "unconfigured", "replay")),
    ],
)
def test_runtime_reports_engine_and_embedder_modes_over_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: EngineMode,
    expected: tuple[int, str, str],
) -> None:
    status, embedder, llm_mode = expected
    monkeypatch.setenv("ENGINE", mode)
    monkeypatch.setenv("EMBED_PROBE", "0")
    monkeypatch.setenv("LLM_MODE", "replay")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())

    async def verify() -> None:
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            ready = await client.get("/readyz")
            health = await client.get("/healthz")
        assert ready.status_code == status
        expected_ready = {"ready": mode != "unconfigured", "engine": mode}
        if mode == "real":
            expected_ready.update(
                ollama="disabled",
                embedder=embedder,
                llm_mode=llm_mode,
                daily_budget_remaining_usd=0,
                active_sessions=0,
            )
        assert ready.json() == expected_ready
        assert health.status_code == 200
        assert health.json() == {
            "version": version("second-thought"),
            "llm_mode": llm_mode,
            "embedder": embedder,
        }

    asyncio.run(verify())
