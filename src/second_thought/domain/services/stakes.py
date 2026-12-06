"""Compare the effects of acting on plausible assignments before buying evidence."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice, product

from second_thought.domain.model.registry import ActionSpec, VerificationSpec

MAX_BRANCHES = 27
UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Confidence:
    p: float
    u: float
    state: str
    root_kinds: frozenset[str]


def passes(spec: ActionSpec, confidence: Confidence) -> bool:
    return (
        confidence.p >= spec.p_min
        and confidence.u <= spec.max_u
        and confidence.state not in spec.forbid_states
        and (
            not spec.require_root_kinds
            or bool(confidence.root_kinds & set(spec.require_root_kinds))
        )
    )


@dataclass(frozen=True, slots=True)
class Branches[V]:
    rows: tuple[tuple[dict[str, V], str], ...]
    invariant: bool
    discriminating: frozenset[str]


def branch_outcomes[V](
    options: Mapping[str, Sequence[V]], evaluate: Callable[[Mapping[str, V]], str]
) -> Branches[V]:
    combinations = list(islice(product(*options.values()), MAX_BRANCHES + 1))
    truncated = len(combinations) > MAX_BRANCHES
    assignments = [
        dict(zip(options, values, strict=True)) for values in combinations[:MAX_BRANCHES]
    ]
    rows = tuple((assignment, evaluate(assignment)) for assignment in assignments)
    outcomes = {outcome for _, outcome in rows}
    invariant = not truncated and len(outcomes) == 1 and UNKNOWN not in outcomes
    discriminating = (
        set(options)
        if truncated
        else {
            slot
            for slot in options
            if any(
                first_outcome != second_outcome
                and first[slot] != second[slot]
                and all(first[other] == second[other] for other in options if other != slot)
                for index, (first, first_outcome) in enumerate(rows)
                for second, second_outcome in rows[index + 1 :]
            )
        }
    )
    discriminating.update(
        slot
        for assignment, outcome in rows
        if outcome == UNKNOWN
        for slot, value in assignment.items()
        if value is None
    )
    return Branches(rows, invariant, frozenset(discriminating))


def verification_options(
    spec: ActionSpec,
    catalog: Mapping[str, VerificationSpec],
    slots: frozenset[str],
    blocked: Callable[[str, frozenset[str]], str | None],
    *,
    reliability: Mapping[str, float] | None = None,
) -> tuple[str | None, dict[str, str]]:
    chosen = None
    rejected: dict[str, str] = {}
    weights = reliability or {}
    for option in sorted(
        spec.verifications,
        key=lambda key: (catalog[key].cost, -weights.get(catalog[key].produces_root or "", 0), key),
    ):
        rule = catalog[option]
        resolves = slots if rule.resolves == "all" else slots.intersection(rule.resolves)
        root = (rule.produces_root or "").split(":")[0]
        if not resolves:
            reason = "Does not resolve a slot that changes the outcome"
        elif not root:
            reason = "Requires human escalation"
        elif spec.require_root_kinds and root not in spec.require_root_kinds:
            reason = "Cannot supply the required evidence root"
        else:
            reason = blocked(option, resolves)
        if reason is None and chosen is None:
            chosen = option
        else:
            rejected[option] = reason or "A lower-cost verification was selected"
    return chosen, rejected
