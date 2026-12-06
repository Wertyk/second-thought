"""Own the lifetime of each visitor's sandbox and coordinate concurrent requests."""

import re
from asyncio import Lock as RequestLock
from collections import OrderedDict, deque
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from errno import EACCES, EAGAIN
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from secrets import token_hex
from shutil import rmtree
from tempfile import mkdtemp
from threading import RLock
from typing import BinaryIO

from second_thought.application.use_cases.engine import Engine
from second_thought.infrastructure.config import Settings

_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class SessionCapacity(Exception):
    """All sandbox slots are currently in use."""


class SessionEnded(Exception):
    """A signed visitor identity no longer has a sandbox."""


@dataclass(slots=True)
class Session:
    id: str
    path: Path
    engine: Engine
    last_used: float
    lock: RequestLock = field(default_factory=RequestLock)
    requests: int = 0


class SessionPool:
    def __init__(
        self,
        settings: Settings,
        prepare: Callable[[Path], None],
        create: Callable[[Path, Path, str], Engine],
        now: Callable[[], float],
    ) -> None:
        self.ttl = settings.session_ttl_minutes * 60
        self._cap = settings.session_cap
        self._root = settings.data_dir / "sandboxes"
        self._prepare = prepare
        self._create = create
        self._now = now
        self._lock = RLock()
        self._startup_lock = RLock()
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._pending: OrderedDict[str, float] = OrderedDict()
        self._directory: Path | None = None
        self._owner: BinaryIO | None = None
        self._closed = False

    def start(self) -> None:
        with self._startup_lock:
            if self._closed:
                raise RuntimeError("The session pool is closed")
            if self._directory is None:
                self._start()

    @property
    def template_path(self) -> Path:
        with self._startup_lock:
            self.start()
            assert self._directory is not None  # noqa: S101
            return self._directory / "template" / "ledger.st.db"

    def _start(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        # Coordinate startup and crash cleanup without touching another runtime's open files.
        with (self._root / ".startup.lock").open("a+b") as startup:
            flock(startup, LOCK_EX)
            for directory in self._root.glob("runtime-*"):
                _remove_abandoned(directory)
            directory = Path(mkdtemp(prefix="runtime-", dir=self._root))
            owner = (directory / ".owner").open("a+b")
            flock(owner, LOCK_EX)
        try:
            self._prepare(directory / "template" / "ledger.st.db")
        except BaseException:
            owner.close()
            rmtree(directory)
            raise
        self._directory, self._owner = directory, owner

    def _new_pair(self, sid: str) -> tuple[Path, Engine]:
        assert self._directory is not None  # noqa: S101
        template = self._directory / "template" / "ledger.st.db"
        directory = Path(mkdtemp(prefix=f"session-{sid}-", dir=self._directory))
        path = directory / "ledger.st.db"
        try:
            return path, self._create(template, path, sid)
        except BaseException:
            rmtree(directory)
            raise

    def page_identity(self, sid: str | None) -> str:
        """Reserve an identity for a page's concurrent API requests without opening a DB."""
        with self._lock:
            now = self._now()
            if sid is not None:
                session = self._sessions.get(sid)
                if session is not None and (session.requests or session.last_used > now - self.ttl):
                    return sid
                if self._pending.get(sid, 0) > now:
                    return sid
            while len(self._pending) >= self._cap:
                self._pending.popitem(last=False)
            sid = new_session_id()
            self._pending[sid] = now + self.ttl
            return sid

    def _get(self, sid: str, *, issued: bool = False) -> Session:
        if _SESSION_ID.fullmatch(sid) is None:
            raise ValueError("Invalid session ID")
        with self._lock:
            now = self._now()
            self.reap()
            if (session := self._sessions.get(sid)) is None:
                if issued and sid not in self._pending:
                    raise SessionEnded
                if len(self._sessions) >= self._cap:
                    oldest = next((s for s in self._sessions.values() if s.requests == 0), None)
                    if oldest is None:
                        raise SessionCapacity
                    self._drop(oldest)
                path, engine = self._new_pair(sid)
                self._pending.pop(sid, None)
                session = self._sessions[sid] = Session(sid, path, engine, now)
            self._touch(session)
            return session

    def _touch(self, session: Session) -> None:
        session.last_used = self._now()
        self._sessions.move_to_end(session.id)

    @contextmanager
    def lease(self, sid: str, *, issued: bool = False) -> Generator[Session]:
        self.start()
        with self._lock:
            session = self._get(sid, issued=issued)
            session.requests += 1
        try:
            yield session
        finally:
            with self._lock:
                session.requests -= 1
                self._touch(session)

    def engine_for_session(self, sid: str) -> Engine:
        self.start()
        return self._get(sid).engine

    def reset(self, session: Session) -> Engine:
        # The request holds the session lock. Publish the new pair only after both files are ready.
        path, engine = self._new_pair(session.id)
        old = session.path
        session.path, session.engine = path, engine
        with suppress(FileNotFoundError):
            rmtree(old.parent)
        return engine

    def _drop(self, session: Session) -> None:
        # SQLite connections are scoped to operations and have closed before the last lease ends.
        with suppress(FileNotFoundError):
            rmtree(session.path.parent)
        del self._sessions[session.id]

    def reap(self) -> None:
        with self._lock:
            cutoff = self._now() - self.ttl
            while self._pending and next(iter(self._pending.values())) <= cutoff + self.ttl:
                self._pending.popitem(last=False)
            for session in list(self._sessions.values()):
                if session.requests == 0 and session.last_used <= cutoff:
                    self._drop(session)

    @property
    def active_count(self) -> int:
        with self._lock:
            self.reap()
            return len(self._sessions)

    def close(self) -> None:
        with self._startup_lock, self._lock:
            self._closed = True
            self._sessions.clear()
            self._pending.clear()
            if self._directory is not None:
                rmtree(self._directory)
                self._directory = None
            if self._owner is not None:
                self._owner.close()
                self._owner = None


def new_session_id() -> str:
    return token_hex(16)


def _remove_abandoned(directory: Path) -> None:
    with suppress(FileNotFoundError), (directory / ".owner").open("a+b") as owner:
        try:
            flock(owner, LOCK_EX | LOCK_NB)
        except OSError as error:
            if error.errno in (EACCES, EAGAIN):
                return
            raise
        rmtree(directory)


class RateLimits:
    """Sliding request windows shared by all sessions on the worker."""

    def __init__(self, settings: Settings) -> None:
        self._window = settings.rate_window_seconds
        self._limits = {
            True: (settings.chat_rate_per_session, settings.chat_rate_per_ip),
            False: (settings.write_rate_per_session, settings.write_rate_per_ip),
        }
        self._hits: dict[tuple[bool, str, str], deque[float]] = {}
        self._lock = RLock()

    def allow(self, sid: str, ip: str, *, chat: bool, now: float, cost: int = 1) -> bool:
        with self._lock:
            keys = ((chat, "session", sid), (chat, "ip", ip))
            windows = [self._hits.get(key, deque()) for key in keys]
            for window in windows:
                self._prune(window, now)
            if any(
                len(window) + cost > limit
                for window, limit in zip(windows, self._limits[chat], strict=True)
            ):
                return False
            for key, window in zip(keys, windows, strict=True):
                window.extend([now] * cost)
                self._hits[key] = window
            return True

    def reap(self, now: float) -> None:
        with self._lock:
            for key, window in list(self._hits.items()):
                self._prune(window, now)
                if not window:
                    del self._hits[key]

    def _prune(self, window: deque[float], now: float) -> None:
        while window and window[0] <= now - self._window:
            window.popleft()
