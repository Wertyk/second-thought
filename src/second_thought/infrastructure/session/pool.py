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
from threading import Condition, RLock
from typing import BinaryIO

from second_thought.application.use_cases.engine import Engine
from second_thought.infrastructure.config import Settings
from second_thought.infrastructure.session.budget import SessionBudget

_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class SessionCapacity(Exception):
    """All sandbox slots are currently in use."""


class SessionAdmission(Exception):
    """The visitor IP has reached its sandbox creation budget."""


class SessionEnded(Exception):
    """A signed visitor identity no longer has a sandbox."""


@dataclass(slots=True)
class Session:
    id: str
    budget: SessionBudget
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
        create: Callable[[Path, Path, SessionBudget], Engine],
        create_budget: Callable[[str], SessionBudget],
        now: Callable[[], float],
    ) -> None:
        self.ttl = settings.session_ttl_minutes * 60
        self._cap = settings.session_cap
        self._recent = settings.session_recent_seconds
        self._root = settings.data_dir / "sandboxes"
        self._prepare = prepare
        self._create = create
        self._create_budget = create_budget
        self._now = now
        self._lock = RLock()
        self._changed = Condition(self._lock)
        self._starting: dict[str, str | None] = {}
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

    def _new_pair(self, budget: SessionBudget) -> tuple[Path, Engine]:
        assert self._directory is not None  # noqa: S101
        template = self._directory / "template" / "ledger.st.db"
        directory = Path(mkdtemp(prefix=f"session-{budget.sid}-", dir=self._directory))
        path = directory / "ledger.st.db"
        try:
            return path, self._create(template, path, budget)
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
                if sid in self._starting or self._pending.get(sid, 0) > now:
                    return sid
            while len(self._pending) >= self._cap:
                self._pending.popitem(last=False)
            sid = new_session_id()
            self._pending[sid] = now + self.ttl
            return sid

    def _reserve(self, sid: str, now: float, admit: Callable[[], bool] | None) -> str | None:
        oldest = None
        evictions = self._starting.values()
        if len(self._sessions) + sum(candidate is None for candidate in evictions) >= self._cap:
            oldest = next(
                (
                    session.id
                    for session in self._sessions.values()
                    if not session.requests
                    and session.last_used <= now - self._recent
                    and session.id not in evictions
                ),
                None,
            )
            if oldest is None:
                raise SessionCapacity
        if admit is not None and not admit():
            raise SessionAdmission
        self._starting[sid] = oldest
        return oldest

    def _acquire(
        self, sid: str, *, issued: bool, create: bool, admit: Callable[[], bool] | None
    ) -> Session | None:
        if _SESSION_ID.fullmatch(sid) is None:
            raise ValueError("Invalid session ID")
        with self._changed:
            # A reserved visitor can resume as soon as a failed replacement releases its slot.
            self._changed.wait_for(
                lambda: (
                    self._closed
                    or (sid not in self._starting and sid not in self._starting.values())
                )
            )
            if self._closed:
                raise RuntimeError("The session pool is closed")
            self.reap()
            if (session := self._sessions.get(sid)) is not None:
                session.requests += 1
                self._touch(session)
                return session
            if issued and sid not in self._pending:
                raise SessionEnded
            if not create:
                return None
            oldest = self._reserve(sid, self._now(), admit)
        try:
            self.start()
            budget = self._create_budget(sid)
            path, engine = self._new_pair(budget)
        except BaseException:
            with self._changed:
                del self._starting[sid]
                self._changed.notify_all()
            raise
        with self._changed:
            del self._starting[sid]
            self._changed.notify_all()
            try:
                if oldest is not None:
                    self._drop(self._sessions[oldest])
            except OSError:
                rmtree(path.parent, ignore_errors=True)
                raise
            self._pending.pop(sid, None)
            session = self._sessions[sid] = Session(
                sid, budget, path, engine, self._now(), requests=1
            )
            return session

    def _touch(self, session: Session) -> None:
        session.last_used = self._now()
        self._sessions.move_to_end(session.id)

    @contextmanager
    def lease(
        self,
        sid: str,
        *,
        issued: bool = False,
        create: bool = True,
        admit: Callable[[], bool] | None = None,
    ) -> Generator[Session | None]:
        session = self._acquire(sid, issued=issued, create=create, admit=admit)
        try:
            yield session
        finally:
            if session is not None:
                with self._changed:
                    session.requests -= 1
                    self._touch(session)
                    if self._closed:
                        self._changed.notify_all()

    def engine_for_session(self, sid: str) -> Engine:
        with self.lease(sid) as session:
            assert session is not None  # noqa: S101
            return session.engine

    def reset(self, session: Session) -> Engine:
        # The request holds the session lock. Publish the new pair only after both files are ready.
        path, engine = self._new_pair(session.budget)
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
                if (
                    session.requests == 0
                    and session.last_used <= cutoff
                    and session.id not in self._starting.values()
                ):
                    self._drop(session)

    @property
    def active_count(self) -> int:
        with self._lock:
            self.reap()
            return len(self._sessions)

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()
            self._changed.wait_for(
                lambda: not self._starting and not any(s.requests for s in self._sessions.values())
            )
            self._sessions.clear()
            self._pending.clear()
        with self._startup_lock:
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
        self._admission = settings.session_admission_per_ip
        self._hits: dict[tuple[str, str, str], deque[float]] = {}
        self._lock = RLock()

    def allow(self, sid: str, ip: str, *, chat: bool, now: float, cost: int = 1) -> bool:
        kind = "chat" if chat else "write"
        return self._allow(
            ((kind, "session", sid), (kind, "ip", ip)), self._limits[chat], now=now, cost=cost
        )

    def admit(self, ip: str, *, now: float) -> bool:
        return self._allow((("admission", "ip", ip),), (self._admission,), now=now, cost=1)

    def _allow(
        self,
        keys: tuple[tuple[str, str, str], ...],
        limits: tuple[int, ...],
        *,
        now: float,
        cost: int,
    ) -> bool:
        with self._lock:
            windows = [self._hits.get(key, deque()) for key in keys]
            for window in windows:
                self._prune(window, now)
            if any(
                len(window) + cost > limit for window, limit in zip(windows, limits, strict=True)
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
