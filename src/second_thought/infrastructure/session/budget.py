"""Bind the engine's model calls to a visitor and the server's UTC spending day."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Lock
from typing import override

from second_thought.application.ports.models import BudgetGuard
from second_thought.infrastructure.sqlite.budget import SQLiteBudget


class SessionBudget(BudgetGuard):
    def __init__(self, ledger: SQLiteBudget, sid: str, now: Callable[[], datetime]) -> None:
        self._ledger = ledger
        self._sid = sid
        self._now = now
        self._lock = Lock()
        self._denied: tuple[date, Decimal] | None = None

    @override
    def reserve(self, session_id: str, estimated_usd: Decimal, *, now: datetime) -> str | None:
        now = self._now()
        reservation = self._ledger.reserve(self._sid, estimated_usd, now=now)
        if reservation is None:
            with self._lock:
                self._denied = (now.astimezone(UTC).date(), estimated_usd)
        return reservation

    @override
    def settle(self, reservation_id: str, actual_usd: Decimal) -> None:
        self._ledger.settle(reservation_id, actual_usd)

    @override
    def remaining(self, session_id: str, *, now: datetime) -> Decimal:
        return self._ledger.remaining(self._sid, now=self._now())

    def paused(self) -> bool:
        now = self._now()
        remaining = self._ledger.remaining(self._sid, now=now)
        with self._lock:
            denied = self._denied
        return remaining <= 0 or (
            denied is not None and denied[0] == now.astimezone(UTC).date() and remaining < denied[1]
        )

    def daily_remaining(self) -> Decimal:
        return self._ledger.daily_remaining(now=self._now())
