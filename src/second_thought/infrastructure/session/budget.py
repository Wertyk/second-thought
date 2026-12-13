"""Bind the engine's model calls to a visitor and the server's UTC spending day."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Lock
from typing import override

from second_thought.application.ports.models import BudgetGuard
from second_thought.infrastructure.sqlite.budget import SQLiteBudget


class SessionBudget(BudgetGuard):
    def __init__(
        self,
        ledger: SQLiteBudget,
        sid: str,
        now: Callable[[], datetime],
        *,
        judge_available: bool,
        public_demo: bool,
    ) -> None:
        self._ledger = ledger
        self.sid = sid
        self.judge_available = judge_available
        self._judge_required = public_demo or judge_available
        self.is_judge = False
        self._now = now
        self._lock = Lock()
        self._denied: tuple[date, Decimal] | None = None

    @override
    def reserve(self, session_id: str, estimated_usd: Decimal, *, now: datetime) -> str | None:
        if self._judge_required and not self.is_judge:
            return None
        now = self._now()
        reservation = self._ledger.reserve(self.sid, estimated_usd, now=now, uncapped=self.is_judge)
        if reservation is None:
            with self._lock:
                self._denied = (now.astimezone(UTC).date(), estimated_usd)
        return reservation

    @override
    def settle(self, reservation_id: str, actual_usd: Decimal) -> None:
        self._ledger.settle(reservation_id, actual_usd)

    @override
    def remaining(self, session_id: str, *, now: datetime) -> Decimal:
        return self._ledger.remaining(self.sid, now=self._now())

    def recorded_only(self) -> bool:
        return not self.is_judge if self._judge_required else self.paused()

    def paused(self) -> bool:
        if self._judge_required:
            return False
        now = self._now()
        remaining = self._ledger.remaining(self.sid, now=now)
        with self._lock:
            denied = self._denied
        return remaining <= 0 or (
            denied is not None and denied[0] == now.astimezone(UTC).date() and remaining < denied[1]
        )

    def daily_remaining(self) -> Decimal:
        return self._ledger.daily_remaining(now=self._now())
