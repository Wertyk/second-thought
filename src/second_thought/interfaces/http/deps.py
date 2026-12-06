"""Resolve the current use-case service."""

from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine
from second_thought.bootstrap import Runtime

# The ledger slice returns a conflict for operations it does not yet support.
ENGINE_ERRORS: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {
    409: {"model": dto.ErrorResponse},
    503: {"model": dto.ErrorResponse},
}


async def get_engine(request: Request) -> Engine:
    runtime = cast(Runtime, request.app.state.runtime)
    if runtime.engine is None:
        raise HTTPException(status_code=503, detail="No engine configured. Use ENGINE=fake.")
    return runtime.engine


EngineDep = Annotated[Engine, Depends(get_engine)]
