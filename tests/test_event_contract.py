import asyncio
from base64 import b64encode
from pathlib import Path
from secrets import token_bytes

import httpx
import pytest

from second_thought.bootstrap import EngineMode
from second_thought.interfaces.http.app import create_app


@pytest.mark.parametrize("mode", ["fake", "real"])
@pytest.mark.parametrize("idempotency_key", [None, "explicit-id-contract"])
def test_explicit_event_ids_support_retries_conflicts_and_child_references(
    mode: EngineMode,
    idempotency_key: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())
    monkeypatch.setenv("EMBED_PROBE", "0")

    async def verify() -> None:
        transport = httpx.ASGITransport(app=create_app(engine_mode=mode))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            path = "/api/events"
            body = {
                "event_id": "E18",
                "idempotency_key": idempotency_key,
                "subject": "C-1001",
                "channel": "whatsapp",
                "fields": {"home_city": "Bristol"},
            }
            first = await client.post(path, json=body)
            assert first.status_code == 200, first.text
            assert first.json()["event"]["id"] == "E18"
            assert (await client.post(path, json=body)).json() == first.json()

            changed = body | {"fields": {"home_city": "Edinburgh"}}
            conflict = await client.post(path, json=changed)
            assert conflict.status_code == 409
            assert conflict.json() == {"detail": "Event ID is already in use"}
            assert (
                await client.post(f"{path}/batch", json={"events": [changed]})
            ).status_code == 409
            assert (await client.post(path, json=body)).json() == first.json()

            child = body | {
                "event_id": "ref-child",
                "idempotency_key": None,
                "channel": "crm_sync",
                "derived_from": ["E18"],
            }
            result = await client.post(path, json=child)
            assert result.status_code == 200, result.text
            assert result.json()["event"]["derived_from"] == ["E18"]
            assert result.json()["claims"][0]["basis"] == "restated"
            source = await client.post(
                path,
                json=child | {"event_id": "source-child", "derived_from": [], "source_ref": "E18"},
            )
            assert source.status_code == 200, source.text
            assert source.json()["event"]["derived_from"] == ["E18"]
            assert source.json()["claims"][0]["basis"] == "restated"
            for overrides in ({"derived_from": ["missing"]}, {"subject": "C-1002"}):
                refused = await client.post(path, json=child | {"event_id": "other"} | overrides)
                assert refused.status_code == 404

    asyncio.run(verify())
