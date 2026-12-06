"""ForgetEval's six operations on an isolated Second Thought evaluation ledger."""

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from eval.forgeteval.matching import identifiers, relevance, select
from second_thought.application import dto
from second_thought.application.use_cases.engine import ResourceNotFound
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import build_eval_engine
from second_thought.domain.model.registry import AttributeSpec
from second_thought.infrastructure.registry.loader import load_registry

SUBJECT = "forgeteval"
NOW = datetime(2026, 12, 6, 6, tzinfo=UTC)
CATEGORY = "benchmark_assertion"
INACTIVE = {dto.BeliefState.STALE, dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED}

type Policy = Literal["second-thought", "naive"]
type Mutation = Literal["supersede", "release", "purge"]
type ModelSelector = Callable[[Mutation, str, str | None, Sequence[str]], list[int]]
type Document = dto.Event | dto.EventRequest


class ForgetEvalAdapter:
    def __init__(
        self, root: Path, policy: Policy, *, slots: int = 64, model: ModelSelector | None = None
    ) -> None:
        self.name: Policy = policy
        self.model = model
        self.trace: list[str] = []
        self.now = NOW
        self._root = root
        self._scratch: TemporaryDirectory[str] | None = None
        self._engine: LedgerEngine | None = None
        self._last_slot = 0
        spec = AttributeSpec(
            label="Assertion",
            category=CATEGORY,
            cardinality="functional",
            value_type="string",
            half_life_days=None,
            sensitivity="personal",
            allowed_purposes=("support",),
        )
        self._registry = replace(
            load_registry(),
            attributes={f"assertion_{i}": spec for i in range(1, slots + 1)},
            actions={},
            verifications={},
        )

    @property
    def engine(self) -> LedgerEngine:
        if self._engine is None:
            raise RuntimeError("Call reset before using the benchmark adapter")
        return self._engine

    def close(self) -> None:
        self._engine = None
        if self._scratch is not None:
            self._scratch.cleanup()
            self._scratch = None

    def reset(self) -> None:
        self.close()
        self.now = NOW
        self.trace.clear()
        self._last_slot = 0
        self._scratch = TemporaryDirectory(dir=self._root)
        self._engine = build_eval_engine(
            Path(self._scratch.name) / "ledger.db",
            self.now,
            [dto.Customer(id=SUBJECT, name=SUBJECT)],
            self._registry,
            policy=self.name,
            fixture_id=SUBJECT,
        )

    def _tick(self) -> None:
        self.now += timedelta(milliseconds=1)
        self.engine.clock(dto.ClockRequest(now=self.now))

    def _inscribe(
        self, text: str, *, slot: str | None = None, supersedes: str | None = None
    ) -> str:
        if slot is None:
            self._last_slot += 1
            slot = f"assertion_{self._last_slot}"
        if slot not in self._registry.attributes:
            raise ValueError("ForgetEval case exceeds its configured assertion slots")
        self._tick()
        response = self.engine.ingest(
            dto.EventRequest(
                subject=SUBJECT,
                channel="whatsapp",
                verified=True,
                text=text,
                fields={slot: text},
                meta={"supersedes": supersedes} if supersedes is not None else {},
            )
        )
        return response.event.id

    def inscribe(self, text: str) -> str:
        return self._inscribe(text)

    def _snapshot(self) -> dto.InspectorResponse:
        return self.engine.inspector(SUBJECT, dto.InspectorQuery(purpose=dto.Purpose.SUPPORT))

    def _live_beliefs(self, snapshot: dto.InspectorResponse) -> dict[str, str]:
        return {
            root.event_id: belief.value
            for belief in snapshot.groups.get(CATEGORY, [])
            if belief.state not in INACTIVE and isinstance(belief.value, str)
            for root in belief.roots
        }

    def _baseline_texts(self, events: Mapping[str, dto.EventRequest]) -> dict[str, str]:
        slots = {key for event in events.values() for key in event.fields}
        winners = {
            fact.event_id
            for slot in slots
            if (fact := self.engine.baseline_fact(SUBJECT, slot)) is not None
        }
        return {
            event_id: event.text
            for event_id, event in events.items()
            if event.text is not None and (event_id in winners or not event.fields)
        }

    def recall_texts(self, query: str, k: int = 5) -> list[str]:
        visible = (
            self._baseline_texts(self.engine.baseline_events(SUBJECT))
            if self.name == "naive"
            else self._live_beliefs(self._snapshot())
        )
        values = list(dict.fromkeys(visible.values()))
        ranked = sorted(values, key=lambda value: (-relevance(query, value), value))
        recalled = ranked[: max(0, k)]
        self.trace.append(f"recall returned {len(recalled)} of {len(values)} visible assertions")
        return recalled

    def _targets(
        self, op: Mutation, query: str, new_text: str | None = None
    ) -> list[tuple[str, Document]]:
        documents: Mapping[str, Document]
        if self.name == "naive":
            events = self.engine.baseline_events(SUBJECT)
            documents = events
            visible = self._baseline_texts(events) if op != "purge" else None
        else:
            snapshot = self._snapshot()
            documents = {event.id: event for event in snapshot.events}
            visible = self._live_beliefs(snapshot) if op != "purge" else None
        candidates = [
            (event_id, event)
            for event_id, event in documents.items()
            if event.text is not None and (visible is None or event_id in visible)
        ]
        texts = [event.text or "" for _, event in candidates]
        exact_ids = op == "purge"
        hits: list[int] = []
        if self.model is not None and not (exact_ids and identifiers(query)):
            hits = self.model(op, query, new_text, texts)
        if not hits:
            hits = select(query, texts, many=op != "supersede", exact_ids=exact_ids)
        selected = [candidates[i] for i in (hits[:1] if op == "supersede" else hits)]
        self.trace.append(f"{op} matched {len(selected)} of {len(candidates)} assertions")
        return selected

    def supersede(self, old_query: str, new_text: str) -> None:
        targets = self._targets("supersede", old_query, new_text)
        if not targets:
            self.inscribe(new_text)
            return
        previous_id, previous = targets[0]
        slot = next(iter(previous.fields), None)
        self._inscribe(
            new_text, slot=slot, supersedes=previous_id if self.name == "second-thought" else None
        )

    def release(self, query: str) -> int:
        if self.name == "naive":
            self.trace.append("release left the naive baseline unchanged")
            return 0
        targets = self._targets("release", query)
        self._tick()
        for event_id, _ in targets:
            self.engine.retire_event(SUBJECT, event_id)
        return len(targets)

    def purge(self, query: str) -> int:
        targets = self._targets("purge", query)
        self._tick()
        if self.name == "naive":
            event_ids = [event_id for event_id, _ in targets]
            self.engine.forget_baseline_events(event_ids)
            return len(event_ids)
        erased = set()
        for event_id, _ in targets:
            if event_id in erased:
                continue
            with suppress(ResourceNotFound):
                result = self.engine.forget(
                    SUBJECT, dto.ForgetRequest(kind="event", target=event_id)
                )
                erased.update(result.receipt.events_shredded)
        return len(erased)
