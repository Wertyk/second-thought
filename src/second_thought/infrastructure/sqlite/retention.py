"""Registry-backed capture deadlines and SQLite expiry selectors."""

from datetime import datetime
from pathlib import Path
from sqlite3 import Connection, Row
from typing import cast

from pydantic import PositiveInt, TypeAdapter

from second_thought.application import dto
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.registry._yaml import check_version, read_yaml, validate
from second_thought.infrastructure.sqlite.database import to_millis

_DAY_MS = 86_400_000


def load_purpose_retention(path: Path) -> dict[dto.Purpose, int]:
    document = validate(path, TypeAdapter(dict[str, object]), read_yaml(path))
    check_version(path, document.get("version"))
    return validate(
        path,
        TypeAdapter(dict[dto.Purpose, PositiveInt]),
        document.get("retention_days"),
        "retention_days",
    )


class RetentionPolicy:
    def __init__(
        self, registry: Registry, purpose_days: dict[dto.Purpose, int] | None = None
    ) -> None:
        self._attributes = {
            attr: spec.retention_days
            for attr, spec in registry.attributes.items()
            if spec.retention_days is not None
        }
        self._purposes = purpose_days or {}

    def due(self, conn: Connection, now: datetime) -> list[tuple[str, str]]:
        targets = {
            (row[0], attr)
            for attr, days in self._attributes.items()
            for row in conn.execute(
                """SELECT DISTINCT c.subject_id FROM claims c JOIN deks d USING (dek_id)
                WHERE attribute = ? AND recorded_at <= ?""",
                (attr, to_millis(now) - days * _DAY_MS),
            )
        }
        targets.update(
            (row["subject_id"], f"purpose:{purpose}")
            for purpose, days in self._purposes.items()
            for row in self._purpose_captures(conn, purpose, to_millis(now) - days * _DAY_MS)
        )
        return sorted(targets)

    @staticmethod
    def _purpose_captures(
        conn: Connection, purpose: dto.Purpose, cutoff: int, subject: str | None = None
    ) -> list[Row]:
        # Redacted anchors retain the original capture purpose and time.
        rows = conn.execute(
            """SELECT e.event_id, e.subject_id, e.status FROM events e
            WHERE e.subject_id IS NOT NULL AND (? IS NULL OR e.subject_id = ?)
            AND e.recorded_at <= ? AND ? IN (SELECT value FROM json_each(e.capture_purposes))
            AND (e.status <> 'shredded' OR EXISTS (
                SELECT 1 FROM claims c JOIN deks d USING (dek_id) WHERE c.event_id = e.event_id
            ))""",
            (subject, subject, cutoff, purpose),
        ).fetchall()
        return cast("list[Row]", rows)

    def select(
        self,
        conn: Connection,
        subject: str,
        target: str,
        now: datetime,
        claims: dict[str, Row],
    ) -> tuple[set[str], set[str], set[str]]:
        if target.startswith("purpose:"):
            purpose = target.removeprefix("purpose:")
            if purpose not in dto.Purpose:
                return set(), set(), set()
            capture_purpose = dto.Purpose(purpose)
            days = self._purposes.get(capture_purpose)
            if days is None:
                return set(), set(), set()
            cutoff = to_millis(now) - days * _DAY_MS
            captures = self._purpose_captures(conn, capture_purpose, cutoff, subject)
            direct = {str(row["event_id"]) for row in captures if row["status"] != "shredded"}
            captured_ids = {row["event_id"] for row in captures}
            keys = {key for key, row in claims.items() if row["event_id"] in captured_ids}
        else:
            days = self._attributes.get(target)
            if days is None:
                return set(), set(), set()
            cutoff = to_millis(now) - days * _DAY_MS
            keys = {
                key
                for key, row in claims.items()
                if row["attribute"] == target and row["recorded_at"] <= cutoff
            }
            direct = {str(claims[key]["event_id"]) for key in keys}
        return direct, keys, {str(claims[key]["attribute"]) for key in keys}
