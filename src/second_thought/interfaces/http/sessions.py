"""Translate public HTTP cookies and request limits to sandbox leases."""

import hmac
import re
from collections.abc import Awaitable, Callable
from functools import partial
from ipaddress import IPv4Address, ip_address

from fastapi import Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse

from second_thought.application import dto
from second_thought.bootstrap import SessionAdmission, SessionCapacity, SessionEnded, new_session_id
from second_thought.interfaces.http.deps import RATE_LIMIT_DETAIL, request_runtime

_COOKIE = "st_sid"
_SIGNED_SESSION = re.compile(r"([0-9a-f]{32})\.([0-9]{1,14})\.([0-9a-f]{64})")
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_DEPLOYMENT_READS = {"/.well-known/second-thought-signing-key", "/api/eval/results"}
_OPTIONAL_SESSION = {"/api/meta", "/api/calibration"}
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
        banner = f'<p role="status" class="session-notice">{notice}</p>'.encode()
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


def _retry(status: int, detail: str, seconds: int) -> JSONResponse:
    return JSONResponse(
        dto.ErrorResponse(detail=detail).model_dump(),
        status_code=status,
        headers={"Retry-After": str(seconds), "Cache-Control": "no-store"},
    )


def _session_problem(
    error: SessionEnded | SessionAdmission | SessionCapacity, rate_window: int
) -> JSONResponse:
    if isinstance(error, SessionEnded):
        return _session_ended()
    if isinstance(error, SessionAdmission):
        return _retry(429, RATE_LIMIT_DETAIL, rate_window)
    return _retry(503, "All visitor sandboxes are busy. Try again shortly.", 5)


async def public_session(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    path = str(request.scope["path"])
    root = request.scope.get("root_path", "")
    if root and path.startswith(f"{root}/"):
        path = path.removeprefix(root)
    sandbox = request_runtime(request).sandbox
    _fly_ingress(request)
    path = path.rstrip("/")
    if sandbox is None or path in _DEPLOYMENT_READS or not path.startswith("/api/"):
        return await call_next(request)

    secret = await run_in_threadpool(lambda: sandbox.cookie_secret)
    now = sandbox.now().timestamp()
    cookie = request.cookies.get(_COOKIE, "")
    previous = _cookie_sid(cookie, now, secret)
    if cookie and previous is None:
        return _session_ended()
    sid = previous or new_session_id()
    ip = request.client.host if request.client else "unknown"
    if request.method not in _SAFE and not sandbox.rates.allow(
        sid, ip, chat=path == "/api/chat/turn", now=now
    ):
        return _retry(429, RATE_LIMIT_DETAIL, sandbox.settings.rate_window_seconds)

    lease = sandbox.pool.lease(
        sid,
        issued=previous is not None,
        create=path not in _OPTIONAL_SESSION,
        admit=partial(sandbox.rates.admit, ip, now=now),
    )
    try:
        session = await run_in_threadpool(lease.__enter__)
    except (SessionEnded, SessionAdmission, SessionCapacity) as error:
        return _session_problem(error, sandbox.settings.rate_window_seconds)
    try:
        if session is None:
            response = await call_next(request)
        else:
            # Keep reads outside a reset and serialize the full write, including model preparation.
            async with session.lock:
                request.state.session = session
                response = await call_next(request)
    finally:
        await run_in_threadpool(lease.__exit__, None, None, None)

    if session is None:
        if previous is not None or path != "/api/meta" or request.method != "GET":
            # The payload is visitor-dependent once a sandbox is established.
            response.headers["Cache-Control"] = "no-store"
            return response
        # Keep the metadata-first API workflow usable with a pending, database-free identity.
        sid = await run_in_threadpool(sandbox.pool.page_identity, None)

    ttl = sandbox.pool.ttl
    expires = int(sandbox.now().timestamp() + ttl)
    _set_cookie(request, response, _signed(sid, expires, secret), ttl)
    return response
