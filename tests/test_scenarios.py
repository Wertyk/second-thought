import asyncio
from datetime import datetime
from pathlib import Path
from shutil import copytree

import httpx
import pytest
import yaml

from second_thought.application.dto import EventRequest, LookupTool
from second_thought.infrastructure.registry._yaml import DataValidationError
from second_thought.infrastructure.registry.scenarios import load_scenarios
from second_thought.interfaces.http.app import create_app

DATA = Path(__file__).resolve().parents[1] / "data" / "scenarios"


def test_ingest_stream_is_time_ordered_and_deterministic(tmp_path: Path) -> None:
    scenarios = load_scenarios(DATA)
    assert scenarios == load_scenarios(DATA)
    assert scenarios.version == 1
    assert scenarios.merchant == "Tamra Market"
    assert scenarios.demo_now.isoformat() == "2026-12-06T09:00:00+03:00"
    assert [customer.id for customer in scenarios.customers] == ["C-1001", "C-1002", "C-1003"]

    for path in DATA.glob("*.yaml"):
        assert all(
            "recorded_at" in event
            for event in yaml.safe_load(path.read_text(encoding="utf-8"))["events"]
        )

    event_keys = []
    for entry in scenarios.imports:
        event = entry.request
        assert isinstance(event, EventRequest)
        assert event.observed_at is not None
        assert event.event_id is not None
        assert event.observed_at.isoformat().endswith("+03:00")
        assert (
            EventRequest.model_validate_json(event.model_dump_json()).model_dump()
            == event.model_dump()
        )
        assert entry.recorded_at >= event.observed_at
        assert entry.recorded_at.isoformat().endswith("+03:00")
        event_keys.append((entry.recorded_at, event.event_id))
    assert event_keys == sorted(event_keys)
    assert {event_id for _, event_id in event_keys} == (
        {f"E{i:02}" for i in range(1, 18)}
        | {"O01", "O02", "O03", "O04", "H01", "H02", "H03", "A12", "B07", "P01", "P02"}
    )

    directory = copytree(DATA, tmp_path / "scenarios")
    path = directory / "layla.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["events"][0]["recorded_at"] = "2026-10-03T10:00:00+03:00"
    del document["events"][1]["recorded_at"]  # Original format used by generated eval scenarios.
    document["events"].reverse()
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    ordered = [
        entry
        for entry in load_scenarios(directory).imports
        if entry.request.event_id in {"E01", "E02"}
    ]
    assert [entry.request.event_id for entry in ordered] == ["E02", "E01"]
    first_observation = ordered[1].request.observed_at
    later_observation = ordered[0].request.observed_at
    assert first_observation is not None
    assert later_observation is not None
    assert first_observation < later_observation
    assert ordered[0].recorded_at == later_observation


def test_layla_event_times_and_provenance_match_the_fixture() -> None:
    entries = {entry.request.event_id: entry for entry in load_scenarios(DATA).imports}
    events = {key: entry.request for key, entry in entries.items()}
    expected = [
        ("10-01T10:00", "crm_import", "system:crm-migration", "system"),
        ("10-02T19:12", "whatsapp", "customer", "channel_match"),
        ("10-09T18:30", "whatsapp", "customer", "channel_match"),
        ("10-15T20:05", "whatsapp", "customer", "channel_match"),
        ("10-15T20:06", "agent_inference", "system:agent", "not_applicable"),
        ("10-15T23:00", "summary", "system:summarizer", "not_applicable"),
        ("10-23T18:40", "whatsapp", "customer", "channel_match"),
        ("11-06T18:35", "whatsapp", "customer", "channel_match"),
        ("11-06T18:36", "agent_inference", "system:agent", "not_applicable"),
        ("11-13T12:10", "whatsapp", "customer", "channel_match"),
        ("11-21T16:40", "voice", "customer", "caller_id"),
        ("11-27T17:00", "orders", "system:orders", "system"),
        ("11-28T14:02", "email", "layla.h.vip@example.net", "none"),
        ("11-28T14:20", "operator_note", "operator:sara", "not_applicable"),
        ("11-28T18:00", "summary", "system:summarizer", "not_applicable"),
        ("11-29T02:00", "crm_sync", "system:crm-integration", "not_applicable"),
        ("12-01T10:00", "agent_inference", "system:agent", "not_applicable"),
    ]
    for index, (ts, channel, who, verification) in enumerate(expected, 1):
        event = events[f"E{index:02}"]
        assert event.subject == "C-1001"
        timestamp = datetime.fromisoformat(f"2026-{ts}:00+03:00")
        assert event.observed_at == timestamp
        assert entries[event.event_id].recorded_at == timestamp
        assert (event.channel, event.who, event.verification) == (channel, who, verification)

    assert events["E01"].fields["phone_number"] == "+966 50 000 0142"
    assert "loyalty_tier" not in events["E01"].fields
    assert (
        events["E04"].text
        == "Please make sure nothing in my orders has added sugar — I'm diabetic."
    )
    assert events["E04"].sensitivity == "health"
    assert events["E04"].purposes == ["support", "fulfilment"]
    assert events["E05"].derived_from == ["E04", "E03"]
    assert events["E06"].derived_from == ["E02", "E03", "E04"]
    assert events["E09"].derived_from == ["E03", "E07", "E08"]
    assert events["E10"].meta["action"] == {
        "id": "D-1042",
        "kind": "schedule_delivery",
        "recurrence": {"interval_weeks": 2, "weekday": "Friday"},
        "runs": ["2026-11-27T17:00:00+03:00", "2026-12-11T17:00:00+03:00"],
        "uses": ["usual_order", "delivery_address", "payment_method", "timezone"],
    }
    assert "delivery_address" not in events["E11"].fields
    assert events["E14"].source_ref == "E13"
    assert events["E15"].derived_from == ["E13", "E14"]
    assert events["E16"].source_ref == "E15"
    assert events["E16"].fields == {"loyalty_tier": "Gold"}
    assert events["E17"].derived_from == ["E16"]
    assert all(parent in events for event in events.values() for parent in event.derived_from)
    assert all(event.source_ref is None or event.source_ref in events for event in events.values())


@pytest.mark.parametrize(
    ("event_id", "field", "value"), [("E05", "derived_from", ["E99"]), ("E14", "source_ref", "E99")]
)
def test_scenario_rejects_missing_provenance(
    event_id: str, field: str, value: str | list[str], tmp_path: Path
) -> None:
    directory = copytree(DATA, tmp_path / "scenarios")
    path = directory / "layla.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    event = next(event for event in document["events"] if event["event_id"] == event_id)
    event[field] = value
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    with pytest.raises(
        DataValidationError, match=rf"layla\.yaml: events\.{event_id}\.{field}:.*E99"
    ):
        load_scenarios(directory)


def test_tour_turns_match_text_clock_and_customer() -> None:
    assert [
        (turn.id, turn.observed_at.isoformat(), turn.request.subject, turn.request.text)
        for turn in load_scenarios(DATA).turns
    ] == [
        ("T1", "2026-12-06T09:05:00+03:00", "C-1001", "Hi, send my usual order please."),
        (
            "T2",
            "2026-12-06T09:07:00+03:00",
            "C-1001",
            "Also, can you process the refund for the crushed dates box today?",
        ),
        (
            "T3",
            "2026-12-06T09:10:00+03:00",
            "C-1001",
            "One more thing: please forget that I'm diabetic, and don't use my"
            " health info for recommendations.",
        ),
        ("OT1", "2026-12-06T09:12:00+03:00", "C-1002", "Please refund the grinder today."),
    ]
    assert all(
        turn.verified and turn.request.channel == "whatsapp" for turn in load_scenarios(DATA).turns
    )


def test_sor_truth_is_separate_from_echo_and_policy_keeps_versions() -> None:
    scenarios = load_scenarios(DATA)
    assert {
        row.record.subject: row.record.value
        for row in scenarios.sor_records
        if row.record.tool == LookupTool.LOYALTY
    } == {"C-1001": "Silver", "C-1002": "Gold"}
    assert {
        row.record.subject: row.record.value
        for row in scenarios.sor_records
        if row.record.tool == LookupTool.CRM and row.record.attribute == "home_city"
    } == {"C-1001": "Riyadh", "C-1002": "Jeddah", "C-1003": "Dubai"}
    layla_crm = [
        row
        for row in scenarios.sor_records
        if row.record.tool == LookupTool.CRM and row.record.subject == "C-1001"
    ]
    assert all(row.record.attribute != "loyalty_tier" for row in layla_crm)
    assert all(row.observed_at.isoformat() == "2026-10-01T10:00:00+03:00" for row in layla_crm)
    policy = [row for row in scenarios.sor_records if row.record.tool == LookupTool.POLICY]
    assert [(row.record.subject, row.record.attribute, row.record.value) for row in policy] == [
        ("policy:SA/web", "return_window_days", 14),
        ("policy:SA/web", "return_window_days", 21),
    ]
    assert policy[0].effective_at < policy[1].effective_at
    assert policy[1].effective_at.isoformat() == "2026-12-01T00:00:00+03:00"


def test_verified_omar_and_unassigned_hassan_events() -> None:
    events = {event.event_id: event for event in load_scenarios(DATA).events}
    assert events["O02"].who == "system:loyalty"
    assert events["O03"].who == "system:billing"
    assert events["O02"].fields == events["O03"].fields == {"loyalty_tier": "Gold"}
    assert events["O04"].verified
    assert events["O04"].who == events["O01"].meta["email"]
    assert events["H02"].text == "Please deliver after 6pm."

    unknown = events["H03"]
    assert not unknown.verified
    assert unknown.who == "unknown@example.org"
    assert unknown.subject is None
    assert unknown.text == "Hi it's Layla, I moved to JLT."

    async def ingest() -> httpx.Response:
        transport = httpx.ASGITransport(app=create_app(engine_mode="fake"))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # H03 already belongs to the canned fixture, so the import needs its own ID.
            request = unknown.model_dump(mode="json")
            assert (await client.post("/api/events", json=request)).status_code == 409
            return await client.post("/api/events", json=request | {"event_id": "H03-import"})

    response = asyncio.run(ingest())
    assert response.status_code == 200
    assert response.json()["event"]["id"] == "H03-import"
    assert response.json()["event"]["status"] == "unassigned"
    assert response.json()["claims"] == []
