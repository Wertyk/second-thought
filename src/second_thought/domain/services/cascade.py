"""Bounded traversal of the dependencies declared in the attribute registry."""

from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from typing import Literal

from second_thought.domain.model.registry import AttributeSpec, DependencySpec

type Change = Literal["value_change", "announced_change"]


def cascade(  # noqa: PLR0913
    attributes: Mapping[str, AttributeSpec],
    parent: str,
    change: Change,
    *,
    country_changed: bool,
    shielded: Callable[[str], bool],
    max_depth: int = 3,
) -> dict[str, int]:
    children: dict[str, list[tuple[str, DependencySpec]]] = defaultdict(list)
    for attribute, spec in sorted(attributes.items()):
        for edge in spec.depends_on:
            children[edge.attr].append((attribute, edge))
    marked: dict[str, int] = {}
    expanded = {parent}
    shield_cache: dict[str, bool] = {}
    queue = deque([(parent, 0)])
    while queue:
        attribute, depth = queue.popleft()
        if depth >= min(max_depth, 3):
            continue
        for child, edge in children[attribute]:
            if (
                child == parent
                or (edge.kind == "soft" and depth != 0)
                or edge.on not in ("any", change)
                or (edge.condition == "country_change" and not country_changed)
            ):
                continue
            if child not in shield_cache:
                shield_cache[child] = shielded(child)
            if shield_cache[child]:
                continue
            marked.setdefault(child, depth + 1)
            if edge.kind == "hard" and child not in expanded:
                expanded.add(child)
                queue.append((child, depth + 1))
    return marked


# Locations served by the demo merchant.
CITY_COUNTRIES = {"riyadh": "SA", "jeddah": "SA", "dubai": "AE"}
