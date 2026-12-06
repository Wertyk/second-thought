"""Read phrasing protections and project vetted implicit verdicts through S3."""

from collections.abc import Sequence
from uuid import NAMESPACE_URL, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.models import ProtectedValue
from second_thought.application.ports.storage import ImplicitConflict, LedgerEvent
from second_thought.infrastructure.sqlite.beliefs import SQLiteBeliefs
from second_thought.infrastructure.sqlite.cascade import SQLiteCascade
from second_thought.infrastructure.sqlite.database import to_millis
from second_thought.infrastructure.sqlite.privacy_policy import SQLitePrivacyPolicy, value_key


class ModelEvidence(SQLiteCascade):
    def __init__(self, privacy: SQLitePrivacyPolicy) -> None:
        super().__init__(privacy.db, privacy.ledger, privacy.operations, privacy.registry)
        self._privacy = privacy

    def permits(self, subject: str, attribute: str, value: JsonValue, purpose: dto.Purpose) -> bool:
        return self._privacy.permits(subject, attribute, value, purpose)

    def protected(self, subject: str, purpose: dto.Purpose) -> tuple[ProtectedValue, ...]:
        return tuple(
            ProtectedValue(attribute, digest)
            for attribute, digest in sorted(self._privacy.protected_digests(subject, purpose))
        )

    def owns_default_slot(self, belief: dto.Belief) -> bool:
        scope = self._registry.attributes[belief.attribute].scope_kinds[0]
        with self._db.connection() as conn:
            return any(
                SQLiteBeliefs.identity_for_claim(row) == belief.id
                for row in conn.execute(
                    """SELECT subject_id, attribute, scope_kind, scope_ref, value_key
                    FROM claims WHERE subject_id = ? AND attribute = ?
                    AND scope_kind = ? AND scope_ref IS NULL AND status = 'active'""",
                    (belief.subject, belief.attribute, scope),
                )
            )

    def apply_implicit(self, event: LedgerEvent, conflicts: Sequence[ImplicitConflict]) -> None:
        subject = event.subject
        if subject is None:
            return
        marked = set()
        with self._db.connection() as conn:
            for conflict in conflicts:
                target = conflict.target
                target_key = value_key(
                    self._privacy.vault, self._registry, subject, target.attribute, target.value
                )
                cause = conflict.cause_claim_id or event.id
                key = uuid5(NAMESPACE_URL, f"{cause}/{target.id}/implicit").hex
                reason = f"New evidence may invalidate {target.attribute}"
                spec = self._registry.attributes[target.attribute]
                inserted = conn.execute(
                    """INSERT INTO invalidations (invalidation_id, subject_id, attribute,
                    scope_kind, value_key, reason, cause_claim_id, cause_event_id,
                    cause_observed_at, origin, judgment_hash, depth,
                    recorded_at) SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, 'implicit', ?, 1, ?
                    WHERE EXISTS (SELECT 1 FROM claims WHERE subject_id = ? AND attribute = ?
                        AND scope_kind = ? AND scope_ref IS NULL
                        AND value_key = ? AND observed_at <= ?) ON CONFLICT DO NOTHING""",
                    (
                        key,
                        subject,
                        target.attribute,
                        spec.scope_kinds[0],
                        target_key,
                        reason,
                        conflict.cause_claim_id,
                        event.id,
                        to_millis(event.observed_at),
                        conflict.judgment_hash,
                        to_millis(event.recorded_at),
                        subject,
                        target.attribute,
                        spec.scope_kinds[0],
                        target_key,
                        to_millis(event.observed_at),
                    ),
                ).rowcount
                if not inserted:
                    continue
                marked.add(target.attribute)
                if conflict.contradicted and conflict.cause_claim_id is not None:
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
                                target_key,
                            )
                            for root in target.roots
                            if root.observed_at <= event.observed_at
                        ),
                    )
        if marked:
            self._mark_actions(subject, event, marked, f"New evidence in {event.id}")
