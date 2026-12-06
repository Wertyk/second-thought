"""FastAPI app factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from second_thought.application import dto
from second_thought.application.use_cases.engine import OperationConflict, ResourceNotFound
from second_thought.bootstrap import EngineMode, build_runtime
from second_thought.interfaces.http.routers import demo, receipts, subjects
from second_thought.interfaces.http.spa import mount_spa


def create_app(*, engine_mode: EngineMode | None = None) -> FastAPI:
    runtime = build_runtime(engine_mode)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        try:
            if runtime.model_loop is not None:
                runtime.model_loop.start()
            yield
        finally:
            runtime.close()

    app = FastAPI(title="Second Thought", version=runtime.version, lifespan=lifespan)
    app.state.runtime = runtime

    @app.get("/healthz", response_model=dto.HealthResponse)
    async def healthz() -> dto.HealthResponse:
        return runtime.health

    @app.get(
        "/readyz", response_model=dto.ReadyResponse, responses={503: {"model": dto.ReadyResponse}}
    )
    async def readyz(response: Response) -> dto.ReadyResponse:
        ready = runtime.engine is not None
        if not ready:
            response.status_code = 503
        return dto.ReadyResponse(ready=ready, engine=runtime.engine_mode)

    @app.exception_handler(ResourceNotFound)
    async def not_found(_request: Request, error: ResourceNotFound) -> JSONResponse:
        return JSONResponse(dto.ErrorResponse(detail=str(error)).model_dump(), status_code=404)

    @app.exception_handler(OperationConflict)
    async def conflict(_request: Request, error: OperationConflict) -> JSONResponse:
        return JSONResponse(dto.ErrorResponse(detail=str(error)).model_dump(), status_code=409)

    app.include_router(demo.router)
    app.include_router(subjects.router)
    app.include_router(receipts.router)
    mount_spa(app)
    return app
