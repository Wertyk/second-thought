"""Resolve the current use-case service."""

from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request

from second_thought.application import dto
from second_thought.application.use_cases.engine import Engine
from second_thought.bootstrap import Runtime, Session

# The ledger slice returns a conflict for operations it does not yet support.
ENGINE_ERRORS: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {
    409: {"model": dto.ErrorResponse},
    503: {"model": dto.ErrorResponse},
}
WRITE_ERRORS: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {
    413: {"model": dto.ErrorResponse},
    429: {"model": dto.ErrorResponse},
}
RATE_LIMIT_DETAIL = "Too many requests. Try again shortly."


def request_runtime(request: Request) -> Runtime:
    return cast(Runtime, request.app.state.runtime)


def request_session(request: Request) -> Session | None:
    return cast("Session | None", getattr(request.state, "session", None))


def visitor_ip(request: Request) -> str:
    """Use the peer address after the trusted Fly ingress translation."""
    return request.client.host if request.client else "unknown"


def get_engine(request: Request) -> Engine:
    if (session := request_session(request)) is not None:
        return session.engine
    runtime = request_runtime(request)
    if runtime.sandbox is not None:
        raise HTTPException(status_code=503, detail="No visitor sandbox is available.")
    engine = runtime.engine
    if engine is None:
        raise HTTPException(status_code=503, detail="No engine configured. Use ENGINE=fake.")
    return engine


EngineDep = Annotated[Engine, Depends(get_engine)]


def check_message_lengths(request: Request, *messages: str | None) -> None:
    sandbox = request_runtime(request).sandbox
    if sandbox is not None:
        cap = sandbox.settings.max_message_chars
        if any(message is not None and len(message) > cap for message in messages):
            raise HTTPException(
                status_code=413, detail=f"Messages must be at most {cap} characters."
            )


def check_batch_quota(request: Request, size: int) -> None:
    sandbox = request_runtime(request).sandbox
    session = request_session(request)
    # Middleware already charged one write for the request.
    if (
        sandbox is not None
        and session is not None
        and size > 1
        and not sandbox.rates.allow(
            session.id,
            visitor_ip(request),
            chat=False,
            now=sandbox.now().timestamp(),
            cost=size - 1,
        )
    ):
        raise HTTPException(
            status_code=429,
            detail=RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(sandbox.settings.rate_window_seconds)},
        )
