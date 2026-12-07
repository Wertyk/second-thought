from pathlib import Path

import httpx
import pytest

from second_thought.interfaces.http.app import create_app

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_spa_serves_assets_and_falls_back_to_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    dist = tmp_path / "frontend" / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "licenses").mkdir()
    (dist / "licenses/example.txt").write_text("Synthetic notice", encoding="utf-8")
    index = "<!doctype html><title>Second Thought</title>"
    (dist / "index.html").write_text(index, encoding="utf-8")
    javascript = "console.log('SPA asset');"
    (assets / "app.js").write_text(javascript, encoding="utf-8")

    transport = httpx.ASGITransport(app=create_app(engine_mode="fake"))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for path in ("/", "/c/C-1001", "/unknown/path"):
            response = await client.get(path)
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert response.text.startswith(index)
            assert "Synthetic data · Development fake engine" in response.text

        asset = await client.get("/assets/app.js")
        assert asset.status_code == 200
        assert asset.text == javascript
        assert (await client.get("/assets/missing.js")).status_code == 404
        notice = await client.get("/licenses/example.txt")
        assert notice.headers["content-type"].startswith("text/plain")
        assert notice.text == "Synthetic notice"
        assert (await client.get("/licenses/missing.txt")).status_code == 404
        assert (await client.get("/video/timeline.json")).status_code == 404
        assert (await client.get("/api/meta")).json()["engine"] == "fake"
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/readyz")).json()["ready"] is True
        assert (await client.get("/.well-known/second-thought-signing-key")).status_code == 200
        assert (await client.post("/api/meta")).status_code == 405

        for path in ("/api", "/api/missing", "/.well-known/missing", "/healthz/missing"):
            response = await client.get(path, headers={"accept": "text/html"})
            assert response.status_code == 404
            assert response.json()["detail"] == "Not Found"


async def test_spa_is_not_mounted_without_a_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    transport = httpx.ASGITransport(app=create_app(engine_mode="fake"))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/")).status_code == 404
        assert (await client.get("/api/meta")).status_code == 200
