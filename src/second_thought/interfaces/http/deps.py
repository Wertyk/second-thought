"""Resolve the current use-case service."""

from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request

from second_thought.application.use_cases.engine import Engine
from second_thought.bootstrap import Runtime


async def get_engine(request: Request) -> Engine:
    runtime = cast(Runtime, request.app.state.runtime)
    if runtime.engine is None:
        raise HTTPException(status_code=503, detail="No engine configured. Use ENGINE=fake.")
    return runtime.engine


EngineDep = Annotated[Engine, Depends(get_engine)]
