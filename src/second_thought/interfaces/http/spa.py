"""Serve the Vite build after the backend routes."""

from pathlib import Path
from typing import override

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.status import HTTP_404_NOT_FOUND
from starlette.types import Scope

from second_thought.interfaces.http.sessions import session_page

_BACKEND_PATHS = {"api", "healthz", "readyz", ".well-known", "docs", "redoc", "openapi.json"}
_STATIC_PATHS = {"assets", "licenses", "video"}


class _SpaFiles(StaticFiles):
    async def _index(self, scope: Scope) -> Response:
        index = Path(str(self.directory)) / "index.html"
        try:
            content = await run_in_threadpool(index.read_bytes)
        except FileNotFoundError as error:
            raise HTTPException(HTTP_404_NOT_FOUND) from error
        return await session_page(Request(scope), content)

    @override
    async def get_response(self, path: str, scope: Scope) -> Response:
        if path in {".", "index.html"} and scope["method"] in {"GET", "HEAD"}:
            return await self._index(scope)
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTP_404_NOT_FOUND or path.partition("/")[0] in _STATIC_PATHS:
                raise
        return await self._index(scope)


class _SpaMount(Mount):
    def __init__(self, directory: Path) -> None:
        self.files = _SpaFiles(directory=directory)
        super().__init__("/", app=self.files, name="spa")

    @override
    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if (
            scope["type"] != "http"
            or self.files.get_path(scope).partition("/")[0] in _BACKEND_PATHS
        ):
            return Match.NONE, {}
        return super().matches(scope)


def mount_spa(app: FastAPI) -> None:
    directory = Path("frontend/dist").resolve()
    if directory.is_dir():
        app.routes.append(_SpaMount(directory))
