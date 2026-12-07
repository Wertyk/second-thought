"""Persist encrypted action revisions and reliance receipts alongside the ledger."""

import json
from collections.abc import Sequence
from datetime import datetime
from sqlite3 import Row
from uuid import NAMESPACE_URL, uuid5

from pydantic import JsonValue

from second_thought.application import dto
from second_thought.application.ports.storage import Clock, KeyVault, LedgerEvent
from second_thought.application.ports.turns import ActionRevision
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.forget_plan import in_category
from second_thought.domain.services.normalization import normalized_key
from second_thought.infrastructure.sqlite.database import SQLiteDatabase, to_millis
from second_thought.infrastructure.sqlite.learning import SQLiteLearning
from second_thought.infrastructure.sqlite.ledger import SQLiteLedger, purpose_consent_allows

TERMINAL_ACTIONS = {dto.ActionState.EXECUTED, dto.ActionState.CANCELLED}


class _ActionBody(dto.Contract):
    action: dto.Action
    values: dict[str, JsonValue]


class SQLiteOperations:
    def __init__(  # noqa: PLR0913
        self,
        database: SQLiteDatabase,
        ledger: SQLiteLedger,
        vault: KeyVault,
        registry: Registry,
        clock: Clock,
        *,
        receipt_source: SQLiteOperations | None = None,
    ) -> None:
        self._db = database
        self._ledger = ledger
        self._vault = vault
        self._registry = registry
        self._clock = clock
        self._receipt_source = receipt_source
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
            return [self._action_body(row) for row in rows]

    def _action_body(self, row: Row) -> ActionRevision:
        plaintext = self._vault.open(
            row["subject_id"],
            row["dek_id"],
            {"body_ct": row["body_ct"]},
            table="action_revisions",
            record_id=str(row["revision_id"]),
        )
        body = _ActionBody.model_validate_json(plaintext["body_ct"])
        return ActionRevision(body.action, row["agent"], body.values)

    def action_history(self, subject: str) -> list[ActionRevision]:
        with self._db.connection() as conn:
            return [
                self._action_body(row)
                for row in conn.execute(
                    """SELECT * FROM action_revisions WHERE subject_id = ?
                    ORDER BY observed_at, recorded_at, revision_id""",
                    (subject,),
                )
            ]

    def clear_action(self, revision: ActionRevision) -> None:
        action = revision.action
        with self._db.connection() as conn:
            conn.execute(
                """DELETE FROM deks WHERE dek_id IN (
                    SELECT dek_id FROM action_revisions WHERE action_id = ?
                )""",
                (action.id,),
            )
            conn.execute("DELETE FROM action_revisions WHERE action_id = ?", (action.id,))
            conn.execute("DELETE FROM action_uses WHERE action_id = ?", (action.id,))
            row = conn.execute(
                "SELECT dek_id FROM actions WHERE action_id = ?", (action.id,)
            ).fetchone()
            if row and row[0]:
                self._vault.shred(action.subject, row[0])
            conn.execute(
                "UPDATE actions SET params_ct = NULL, dek_id = NULL WHERE action_id = ?",
                (action.id,),
            )

    @staticmethod
    def paused(revision: ActionRevision, reason: str, *, erase: bool = False) -> ActionRevision:
        return ActionRevision(
            revision.action.model_copy(
                update={
                    "state": (
                        revision.action.state
                        if revision.action.state in TERMINAL_ACTIONS
                        else dto.ActionState.PAUSED
                    ),
                    "reason": reason,
                    **({"cause_event_id": None} if erase else {}),
                }
            ),
            revision.agent,
            {} if erase else revision.values,
        )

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
                key = self._vault.value_key(action.subject, attr, _canonical(value, attr))
                connection.execute(
                    """INSERT INTO action_uses(action_id, belief_id, value_key,
                    p_at_use, state_at_use)
                    SELECT ?, belief_id, value_key, p, state FROM beliefs
                    WHERE subject_id = ? AND attribute = ? AND value_key = ?
                        AND (? IS NULL OR scope_kind != ? OR scope_ref IS ?)""",
                    (
                        action.id,
                        action.subject,
                        attr,
                        key,
                        action.scope_kind,
                        action.scope_kind,
                        action.scope_ref,
                    ),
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

    def save_baseline_receipt(
        self, receipt: dto.RelianceReceipt, turn: dto.Event, reply: str
    ) -> None:
        # A local anchor satisfies the decision foreign key. The customer message
        # stays in its original ledger and is read only when requested.
        subject = turn.subject
        purpose = receipt.purpose
        reply_id = uuid5(NAMESPACE_URL, f"{receipt.id}/reply").hex
        with self._db.transaction():
            self._ledger.append(
                LedgerEvent(
                    turn.id,
                    subject,
                    turn.observed_at,
                    turn.recorded_at,
                    "extracted",
                    dto.EventRequest(
                        subject=subject,
                        channel=turn.channel,
                        purposes=turn.purposes,
                        fields={"turn_id": turn.id},
                    ),
                )
            )
            self._ledger.append(
                LedgerEvent(
                    reply_id,
                    subject,
                    turn.recorded_at,
                    turn.recorded_at,
                    "extracted",
                    dto.EventRequest(
                        subject=subject,
                        channel="agent_reply",
                        who="agent:baseline",
                        purposes=[purpose] if purpose is not None else turn.purposes,
                        derived_from=[turn.id],
                        text=reply,
                    ),
                )
            )
            self.save_receipt(receipt, turn.id, reply_id, ())

    def receipt(
        self, receipt_id: str, *, filter_purpose: bool = True, include_transcript: bool = False
    ) -> dto.RelianceReceipt:
        source = self._receipt_source or self
        with source._db.snapshot() as visibility, self._db.snapshot() as connection:
            row = connection.execute(
                """SELECT d.*, e.subject_id, e.capture_purposes FROM decisions d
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
            receipt = dto.RelianceReceipt.model_validate_json(plaintext["body_ct"])
            if not filter_purpose:
                return receipt
            purposes = (
                {receipt.purpose}
                if receipt.purpose is not None
                else set(json.loads(row["capture_purposes"]))
            )
            restrictions = visibility.execute(
                """SELECT category, purpose FROM restrictions
                WHERE subject_id = ? AND lifted_at IS NULL""",
                (row["subject_id"],),
            ).fetchall()
            now = self._clock.now()
            denied = any(
                not purpose_consent_allows(
                    visibility,
                    self._registry,
                    source._vault,
                    row["subject_id"],
                    purpose,
                    valid_at=now,
                    tx_at=now,
                )
                for purpose in purposes
            )
            attributes = {item.attribute for item in receipt.relied_on}
            attributes.update(attr for branch in receipt.branches for attr in branch.assignment)
            attributes.update(check.attribute for check in receipt.premise_checks)
            excluded = {
                attr
                for attr in attributes
                if (spec := self._registry.attributes.get(attr)) is not None
                if any(
                    r["purpose"] in purposes
                    and (r["category"] == attr or in_category(spec.category, r["category"]))
                    for r in restrictions
                )
            }
            if not denied and not excluded:
                if not include_transcript:
                    return receipt
                # The transcript is a projection of the surviving ledger events.
                turn = source._ledger.get(row["turn_event_id"])
                reply = self._ledger.get(row["reply_event_id"])
                if (
                    turn is not None
                    and turn.status != "shredded"
                    and turn.request is not None
                    and turn.request.text is not None
                    and reply is not None
                    and reply.status != "shredded"
                    and reply.request is not None
                    and reply.request.text is not None
                ):
                    receipt.transcript = dto.TurnTranscript(
                        subject=row["subject_id"],
                        message=turn.request.text,
                        reply=reply.request.text,
                        recorded_at=turn.recorded_at,
                    )
                return receipt
            # A decision, premise check or branch can encode the same restricted value.
            return receipt.model_copy(
                update={
                    "relied_on": [],
                    "premise_checks": [],
                    "branches": [],
                    "account_ref": None,
                    "household_ref": None,
                    "outcome_invariant": False,
                    "verification": dto.VerificationChoice(chosen=None, cost=None, rejected=[]),
                    "decision": dto.Decision(
                        kind=dto.DecisionKind.REFUSE_PURPOSE,
                        action=None,
                        reason_code="purpose_restricted",
                    ),
                    "excluded": dto.Excluded(
                        revoked=receipt.excluded.revoked,
                        restricted=receipt.excluded.restricted
                        + (len(attributes) if denied else len(excluded)),
                    ),
                }
            )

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


def _canonical(value: JsonValue, attribute: str) -> bytes:
    if isinstance(value, str):
        return normalized_key(value, attribute=attribute).encode()
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
