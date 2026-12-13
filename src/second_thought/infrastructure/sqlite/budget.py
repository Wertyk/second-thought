"""A transactional ledger for cloud spend and per-session call caps."""

from datetime import UTC, datetime
from decimal import Decimal
from sqlite3 import Connection
from typing import override
from uuid import uuid4

from second_thought.application.ports.models import BudgetGuard
from second_thought.infrastructure.sqlite.database import SQLiteDatabase


class SQLiteBudget(BudgetGuard):
    def __init__(
        self,
        database: SQLiteDatabase,
        *,
        daily_usd: Decimal,
        session_calls: int,
        session_usd: Decimal | None = None,
    ) -> None:
        self._db = database
        self._daily_usd = daily_usd
        self._session_calls = session_calls
        self._session_usd = session_usd

    @override
    def reserve(
        self, session_id: str, estimated_usd: Decimal, *, now: datetime, uncapped: bool = False
    ) -> str | None:
        _check_cost(estimated_usd)
        with self._db.transaction(), self._db.connection() as conn:
            day = now.astimezone(UTC).date().isoformat()
            if not uncapped:
                remaining = self._remaining(conn, session_id, day)
                if remaining <= 0 or estimated_usd > remaining:
                    return None
            reservation = uuid4().hex
            conn.execute(
                "INSERT INTO budget_ledger VALUES (?, ?, ?, ?, NULL)",
                (reservation, session_id, day, str(estimated_usd)),
            )
            return reservation

    @override
    def settle(self, reservation_id: str, actual_usd: Decimal) -> None:
        _check_cost(actual_usd)
        with self._db.connection() as conn:
            conn.execute(
                "UPDATE budget_ledger SET actual_usd = ? "
                "WHERE reservation_id = ? AND actual_usd IS NULL",
                (str(actual_usd), reservation_id),
            )

    @override
    def remaining(self, session_id: str, *, now: datetime) -> Decimal:
        with self._db.snapshot() as conn:
            return self._remaining(conn, session_id, now.astimezone(UTC).date().isoformat())

    def daily_remaining(self, *, now: datetime) -> Decimal:
        with self._db.connection() as conn:
            return self._daily_remaining(conn, now.astimezone(UTC).date().isoformat())

    def _remaining(self, conn: Connection, session_id: str, day: str) -> Decimal:
        costs = conn.execute(
            "SELECT coalesce(actual_usd, reserved_usd) FROM budget_ledger WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        if len(costs) >= self._session_calls:
            return Decimal(0)
        daily = self._daily_remaining(conn, day)
        if self._session_usd is None:
            return daily
        session = self._session_usd - sum(Decimal(row[0]) for row in costs)
        return max(Decimal(0), min(daily, session))

    def _daily_remaining(self, conn: Connection, day: str) -> Decimal:
        reserved = conn.execute(
            "SELECT coalesce(actual_usd, reserved_usd) FROM budget_ledger WHERE utc_day = ?",
            (day,),
        )
        return max(Decimal(0), self._daily_usd - sum(Decimal(row[0]) for row in reserved))


def _check_cost(cost: Decimal) -> None:
    if not cost.is_finite() or cost < 0:
        raise ValueError("Invalid budget cost")
