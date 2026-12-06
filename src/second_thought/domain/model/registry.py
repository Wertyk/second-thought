"""Immutable specifications for the evidence and action registry."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

type RootKind = Literal["self", "op", "derived", "sor", "verify"]
type ScopeKind = Literal["self", "household", "order", "account", "policy"]


@dataclass(frozen=True, slots=True)
class ValueDomain:
    kind: Literal["open", "closed"] = "open"
    values: tuple[str | int | bool, ...] = ()
    base_rates: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_rates", MappingProxyType(dict(self.base_rates)))


@dataclass(frozen=True, slots=True)
class DependencySpec:
    attr: str
    kind: Literal["hard", "soft"]
    on: Literal["value_change", "announced_change", "any"]
    condition: Literal["country_change"] | None = None


@dataclass(frozen=True, slots=True)
class InferenceSpec:
    allowed: bool = False
    rule_reliability: str | None = None


@dataclass(frozen=True, slots=True)
class AttributeSpec:
    label: str
    category: str
    cardinality: Literal["functional", "multi"]
    value_type: Literal["string", "integer", "boolean", "object"]
    half_life_days: int | None
    sensitivity: Literal["public", "personal", "sensitive", "special", "consent"]
    allowed_purposes: tuple[str, ...]
    scope_kinds: tuple[ScopeKind, ...] = ("self",)
    mutable: bool = True
    domain: ValueDomain = field(default_factory=ValueDomain)
    stale_after_half_lives: float = 2
    retention_days: int | None = None
    provenance_caps: Mapping[RootKind, float] = field(default_factory=dict)
    authoritative_roots: tuple[RootKind, ...] = ()
    inference: InferenceSpec = field(default_factory=InferenceSpec)
    depends_on: tuple[DependencySpec, ...] = ()
    tombstone_blocks: tuple[Literal["inferred", "hearsay", "restated", "system_record"], ...] = ()
    lexicon: str | None = None
    gates_purpose: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "provenance_caps", MappingProxyType(dict(self.provenance_caps)))


@dataclass(frozen=True, slots=True)
class ActionSpec:
    purpose: str
    slots: tuple[str, ...]
    p_min: float
    outcome: str
    reversible: bool
    max_u: float = 1.0
    forbid_states: tuple[str, ...] = ("REVOKED", "SUPERSEDED", "STALE")
    require_root_kinds: tuple[RootKind, ...] = ()
    verifications: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VerificationSpec:
    resolves: tuple[str, ...] | Literal["all"]
    cost: float
    produces_root: str | None
    discriminates_if: str | None = None
    asynchronous: bool = False
    upgrades_verification: bool = False


@dataclass(frozen=True, slots=True)
class SourceSpec:
    alpha: float
    beta: float


@dataclass(frozen=True, slots=True)
class RegistryParameters:
    w: float
    hedges: Mapping[str, float]
    stale_factor: float
    cascade_max_depth: int
    epsilon_candidate: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "hedges", MappingProxyType(dict(self.hedges)))


@dataclass(frozen=True, slots=True)
class Lexicons:
    categories: Mapping[str, tuple[str, ...]]
    hedges: Mapping[str, tuple[str, ...]]
    normalisation: Mapping[str, Mapping[str, tuple[str, ...]]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "categories", MappingProxyType(dict(self.categories)))
        object.__setattr__(self, "hedges", MappingProxyType(dict(self.hedges)))
        object.__setattr__(
            self,
            "normalisation",
            MappingProxyType(
                {
                    attr: MappingProxyType(dict(values))
                    for attr, values in self.normalisation.items()
                }
            ),
        )


@dataclass(frozen=True, slots=True)
class Registry:
    version: int
    attributes: Mapping[str, AttributeSpec]
    actions: Mapping[str, ActionSpec]
    verifications: Mapping[str, VerificationSpec]
    sources: Mapping[str, SourceSpec]
    parameters: RegistryParameters
    lexicons: Lexicons

    def __post_init__(self) -> None:
        object.__setattr__(self, "attributes", MappingProxyType(dict(self.attributes)))
        object.__setattr__(self, "actions", MappingProxyType(dict(self.actions)))
        object.__setattr__(self, "verifications", MappingProxyType(dict(self.verifications)))
        object.__setattr__(self, "sources", MappingProxyType(dict(self.sources)))
