"""Load the rule registry from versioned YAML."""

from collections.abc import Collection
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import TypedDict

from pydantic import TypeAdapter

from second_thought.application.dto import BeliefState, Purpose
from second_thought.domain.model.registry import (
    ActionSpec,
    AttributeSpec,
    Lexicons,
    Registry,
    RegistryParameters,
    SourceSpec,
    VerificationSpec,
)
from second_thought.infrastructure.registry._yaml import (
    DATA_VERSION,
    DataValidationError,
    check_version,
    read_yaml,
    validate,
)

DEFAULT_REGISTRY_DIR = Path("data/registry")


class RegistryValidationError(DataValidationError):
    """The rule registry cannot be used."""


class _SourceCatalog(TypedDict):
    priors: dict[str, SourceSpec]
    parameters: RegistryParameters


def _load[T](directory: Path, section: str, adapter: TypeAdapter[T]) -> T:
    path = directory / f"{section}.yaml"
    document = validate(path, TypeAdapter(dict[str, object]), read_yaml(path))
    check_version(path, document.get("version"))
    extra = document.keys() - {"version", section}
    if extra:
        raise RegistryValidationError(f"{path}: unknown key {min(extra)!r}")
    if section not in document:
        raise RegistryValidationError(f"{path}: missing key {section!r}")
    return validate(path, adapter, document[section], section)


def _require_known(field: str, values: Collection[str], known: Collection[str], kind: str) -> None:
    for value in values:
        if value not in known:
            raise RegistryValidationError(f"{field}: unknown {kind} {value!r}")


def _validate_attributes(directory: Path, registry: Registry) -> None:
    graph: TopologicalSorter[str] = TopologicalSorter()
    path = directory / "attributes.yaml"
    for name, spec in registry.attributes.items():
        field = f"{path}: attributes.{name}"
        _require_known(
            f"{field}.allowed_purposes", spec.allowed_purposes, tuple(Purpose), "purpose"
        )
        if spec.gates_purpose is not None:
            _require_known(
                f"{field}.gates_purpose", (spec.gates_purpose,), tuple(Purpose), "purpose"
            )
        if spec.lexicon is not None:
            _require_known(
                f"{field}.lexicon", (spec.lexicon,), registry.lexicons.categories, "lexicon"
            )
        if spec.inference.rule_reliability is not None:
            _require_known(
                f"{field}.inference.rule_reliability",
                (spec.inference.rule_reliability,),
                registry.sources,
                "source",
            )
        graph.add(name)
        for index, edge in enumerate(spec.depends_on):
            _require_known(
                f"{field}.depends_on.{index}.attr", (edge.attr,), registry.attributes, "attribute"
            )
            if edge.kind == "hard":
                graph.add(name, edge.attr)
    try:
        graph.prepare()
    except CycleError as exc:
        cycle = exc.args[1]
        raise RegistryValidationError(
            f"{path}: attributes.{cycle[0]}.depends_on: hard dependency cycle: {' -> '.join(cycle)}"
        ) from exc


def _validate_references(directory: Path, registry: Registry) -> None:
    _validate_attributes(directory, registry)
    for name, spec in registry.actions.items():
        field = f"{directory / 'actions.yaml'}: actions.{name}"
        _require_known(f"{field}.purpose", (spec.purpose,), tuple(Purpose), "purpose")
        _require_known(f"{field}.slots", spec.slots, registry.attributes, "attribute")
        _require_known(
            f"{field}.verifications", spec.verifications, registry.verifications, "verification"
        )
        _require_known(f"{field}.alternatives", spec.alternatives, registry.actions, "action")
        _require_known(f"{field}.forbid_states", spec.forbid_states, tuple(BeliefState), "state")
    for name, verification in registry.verifications.items():
        if verification.resolves != "all":
            _require_known(
                f"{directory / 'verifications.yaml'}: verifications.{name}.resolves",
                verification.resolves,
                registry.attributes,
                "attribute",
            )
    _require_known(
        f"{directory / 'lexicons.yaml'}: lexicons.normalisation",
        registry.lexicons.normalisation,
        registry.attributes,
        "attribute",
    )
    _require_known(
        f"{directory / 'lexicons.yaml'}: lexicons.hedges",
        registry.lexicons.hedges,
        registry.parameters.hedges,
        "hedge",
    )


def load_registry(directory: Path = DEFAULT_REGISTRY_DIR) -> Registry:
    """Load the catalog and validate its cross-file references and hard dependency graph."""
    try:
        source_catalog = _load(directory, "sources", TypeAdapter(_SourceCatalog))
        registry = Registry(
            version=DATA_VERSION,
            attributes=_load(directory, "attributes", TypeAdapter(dict[str, AttributeSpec])),
            actions=_load(directory, "actions", TypeAdapter(dict[str, ActionSpec])),
            verifications=_load(
                directory, "verifications", TypeAdapter(dict[str, VerificationSpec])
            ),
            sources=source_catalog["priors"],
            parameters=source_catalog["parameters"],
            lexicons=_load(directory, "lexicons", TypeAdapter(Lexicons)),
        )
        _validate_references(directory, registry)
    except RegistryValidationError:
        raise
    except DataValidationError as exc:
        raise RegistryValidationError(str(exc)) from exc
    return registry
