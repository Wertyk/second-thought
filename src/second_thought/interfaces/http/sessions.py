"""Translate public HTTP cookies and request limits to sandbox leases."""

import hmac
import re
from collections.abc import Awaitable, Callable
from ipaddress import IPv4Address, ip_address

from fastapi import Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse

from second_thought.application import dto
from second_thought.bootstrap import SessionCapacity, SessionEnded, new_session_id
from second_thought.interfaces.http.deps import RATE_LIMIT_DETAIL, request_runtime

_COOKIE = "st_sid"
_SIGNED_SESSION = re.compile(r"([0-9a-f]{32})\.([0-9]{1,14})\.([0-9a-f]{64})")
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_ENDED = "Your previous demo session ended. Reload the page to start a new demo."
_NEW_DEMO = (
    "Your previous demo session ended. A new demo has started with the original sample data."
)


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
    sandbox = request_runtime(request).sandbox
    response.set_cookie(
        _COOKIE,
        value,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https"
        or (sandbox is not None and sandbox.settings.session_cookie_secure),
    )
    response.headers["Cache-Control"] = "no-store"


def _fly_ingress(request: Request) -> None:
    """Translate the Fly HTTP handler's headers on the public IPv4 listener."""
    sandbox = request_runtime(request).sandbox
    if sandbox is None or not sandbox.settings.fly_proxy_ingress or request.client is None:
        return
    # Fly's private network is IPv6-only. The entrypoint binds only IPv4 and disables
    # Uvicorn's generic proxy headers. Never derive visitor identity from X-Forwarded-For.
    peers = request.headers.getlist("fly-client-ip")
    try:
        peer = ip_address(request.client.host)
        if not isinstance(peer, IPv4Address) or peer.is_loopback or len(peers) != 1:
            return
        visitor = str(ip_address(peers[0]))
    except ValueError:
        return
    request.scope["client"] = (visitor, 0)
    protocols = request.headers.getlist("x-forwarded-proto")
    if protocols in (["http"], ["https"]):
        request.scope["scheme"] = protocols[0]


async def session_page(request: Request, content: bytes) -> HTMLResponse:
    runtime = request_runtime(request)
    sandbox = runtime.sandbox
    notice = "Synthetic data · Development fake engine" if runtime.engine_mode == "fake" else ""
    response = HTMLResponse(content, headers={"Cache-Control": "no-store"})
    if sandbox is not None:
        secret = await run_in_threadpool(lambda: sandbox.cookie_secret)
        now = sandbox.now().timestamp()
        cookie = request.cookies.get(_COOKIE, "")
        previous = _cookie_sid(cookie, now, secret)
        sid = await run_in_threadpool(sandbox.pool.page_identity, previous)
        if sid != previous:
            ttl = sandbox.pool.ttl
            _set_cookie(request, response, _signed(sid, int(now + ttl), secret), ttl)
            if cookie:
                notice = _NEW_DEMO
    if notice:
        banner = (
            '<p role="status" style="padding:.5rem 1rem;margin:0;text-align:center;'
            f'background:#fef3c7;color:#451a03">{notice}</p>'
        ).encode()
        if b"<body>" in content:
            content = content.replace(b"<body>", b"<body>" + banner, 1)
        else:
            content += banner
        response.body = content
        response.headers["Content-Length"] = str(len(content))
    return response


def _session_ended() -> JSONResponse:
    return JSONResponse(
        dto.ErrorResponse(detail=_ENDED).model_dump(),
        status_code=409,
        headers={"Cache-Control": "no-store"},
    )


async def public_session(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    path = str(request.scope["path"])
    root = request.scope.get("root_path", "")
    if root and path.startswith(f"{root}/"):
        path = path.removeprefix(root)
    sandbox = request_runtime(request).sandbox
    _fly_ingress(request)
    if sandbox is None or not (
        path.startswith("/api/") or path == "/.well-known/second-thought-signing-key"
    ):
        return await call_next(request)

    secret = await run_in_threadpool(lambda: sandbox.cookie_secret)
    now = sandbox.now().timestamp()
    cookie = request.cookies.get(_COOKIE, "")
    previous = _cookie_sid(cookie, now, secret)
    if cookie and previous is None:
        return _session_ended()
    sid = previous or new_session_id()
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

    lease = sandbox.pool.lease(sid, issued=previous is not None)
    try:
        session = await run_in_threadpool(lease.__enter__)
    except SessionEnded:
        return _session_ended()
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
