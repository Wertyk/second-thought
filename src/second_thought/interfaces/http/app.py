"""FastAPI app factory."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.middleware.body_limit import RequestBodyLimitMiddleware

from second_thought.application import dto
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.bootstrap import EngineMode, Runtime, build_runtime
from second_thought.interfaces.http.routers import demo, judge, receipts, subjects
from second_thought.interfaces.http.sessions import public_session
from second_thought.interfaces.http.spa import mount_spa

_JANITOR_INTERVAL = 600
_LOG = logging.getLogger(__name__)


_PUBLIC_HEADERS = {
    # Radix, chart and graph components use runtime styles. The uncertainty pattern
    # in the stylesheet uses a data-URL SVG mask.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


async def _public_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    response.headers.update(_PUBLIC_HEADERS)
    return response


async def _public_server_error(_request: Request, _error: Exception) -> PlainTextResponse:
    return PlainTextResponse("Internal Server Error", status_code=500, headers=_PUBLIC_HEADERS)


async def _janitor(runtime: Runtime) -> None:
    while True:
        await asyncio.sleep(_JANITOR_INTERVAL)
        try:
            await run_in_threadpool(runtime.reap_sessions)
        except OSError:
            _LOG.warning("Could not remove expired visitor sandboxes. Will retry.")


async def _prepare_sandbox(runtime: Runtime) -> None:
    try:
        await run_in_threadpool(runtime.start)
    except Exception:
        _LOG.error("Could not prepare the visitor template. The next API request will retry.")


def create_app(*, engine_mode: EngineMode | None = None, runtime: Runtime | None = None) -> FastAPI:
    runtime = runtime or build_runtime(engine_mode)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        prepare = asyncio.create_task(_prepare_sandbox(runtime))
        janitor = asyncio.create_task(_janitor(runtime))
        try:
            yield
        finally:
            janitor.cancel()
            with suppress(asyncio.CancelledError):
                await janitor
            await prepare
            await run_in_threadpool(runtime.close)

    app = FastAPI(
        title="Second Thought",
        version=runtime.version,
        lifespan=lifespan,
        docs_url=None if runtime.public_demo else "/docs",
        redoc_url=None if runtime.public_demo else "/redoc",
    )
    app.state.runtime = runtime
    if runtime.sandbox is not None:
        # Keep the byte limit inside the session middleware so 413s also get no-store.
        app.add_middleware(RequestBodyLimitMiddleware, max_body_size=1_048_576)
    app.middleware("http")(public_session)
    if runtime.public_demo:
        app.middleware("http")(_public_headers)
        app.add_exception_handler(500, _public_server_error)

    @app.get("/healthz", response_model=dto.HealthResponse)
    async def healthz() -> dto.HealthResponse:
        return runtime.health

    @app.get(
        "/readyz",
        response_model=dto.ReadyResponse,
        response_model_exclude_none=True,
        responses={503: {"model": dto.ReadyResponse}},
    )
    async def readyz(response: Response) -> dto.ReadyResponse:
        status = await run_in_threadpool(runtime.ready)
        if not status.ready:
            response.status_code = 503
        return status

    @app.exception_handler(ResourceNotFound)
    async def not_found(_request: Request, error: ResourceNotFound) -> JSONResponse:
        return JSONResponse(dto.ErrorResponse(detail=str(error)).model_dump(), status_code=404)

    @app.exception_handler(OperationConflict)
    async def conflict(_request: Request, error: OperationConflict) -> JSONResponse:
        return JSONResponse(dto.ErrorResponse(detail=str(error)).model_dump(), status_code=409)

    app.include_router(demo.router)
    app.include_router(judge.router)
    app.include_router(subjects.router)
    app.include_router(receipts.router)
    mount_spa(app)
    return app
