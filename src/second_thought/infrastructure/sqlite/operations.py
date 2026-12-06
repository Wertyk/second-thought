"""Persist encrypted action revisions and reliance receipts alongside the ledger."""

import json
from collections.abc import Sequence
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import KeyVault
from second_thought.application.ports.turns import ActionRevision
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.normalization import normalized_key
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.learning import SQLiteLearning
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger


class _ActionBody(dto.Contract):
    action: dto.Action
    values: dict[str, JsonValue]


class SQLiteOperations:
    def __init__(
        self, database: SQLiteDatabase, ledger: SQLiteLedger, vault: KeyVault, registry: Registry
    ) -> None:
        self._db = database
        self._ledger = ledger
        self._vault = vault
        self.learning = SQLiteLearning(database, registry)

    def actions(
        self, subject: str, agent: dto.Agent, *, valid_at: datetime, tx_at: datetime
    ) -> list[ActionRevision]:
        with self._db.connection() as connection:
            rows = connection.execute(
                """WITH revisions AS (
                    SELECT *, row_number() OVER (PARTITION BY action_id
                        ORDER BY observed_at DESC, recorded_at DESC, revision_id DESC) AS position
                    FROM action_revisions
                    WHERE subject_id = ? AND agent = ? AND observed_at <= ? AND recorded_at <= ?
                ) SELECT * FROM revisions WHERE position = 1 ORDER BY revision_id""",
                (subject, agent, to_millis(valid_at), to_millis(tx_at)),
            )
            result = []
            for row in rows:
                plaintext = self._vault.open(
                    subject,
                    row["dek_id"],
                    {"body_ct": row["body_ct"]},
                    table="action_revisions",
                    record_id=str(row["revision_id"]),
                )
                body = _ActionBody.model_validate_json(plaintext["body_ct"])
                result.append(ActionRevision(body.action, agent, body.values))
            return result

    def save_action(
        self, revision: ActionRevision, *, observed_at: datetime, recorded_at: datetime
    ) -> None:
        action = revision.action
        observed, recorded = to_millis(observed_at), to_millis(recorded_at)
        scheduled = to_millis(action.scheduled_at) if action.scheduled_at is not None else None
        executed = observed if action.state == dto.ActionState.EXECUTED else None
        with self._db.transaction(), self._db.connection() as connection:
            connection.execute(
                """INSERT INTO actions(action_id, subject_id, type, status, scheduled_for,
                executed_at)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(action_id) DO UPDATE SET
                    status = excluded.status, scheduled_for = excluded.scheduled_for,
                    executed_at = coalesce(actions.executed_at, excluded.executed_at)""",
                (action.id, action.subject, action.kind, action.state.lower(), scheduled, executed),
            )
            revision_id = connection.execute(
                "SELECT coalesce(max(revision_id), 0) + 1 FROM action_revisions"
            ).fetchone()[0]
            body = _ActionBody(action=action, values=revision.values)
            sealed = self._vault.seal(
                action.subject,
                str(revision_id),
                {"body_ct": body.model_dump_json().encode()},
                table="action_revisions",
            )
            connection.execute(
                """INSERT INTO action_revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    revision_id,
                    action.id,
                    revision.agent,
                    action.subject,
                    observed,
                    recorded,
                    sealed.ciphertexts["body_ct"],
                    sealed.dek_id,
                ),
            )
            connection.execute("DELETE FROM action_uses WHERE action_id = ?", (action.id,))
            for attr, value in revision.values.items():
                canonical = (
                    normalized_key(value, attribute=attr)
                    if isinstance(value, str)
                    else (
                        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    )
                )
                key = self._vault.value_key(action.subject, attr, canonical.encode())
                connection.execute(
                    """INSERT INTO action_uses(action_id, belief_id, value_key,
                    p_at_use, state_at_use)
                    SELECT ?, belief_id, value_key, p, state FROM beliefs
                    WHERE subject_id = ? AND attribute = ? AND value_key = ?""",
                    (action.id, action.subject, attr, key),
                )

    def save_receipt(
        self, receipt: dto.RelianceReceipt, turn_id: str, reply_id: str, beliefs: Sequence[str]
    ) -> None:
        with self._db.transaction(), self._db.connection() as connection:
            event = self._ledger.get(turn_id)
            if event is None or event.subject is None:
                raise ResourceNotFound("Turn is unavailable")
            sealed = self._vault.seal(
                event.subject,
                receipt.id,
                {"body_ct": receipt.model_dump_json().encode()},
                table="decisions",
            )
            connection.execute(
                """INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    receipt.id,
                    turn_id,
                    reply_id,
                    receipt.decision.kind,
                    sealed.ciphertexts["body_ct"],
                    sealed.dek_id,
                ),
            )
            connection.executemany(
                "INSERT INTO decision_uses VALUES (?, ?)",
                ((receipt.id, belief) for belief in dict.fromkeys(beliefs)),
            )

    def receipt(self, receipt_id: str) -> dto.RelianceReceipt:
        with self._db.connection() as connection:
            row = connection.execute(
                """SELECT d.*, e.subject_id FROM decisions d 
                JOIN events e ON e.event_id = d.turn_event_id
                JOIN deks k ON k.dek_id = d.dek_id WHERE d.decision_id = ?""",
                (receipt_id,),
            ).fetchone()
            if row is None:
                raise ResourceNotFound(f"Unknown receipt {receipt_id}")
            plaintext = self._vault.open(
                row["subject_id"],
                row["dek_id"],
                {"body_ct": row["body_ct"]},
                table="decisions",
                record_id=receipt_id,
            )
            return dto.RelianceReceipt.model_validate_json(plaintext["body_ct"])

    def announced_area(self, event_id: str) -> str | None:
        event = self._ledger.get(event_id)
        if event is None or event.request is None:
            return None
        announcement = event.request.meta.get("announced_change")
        area = announcement.get("area") if isinstance(announcement, dict) else None
        return area if isinstance(area, str) else None

    def order(self, subject: str, order_id: str, now: datetime) -> tuple[datetime, str] | None:
        for event in reversed(self._ledger.subject_events(subject, now)):
            if event.request is None or event.observed_at > now or event.source.channel != "orders":
                continue
            order = event.request.meta.get("order")
            if isinstance(order, dict) and order.get("id") == order_id:
                policy = order.get("policy")
                if isinstance(policy, str):
                    return event.observed_at, policy
        return None

    def calibration(self, now: datetime) -> dto.CalibrationResponse:
        return self.learning.calibration(now)


def action_id(event_id: str, agent: dto.Agent, kind: str) -> str:
    return uuid5(NAMESPACE_URL, f"{event_id}/{agent}/{kind}").hex
