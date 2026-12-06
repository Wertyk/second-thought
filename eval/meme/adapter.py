"""Translate a MEME memory stream into trusted, ordered ledger events."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import JsonValue

from eval.meme.extraction import MemoryInput
from eval.meme.inputs import Fact, TranscriptSession
from second_thought.application import dto
from second_thought.application.use_cases.engine import OperationConflict
from second_thought.application.use_cases.ingest_event import EventImport
from second_thought.bootstrap import build_eval_engine
from second_thought.domain.model.registry import AttributeSpec, DependencySpec, Registry
from second_thought.infrastructure.registry.loader import load_registry

_INACTIVE = {dto.BeliefState.SUPERSEDED, dto.BeliefState.REVOKED}


def slot(entity: str) -> str:
    return f"entity_fact.{entity}"


def session_time(session: TranscriptSession) -> datetime:
    # MEME provides local timestamps without a timezone. Use UTC for stable ordering.
    date, _, time = session.timestamp.split()
    return datetime.fromisoformat(f"{date.replace('/', '-')}T{time}").replace(tzinfo=UTC)


def episode_registry(sessions: Sequence[MemoryInput]) -> Registry:
    parents: dict[str, set[str]] = defaultdict(set)
    for session in sessions:
        for fact in session.facts:
            dependencies = parents[fact.entity]
            if fact.dependency_source is not None:
                dependencies.add(fact.dependency_source)
        for target, parent in session.edges:
            parents[target].add(parent)
    return replace(
        load_registry(),
        attributes={
            slot(entity): AttributeSpec(
                label=entity.replace("_", " "),
                category="entity_fact",
                cardinality="functional",
                value_type="string",
                half_life_days=None,
                sensitivity="personal",
                allowed_purposes=("support",),
                depends_on=tuple(
                    DependencySpec(slot(parent), "hard", "value_change")
                    for parent in sorted(dependencies)
                ),
            )
            for entity, dependencies in parents.items()
        },
        actions={},
        verifications={},
    )


def render_receipt(label: str, belief: dto.Belief) -> str:
    if belief.state in _INACTIVE:
        return ""
    if belief.state == dto.BeliefState.STALE:
        return (
            f"{label} [STALE] — upstream changed with no replacement rule. Current value uncertain."
        )
    return f"{label} [{belief.state}] — {belief.value}"


@dataclass(frozen=True)
class Replacement:
    parent: str
    value: str
    declared_in: str
    when_parent_is: str | None


class SecondThoughtMemory:
    def __init__(self, path: Path, episode_id: str, sessions: Sequence[MemoryInput]) -> None:
        self.subject = episode_id
        self.registry = episode_registry(sessions)
        self._now = session_time(sessions[0].transcript)
        self.engine = build_eval_engine(
            path,
            self._now,
            [dto.Customer(id=episode_id, name=episode_id)],
            self.registry,
            policy="second-thought",
            fixture_id=f"meme/{episode_id}",
        )
        self._rules: dict[str, Replacement] = {}
        self.pending_deletions: set[str] = set()

    def candidates(self, entity: str) -> list[dto.Belief]:
        return self.engine.belief(self.subject, slot(entity)).candidates

    @property
    def forget_available(self) -> bool:
        # S5 replaces the ledger's shared unavailable method with a real use case.
        engine = type(self.engine)
        return engine.forget is not getattr(engine, "_unavailable", None)

    def receipts(self) -> tuple[str, ...]:
        query = dto.InspectorQuery(purpose=dto.Purpose.SUPPORT)
        beliefs = self.engine.inspector(self.subject, query).groups.get("entity_fact", ())
        selected = {}
        for belief in beliefs:
            label = self.registry.attributes[belief.attribute].label
            if receipt := render_receipt(label, belief):
                selected.setdefault(belief.attribute, receipt)
        return tuple(selected[attr] for attr in sorted(selected))

    def ingest_session(self, session: MemoryInput) -> None:
        transcript = session.transcript
        self._now = max(self._now, session_time(transcript))
        by_turn: dict[int, list[Fact]] = defaultdict(list)
        for fact in session.facts:
            if not 0 <= fact.conveyed_in_turn < len(transcript.conversation):
                raise ValueError(f"Invalid annotated turn in {transcript.session_id}")
            by_turn[fact.conveyed_in_turn].append(fact)
        for turn_number, turn in enumerate(transcript.conversation):
            facts = by_turn[turn_number]
            if facts and turn.role != "user":
                raise ValueError(f"Fact attributed to a non-user turn in {transcript.session_id}")
            self._ingest_turn(turn.role, turn.content, facts)

    def _ingest_turn(self, role: str, text: str, facts: Sequence[Fact]) -> None:
        fields: dict[str, JsonValue] = {
            slot(fact.entity): fact.value
            for fact in facts
            if not fact.is_if_then and fact.type != "delete"
        }
        response = self._event(text=text, fields=fields, role=role)
        self._activate(response, fields)
        for fact in facts:
            target = slot(fact.entity)
            if fact.is_if_then:
                if fact.dependency_source is None:
                    raise ValueError("Conditional replacement needs a parent slot")
                self._rules[target] = Replacement(
                    slot(fact.dependency_source), fact.value, response.event.id, fact.when_parent_is
                )
            elif fact.type == "delete":
                self._forget(target)

    def _forget(self, target: str) -> None:
        try:
            self.engine.forget(self.subject, dto.ForgetRequest(kind="fact", target=target))
        except OperationConflict as error:
            if str(error) != "This operation is unavailable in the evidence ledger slice":
                raise
            self.pending_deletions.add(target)
        else:
            self._rules.pop(target, None)

    def _event(
        self,
        *,
        text: str | None,
        fields: dict[str, JsonValue],
        role: str = "user",
        parents: Sequence[str] = (),
    ) -> dto.EventResponse:
        self._now += timedelta(milliseconds=1)
        self.engine.clock(dto.ClockRequest(now=self._now))
        request = dto.EventRequest(
            subject=self.subject,
            channel="webchat" if role == "user" else "agent_reply",
            who="customer" if role == "user" else "agent",
            verified=role == "user",
            observed_at=self._now,
            text=text or None,
            fields=fields,
            derived_from=list(parents),
        )
        return self.engine.import_events([EventImport(request, self._now)]).results[0]

    def _activate(self, response: dto.EventResponse, fields: dict[str, JsonValue]) -> None:
        for target in response.cascade.stale_marks:
            rule = self._rules.get(target)
            if rule is None or rule.parent not in fields:
                continue
            if rule.when_parent_is is not None and (
                " ".join(str(fields[rule.parent]).casefold().split())
                != " ".join(rule.when_parent_is.casefold().split())
            ):
                continue
            del self._rules[
                target
            ]  # "If it changes" applies on the first change after declaration.
            replacement_fields: dict[str, JsonValue] = {target: rule.value}
            activated = self._event(
                text=None,
                fields=replacement_fields,
                parents=(rule.declared_in, response.event.id),
            )
            self._activate(activated, replacement_fields)
