"""Compute erasure closure without I/O or a transaction-time cutoff."""

from collections.abc import Mapping
from dataclasses import dataclass, field

BLOCKED_BASES = ("inferred", "hearsay", "restated", "system_record")


def in_category(category: str, target: str) -> bool:
    return category == target or category.startswith(f"{target}.")


@dataclass(frozen=True, slots=True)
class Evidence:
    event: str
    attribute: str
    independent: bool
    parents: frozenset[str]


@dataclass(frozen=True, slots=True)
class DecisionLinks:
    turn: str
    reply: str | None
    beliefs: frozenset[str]
    evidence_events: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ForgetGraph:
    claims: Mapping[str, Evidence]
    event_parents: Mapping[str, frozenset[str]]
    belief_claims: Mapping[str, frozenset[str]]
    decisions: Mapping[str, DecisionLinks]
    action_beliefs: Mapping[str, frozenset[str]]
    judgment_events: Mapping[str, frozenset[str]]
    projection_inputs: Mapping[str, frozenset[str]] = field(default_factory=dict)
    action_events: Mapping[str, frozenset[str]] = field(default_factory=dict)
    projection_events: Mapping[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ForgetPlan:
    direct_events: frozenset[str]
    events: frozenset[str]
    claims: frozenset[str]
    beliefs: frozenset[str]
    recomputed: frozenset[str]
    decisions: frozenset[str]
    actions: frozenset[str]
    judgments: frozenset[str]
    affected_attributes: frozenset[str]
    redacted_siblings: frozenset[str]


def plan_forget(
    graph: ForgetGraph, *, direct_events: frozenset[str], direct_claims: frozenset[str]
) -> ForgetPlan:
    events, claims = set(direct_events), set(direct_claims)
    decisions: set[str] = set()
    while True:
        before = (len(events), len(claims), len(decisions))
        events.update(graph.claims[key].event for key in claims)
        events.update(child for child, parents in graph.event_parents.items() if parents & events)
        claims.update(
            key
            for key, claim in graph.claims.items()
            if not claim.independent and (claim.parents & claims or claim.event in events)
        )
        beliefs = {
            key
            for key, support in graph.belief_claims.items()
            if support & claims
            or graph.projection_inputs.get(key, frozenset()) & claims
            or graph.projection_events.get(key, frozenset()) & events
        }
        for key, decision in graph.decisions.items():
            if (
                decision.turn in events
                or decision.reply in events
                or decision.beliefs & beliefs
                or decision.evidence_events & events
            ):
                decisions.add(key)
                if decision.reply is not None:
                    events.add(decision.reply)
        if before == (len(events), len(claims), len(decisions)):
            break

    return ForgetPlan(
        direct_events,
        frozenset(events),
        frozenset(claims),
        frozenset(beliefs),
        frozenset(key for key in beliefs if graph.belief_claims[key] - claims),
        frozenset(decisions),
        frozenset(
            {key for key, uses in graph.action_beliefs.items() if uses & beliefs}
            | {key for key, inputs in graph.action_events.items() if inputs & events}
        ),
        frozenset(key for key, inputs in graph.judgment_events.items() if inputs & events),
        frozenset(
            {graph.claims[key].attribute for key in claims}
            | {
                graph.claims[key].attribute
                for belief in beliefs
                for key in graph.belief_claims[belief]
            }
        ),
        frozenset(
            key
            for key, claim in graph.claims.items()
            if claim.event in events and key not in claims
        ),
    )
