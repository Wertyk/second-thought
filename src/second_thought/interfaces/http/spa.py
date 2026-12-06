"""Serve the Vite build after the backend routes."""

from pathlib import Path
from typing import override

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.status import HTTP_404_NOT_FOUND
from starlette.types import Scope

_BACKEND_PATHS = {"api", "healthz", "readyz", ".well-known", "docs", "redoc", "openapi.json"}


class _SpaFiles(StaticFiles):
    @override
    async def get_response(self, path: str, scope: Scope) -> Response:
        if path == ".":
            path = "index.html"
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTP_404_NOT_FOUND or path.partition("/")[0] == "assets":
                raise
        return await super().get_response("index.html", scope)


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
