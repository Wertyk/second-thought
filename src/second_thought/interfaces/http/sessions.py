"""Translate public HTTP cookies and request limits to sandbox leases."""

import hmac
import re
from collections.abc import Awaitable, Callable
from typing import cast

from fastapi import Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from second_thought.application import dto
from second_thought.bootstrap import Runtime, SessionCapacity, new_session_id
from second_thought.interfaces.http.deps import RATE_LIMIT_DETAIL

_COOKIE = "st_sid"
_SIGNED_SESSION = re.compile(r"([0-9a-f]{32})\.([0-9]{1,14})\.([0-9a-f]{64})")
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})


def _signed(sid: str, expires: int, secret: bytes) -> str:
    payload = f"{sid}.{expires}"
    tag = hmac.digest(secret, payload.encode(), "sha256").hex()
    return f"{payload}.{tag}"


def _cookie_sid(cookie: str, now: float, secret: bytes) -> str | None:
    if _SIGNED_SESSION.fullmatch(cookie) is None:
        return None
    sid, expires, _tag = cookie.split(".")
    deadline = int(expires)
    if deadline <= now or not hmac.compare_digest(_signed(sid, deadline, secret), cookie):
        return None
    return sid


def _set_cookie(request: Request, response: Response, value: str, ttl: int) -> None:
    response.set_cookie(
        _COOKIE,
        value,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"


async def public_session(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    runtime = cast(Runtime, request.app.state.runtime)
    sandbox = runtime.sandbox
    if sandbox is None:
        return await call_next(request)

    path = str(request.scope["path"])
    root = request.scope.get("root_path", "")
    if root and path.startswith(f"{root}/"):
        path = path.removeprefix(root)
    if not (path.startswith("/api/") or path == "/.well-known/second-thought-signing-key"):
        response = await call_next(request)
        if response.headers.get("content-type", "").startswith("text/html"):
            # Give the page's parallel API requests one identity before any database is opened.
            secret = await run_in_threadpool(lambda: sandbox.cookie_secret)
            now = sandbox.now().timestamp()
            if _cookie_sid(request.cookies.get(_COOKIE, ""), now, secret) is None:
                ttl = sandbox.pool.ttl
                _set_cookie(
                    request, response, _signed(new_session_id(), int(now + ttl), secret), ttl
                )
            else:
                response.headers["Cache-Control"] = "no-store"
        return response

    secret = await run_in_threadpool(lambda: sandbox.cookie_secret)
    now = sandbox.now().timestamp()
    sid = _cookie_sid(request.cookies.get(_COOKIE, ""), now, secret) or new_session_id()
    if request.method not in _SAFE and not sandbox.rates.allow(
        sid,
        request.client.host if request.client else "unknown",
        chat=path.rstrip("/") == "/api/chat/turn",
        now=now,
    ):
        return JSONResponse(
            dto.ErrorResponse(detail=RATE_LIMIT_DETAIL).model_dump(),
            status_code=429,
            headers={
                "Retry-After": str(sandbox.settings.rate_window_seconds),
                "Cache-Control": "no-store",
            },
        )

    lease = sandbox.pool.lease(sid)
    try:
        session = await run_in_threadpool(lease.__enter__)
    except SessionCapacity:
        return JSONResponse(
            dto.ErrorResponse(
                detail="All visitor sandboxes are busy. Try again shortly."
            ).model_dump(),
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    try:
        # Keep readers out of a reset and serialize the full write operation, including
        # model preparation. The engine retains its own transaction boundaries.
        async with session.lock:
            request.state.session = session
            response = await call_next(request)
    finally:
        await run_in_threadpool(lease.__exit__, None, None, None)

    ttl = sandbox.pool.ttl
    expires = int(sandbox.now().timestamp() + ttl)
    _set_cookie(request, response, _signed(sid, expires, secret), ttl)
    return response
