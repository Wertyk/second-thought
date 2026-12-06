from base64 import b64encode
from pathlib import Path
from typing import Literal

import httpx
import pytest

from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.interfaces.http.app import create_app

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize("mode", ["fake", "real"])
async def test_meta_exposes_the_scenario_turns(
    mode: Literal["fake", "real"], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(bytes(range(32))).decode())
    transport = httpx.ASGITransport(app=create_app(engine_mode=mode))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/meta")

    assert response.status_code == 200
    meta = response.json()
    assert meta["engine"] == mode
    turns = load_scenarios().turns
    assert {turn.id for turn in turns} >= {"T1", "T2", "T3"}
    assert meta["suggestions"] == [
        {"id": turn.id, **turn.request.model_dump(include={"subject", "channel", "text"})}
        for turn in turns
    ]
    assert {row["subject"] for row in meta["suggestions"]} <= {
        customer["id"] for customer in meta["customers"]
    }
