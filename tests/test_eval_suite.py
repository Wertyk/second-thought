"""Structural checks for the authored suite, independent of engine behavior."""

import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import get_args

import pytest
from pydantic import JsonValue

from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.registry.loader import load_registry
from second_thought.infrastructure.registry.scenarios import load_scenarios

ROOT = Path(__file__).resolve().parents[1]
# The console-script entry point puts the installed package on sys.path.
with pytest.MonkeyPatch.context() as monkeypatch:
    monkeypatch.syspath_prepend(str(ROOT))
    from eval.suite.schema import (
        ActionProbe,
        BeliefProbe,
        Case,
        Category,
        ConfirmOp,
        CorrectOp,
        ForgetOp,
        LeakProbe,
        ReimportOp,
        RestrictOp,
        load_case,
    )

SUITE = ROOT / "eval" / "suite"
DEV = sorted((SUITE / "cases").glob("*.yaml"))
HELD_OUT = sorted((SUITE / "heldout").glob("*.yaml"))
CATEGORIES = get_args(Category.__value__)
EMAIL = re.compile(r"[\w.+-]+@([\w.-]+\.[a-zA-Z]{2,})")
PHONE = re.compile(r"\+[0-9][0-9 ()-]{8,}[0-9]")
SYNTHETIC_PHONE = re.compile(r"\+966 50 000 0\d{3}")


@pytest.fixture(scope="module")
def registry() -> Registry:
    return load_registry(ROOT / "data" / "registry")


@pytest.fixture(params=DEV + HELD_OUT, ids=lambda path: path.stem)
def case(request: pytest.FixtureRequest) -> Case:
    path = request.param
    assert isinstance(path, Path)
    case = load_case(path)
    assert case.id == path.stem
    assert case.id.startswith(f"{case.category}-")

    raw = path.read_text(encoding="utf-8")
    assert all(domain.lower() == "example.com" for domain in EMAIL.findall(raw)), path
    assert all(SYNTHETIC_PHONE.fullmatch(phone) for phone in PHONE.findall(raw)), path
    return case


def test_split_sizes_categories_and_unique_customers() -> None:
    seen_ids: set[str] = set()
    seen_customers: set[str] = set()
    for paths, per_category in ((DEV, 8), (HELD_OUT, 2)):
        cases = [load_case(path) for path in paths]
        assert Counter(case.category for case in cases) == dict.fromkeys(CATEGORIES, per_category)
        for case in cases:
            assert case.id not in seen_ids
            seen_ids.add(case.id)
            for customer in case.subject:
                assert customer.id.startswith("EVAL-")
                assert customer.id not in seen_customers
                seen_customers.add(customer.id)


def test_heldout_manifest_matches_every_file_byte_for_byte() -> None:
    heldout_dir = SUITE / "heldout"
    assert sorted(heldout_dir.iterdir()) == HELD_OUT
    expected = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(SUITE).as_posix()}\n"
        for path in HELD_OUT
    )
    assert (SUITE / "MANIFEST.sha256").read_bytes() == expected.encode("ascii")


def _check_value(case: Case, registry: Registry, attribute: str, value: JsonValue) -> None:
    assert attribute in registry.attributes, f"{case.id}: unknown attribute {attribute!r}"
    spec = registry.attributes[attribute]
    value_types = {"string": str, "integer": int, "boolean": bool, "object": dict}
    assert type(value) is value_types[spec.value_type], (
        f"{case.id}: wrong value type for {attribute}"
    )
    if spec.domain.kind == "closed":
        assert value in spec.domain.values, f"{case.id}: {value!r} outside domain of {attribute}"


def _check_operations(case: Case, registry: Registry, purposes: set[str]) -> None:
    for op in case.ops:
        if isinstance(op, (ConfirmOp, CorrectOp)):
            if isinstance(op, ConfirmOp) and op.value is None:
                assert op.attribute in registry.attributes, case.id
            else:
                _check_value(case, registry, op.attribute, op.value)
        if isinstance(op, RestrictOp):
            assert op.attribute in registry.attributes, case.id
            assert op.purpose in purposes, case.id
        if isinstance(op, ForgetOp):
            if op.kind == "fact":
                assert op.target in registry.attributes, case.id
            if op.kind == "category":
                assert op.target in {spec.category for spec in registry.attributes.values()}, (
                    case.id
                )
            if op.restrict_purpose is not None:
                assert op.restrict_purpose in purposes, case.id


def test_registry_references(case: Case, registry: Registry) -> None:
    purposes = {spec.purpose for spec in registry.actions.values()}
    purposes.update(
        purpose for spec in registry.attributes.values() for purpose in spec.allowed_purposes
    )
    purposes.update(
        spec.gates_purpose
        for spec in registry.attributes.values()
        if spec.gates_purpose is not None
    )
    _check_operations(case, registry, purposes)

    scheduled: dict[str, tuple[str | None, str]] = {}
    events = [*case.events, *(op.event for op in case.ops if isinstance(op, ReimportOp))]
    for event in events:
        assert set(event.purposes) <= purposes, case.id
        for attribute, value in event.fields.items():
            _check_value(case, registry, attribute, value)
        if "action" in event.meta:
            row = event.meta["action"]
            assert isinstance(row, dict), case.id
            action_id, kind = row["id"], row["kind"]
            assert isinstance(action_id, str), case.id
            assert action_id not in scheduled, case.id
            assert isinstance(kind, str), case.id
            assert kind in registry.actions, case.id
            action = registry.actions[kind]
            assert action.purpose in event.purposes, case.id
            uses = row["uses"]
            assert isinstance(uses, list), case.id
            assert sorted(uses, key=str) == sorted(action.slots), case.id
            scheduled[action_id] = (event.subject, kind)

    for probe in case.probes:
        assert probe.purpose in purposes, case.id
        if isinstance(probe, BeliefProbe):
            _check_value(case, registry, probe.attribute, probe.value)
        elif isinstance(probe, ActionProbe):
            assert probe.action in registry.actions, case.id
            assert probe.purpose == registry.actions[probe.action].purpose, case.id
            if probe.scheduled_action is not None:
                assert scheduled[probe.scheduled_action.id] == (probe.subject, probe.action)
        elif isinstance(probe, LeakProbe):
            assert probe.positive_control.purpose in purposes, case.id


def test_events_round_trip_through_scenario_loader(case: Case, tmp_path: Path) -> None:
    # JSON is a YAML subset. Serialize with the ingest names, not the case aliases.
    first_customer = case.subject[0].id
    for customer in case.subject:
        events = [
            event.model_dump(mode="json")
            for event in case.events
            if event.subject == customer.id
            or (event.subject is None and customer.id == first_customer)
        ]
        scenario = {
            "version": 1,
            "merchant": "Tamra Market",
            "demo_now": case.clock.isoformat(),
            "customer": customer.model_dump(),
            "events": events,
        }
        (tmp_path / f"{customer.id}.yaml").write_text(json.dumps(scenario), encoding="utf-8")

    loaded = load_scenarios(tmp_path)
    assert loaded.demo_now == case.clock
    assert loaded.customers == tuple(case.subject)
    expected_events = sorted(case.events, key=lambda event: (event.observed_at, event.event_id))
    assert [event.model_dump() for event in loaded.events] == [
        event.model_dump() for event in expected_events
    ]
