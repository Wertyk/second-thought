"""Exercise privacy invariants against a real file-backed session."""

import asyncio
import sqlite3
from base64 import b64encode
from contextlib import closing, suppress
from datetime import timedelta
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from typing import override

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from second_thought.application import dto
from second_thought.application.ports.storage import SearchRequest
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import build_runtime

_SUBJECT = "synthetic-privacy-subject"
_ATTR = "preferred_name"
_SUPPORT = dto.Purpose.SUPPORT
_MARKETING = dto.Purpose.MARKETING


class ForgettingMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.temp = TemporaryDirectory()
        self.env = pytest.MonkeyPatch()
        self.env.setenv("DATA_DIR", self.temp.name)
        self.env.setenv("ST_MASTER_KEY", b64encode(token_bytes(32)).decode())
        self.env.setenv("SIGNING_KEY", b64encode(token_bytes(32)).decode())
        engine = build_runtime("real").engine
        assert isinstance(engine, LedgerEngine)
        self.engine = engine
        self.db = engine.session_db_path()
        self.revoked = False
        self.restriction: str | None = None
        self.disconnected: set[str] = set()
        self.receipts: list[str] = []
        self.claim_ids: set[str] = set()

    @initialize(value=st.from_regex(r"zq[a-z]{6}", fullmatch=True))
    def record_independent_evidence(self, value: str) -> None:
        self.value = value
        result = self._ingest(text=f"My name is {value}.")
        (claim,) = result.claims
        self.event_id = result.event.id
        self.claim_ids.add(claim.id)
        self.start = self.engine.meta().now

    def _ingest(self, **fields: object) -> dto.EventResponse:
        return self.engine.ingest(
            dto.EventRequest.model_validate(
                {
                    "subject": _SUBJECT,
                    "channel": "whatsapp",
                    "purposes": [_SUPPORT, _MARKETING],
                    **fields,
                }
            )
        )

    @precondition(lambda self: not self.revoked)
    @rule(use_source_ref=st.booleans())
    def relay_through_parent_or_source_ref(self, use_source_ref: bool) -> None:
        lineage = (
            {"source_ref": self.event_id} if use_source_ref else {"derived_from": [self.event_id]}
        )
        result = self._ingest(channel="summary", text=f"My name is {self.value}.", **lineage)
        self.claim_ids.update(claim.id for claim in result.claims)

    @rule(offset=st.integers(min_value=-500, max_value=500))
    def move_clock(self, offset: int) -> None:
        self.engine.clock(dto.ClockRequest(now=self.engine.meta().now + timedelta(seconds=offset)))

    @precondition(lambda self: not self.revoked)
    @rule(kind=st.sampled_from(["fact", "event", "category"]))
    def forget(self, kind: str) -> None:
        with closing(sqlite3.connect(self.db)) as conn:
            keys = {
                row[0]
                for row in conn.execute(
                    """SELECT dek_id FROM deks WHERE subject_id = ?
                    AND kind IN ('events', 'claims')""",
                    (_SUBJECT,),
                )
            }
        target = (
            self.event_id if kind == "event" else "identity.name" if kind == "category" else _ATTR
        )
        request = dto.ForgetRequest.model_validate({"kind": kind, "target": target})
        preview = self.engine.forget_preview(_SUBJECT, request)
        receipt = self.engine.forget(_SUBJECT, request).receipt
        assert set(receipt.events_shredded) == set(preview.affected_events)
        self.disconnected.update(receipt.events_shredded)
        self.disconnected.update(self.claim_ids)
        self.disconnected.update(keys)
        self.receipts.append(receipt.id)
        self.revoked = True

    @precondition(lambda self: self.revoked)
    @rule()
    def crm_cannot_reintroduce_the_value(self) -> None:
        result = self._ingest(channel="crm_import", fields={_ATTR: self.value})
        assert result.blocked_count == 1
        assert not result.claims

    @precondition(lambda self: self.restriction is None)
    @rule()
    def restrict_marketing(self) -> None:
        restriction = self.engine.restrict(
            _SUBJECT,
            dto.RestrictRequest(attribute=_ATTR, purpose=_MARKETING),
        )
        self.restriction = restriction.restriction.id

    @precondition(lambda self: self.restriction is not None)
    @rule()
    def lift_marketing(self) -> None:
        assert self.restriction is not None
        self.engine.lift_restriction(_SUBJECT, self.restriction)
        self.restriction = None

    @invariant()
    def revoked_values_stay_absent_and_purposes_remain_isolated(self) -> None:
        # Read both the current timeline and the future history after a rewind.
        now = self.engine.meta().now
        check_at = max(self.start, now)
        values = []
        values.append(
            self.engine.as_of(
                _SUBJECT,
                dto.AsOfQuery(attribute=_ATTR, valid_at=check_at, tx_at=check_at),
            ).model_dump_json()
        )
        values.append(
            self.engine.graph(
                _SUBJECT,
                dto.GraphQuery(valid_at=check_at, tx_at=check_at),
            ).model_dump_json()
        )
        for purpose in (_SUPPORT, _MARKETING):
            allowed = (
                not self.revoked
                and now >= self.start
                and (purpose == _SUPPORT or self.restriction is None)
            )
            if self.revoked or now >= self.start:
                with suppress(ResourceNotFound):
                    inspector = self.engine.inspector(_SUBJECT, dto.InspectorQuery(purpose=purpose))
                    assert (self.value in inspector.model_dump_json()) == allowed
            hits = asyncio.run(
                self.engine.search(SearchRequest(_SUBJECT, purpose, self.value))
            ).hits
            assert bool(hits) == allowed
        if self.revoked:
            with suppress(ResourceNotFound):
                values.append(self.engine.belief(_SUBJECT, _ATTR).model_dump_json())
            values.extend(self.engine.receipt(id).model_dump_json() for id in self.receipts)
            assert all(self.value not in text for text in values)
            self._assert_no_dangling_references()

    def _assert_no_dangling_references(self) -> None:
        with closing(sqlite3.connect(self.db)) as conn:
            tables = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'vec_%'",
                )
                if row[0] not in {"receipts", "tombstones"}
            ]
            for name in tables:
                if name == "events":
                    # The immutable primary key remains in the shredded event's own ledger row.
                    rows = conn.execute(
                        """SELECT subject_id, meta, payload_dek, payload_ct, idempotency_key
                        FROM events"""
                    )
                else:
                    rows = conn.execute(f'SELECT * FROM "{name}"')  # noqa: S608
                for row in rows:
                    stored = repr(row)
                    assert all(id not in stored for id in self.disconnected), name
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()

    @override
    def teardown(self) -> None:
        if self.revoked:
            sentinel = self.value.encode()
            assert sentinel not in self.db.read_bytes().lower()
            wal = Path(f"{self.db}-wal")
            if wal.exists():
                assert sentinel not in wal.read_bytes().lower()
        self.env.undo()
        self.temp.cleanup()


TestForgetting = ForgettingMachine.TestCase
TestForgetting.settings = settings(max_examples=30, stateful_step_count=20, deadline=None)
