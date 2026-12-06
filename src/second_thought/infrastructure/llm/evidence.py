"""Read phrasing protections and project vetted implicit verdicts through S3."""

import json
from collections.abc import Sequence
from datetime import datetime
from sqlite3 import Row
from uuid import NAMESPACE_URL, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.models import ProtectedValue
from second_thought.application.ports.storage import ImplicitConflict, KeyVault, LedgerEvent
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.normalization import normalized_key
from second_thought.infrastructure.sqlite.cascade import SQLiteCascade
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger
from second_thought.infrastructure.sqlite.operations import SQLiteOperations


class ModelEvidence(SQLiteCascade):
    def __init__(
        self,
        database: SQLiteDatabase,
        ledger: SQLiteLedger,
        operations: SQLiteOperations,
        registry: Registry,
        vault: KeyVault,
    ) -> None:
        super().__init__(database, ledger, operations, registry)
        self._vault = vault

    def _value_key(self, subject: str, attribute: str, value: JsonValue) -> bytes:
        normalized = (
            normalized_key(value, attribute=attribute)
            if isinstance(value, str)
            else json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        )
        return self._vault.value_key(subject, attribute, normalized.encode())

    def permits(
        self, subject: str, attribute: str, value: JsonValue, purpose: dto.Purpose, now: datetime
    ) -> bool:
        return ProtectedValue(
            attribute, self._value_key(subject, attribute, value)
        ) not in self.protected(subject, purpose, now)

    def protected(
        self, subject: str, purpose: dto.Purpose, now: datetime
    ) -> tuple[ProtectedValue, ...]:
        timestamp = to_millis(now)
        with self._db.connection() as conn:
            marks = conn.execute(
                "SELECT attribute, category, scope, value_hmac FROM tombstones "
                "WHERE subject_id = ?",
                (subject,),
            ).fetchall()
            categories = [
                row[0]
                for row in conn.execute(
                    """SELECT category FROM restrictions WHERE subject_id = ? AND purpose = ?
                AND recorded_at <= ? AND (lifted_at IS NULL OR lifted_at > ?)""",
                    (subject, purpose, timestamp, timestamp),
                )
            ]
            hashes = {
                ProtectedValue(attribute, mark["value_hmac"])
                for mark in marks
                if mark["value_hmac"] is not None
                for attribute, spec in self._registry.attributes.items()
                if _matches(attribute, spec.category, mark)
            }
            for row in conn.execute(
                "SELECT DISTINCT attribute, value_key FROM claims WHERE subject_id = ?", (subject,)
            ):
                attribute = row["attribute"]
                spec = self._registry.attributes.get(attribute)
                if spec is not None and (
                    purpose not in spec.allowed_purposes
                    or any(_category(spec.category, target) for target in categories)
                    or any(
                        mark["value_hmac"] is None and _matches(attribute, spec.category, mark)
                        for mark in marks
                    )
                ):
                    hashes.add(ProtectedValue(attribute, row["value_key"]))
        return tuple(sorted(hashes, key=lambda value: (value.attribute, value.digest)))

    def apply_implicit(self, event: LedgerEvent, conflicts: Sequence[ImplicitConflict]) -> None:
        subject = event.subject
        if subject is None:
            return
        marked = set()
        with self._db.connection() as conn:
            for conflict in conflicts:
                target = conflict.target
                value_key = self._value_key(subject, target.attribute, target.value)
                key = uuid5(NAMESPACE_URL, f"{conflict.cause_claim_id}/{target.id}/implicit").hex
                reason = f"New evidence may invalidate {target.attribute}"
                spec = self._registry.attributes[target.attribute]
                inserted = conn.execute(
                    """INSERT INTO invalidations (invalidation_id, subject_id, attribute,
                    scope_kind, value_key, reason, cause_claim_id, cause_observed_at, origin,
                    judgment_hash, depth,
                    recorded_at) SELECT ?, ?, ?, ?, ?, ?, ?, ?, 'implicit', ?, 1, ?
                    WHERE EXISTS (SELECT 1 FROM claims WHERE subject_id = ? AND attribute = ?
                        AND value_key = ? AND observed_at <= ?) ON CONFLICT DO NOTHING""",
                    (
                        key,
                        subject,
                        target.attribute,
                        spec.scope_kinds[0],
                        value_key,
                        reason,
                        conflict.cause_claim_id,
                        to_millis(event.observed_at),
                        conflict.judgment_hash,
                        to_millis(event.recorded_at),
                        subject,
                        target.attribute,
                        value_key,
                        to_millis(event.observed_at),
                    ),
                ).rowcount
                if not inserted:
                    continue
                marked.add(target.attribute)
                if conflict.contradicted:
                    conn.executemany(
                        """INSERT OR IGNORE INTO graph_edges(src, rel, dst, origin)
                        SELECT ?, 'contradicts', claim_id, 'implicit' FROM claims
                        WHERE event_id = ? AND subject_id = ? AND attribute = ?
                        AND value_key = ?""",
                        (
                            (
                                conflict.cause_claim_id,
                                root.event_id,
                                subject,
                                target.attribute,
                                value_key,
                            )
                            for root in target.roots
                            if root.observed_at <= event.observed_at
                        ),
                    )
        if marked:
            self._mark_actions(subject, event, marked, f"New evidence in {event.id}")


def _category(category: str, target: str) -> bool:
    return category == target or category.startswith(f"{target}.")


def _matches(attribute: str, category: str, mark: Row) -> bool:
    return bool(
        mark["scope"] == "subject"
        or mark["attribute"] == attribute
        or (
            mark["attribute"] is None
            and mark["category"] is not None
            and _category(category, mark["category"])
        )
    )
