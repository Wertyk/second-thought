import asyncio
from importlib.metadata import version
from pathlib import Path

import httpx
import pytest

from second_thought.interfaces.http.app import create_app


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
