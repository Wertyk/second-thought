"""Exercise only the project's synthetic demo and acceptance inputs for replay."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

from second_thought.application import dto
from second_thought.application.ports.models import BudgetGuard
from second_thought.application.use_cases.engine import OperationConflict
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.infrastructure.llm.replay import read_replay_keys
from second_thought.infrastructure.registry.scenarios import ScenarioSet

RECORDING = Path("var/record/replay.json")
CASES = Path("data/fixtures/record_cases.json")
RECORDED_KEYS = "recorded_keys.json"
# Responses used by tests outside the scenario recording run.
SUPPLEMENTAL_KEYS = "supplemental_keys.json"


def check_replay_manifest(fixtures: Path) -> None:
    expected = read_replay_keys(fixtures / RECORDED_KEYS) | read_replay_keys(
        fixtures / SUPPLEMENTAL_KEYS
    )
    actual = {file.stem for file in (fixtures / "replay").glob("*.json")}
    if expected != actual:
        missing = ", ".join(sorted(expected - actual))
        unlisted = ", ".join(sorted(actual - expected))
        raise ValueError(
            f"Replay manifest drift. missing responses: {missing}. unlisted: {unlisted}."
        )


@dataclass(frozen=True, slots=True)
class RecordingBudget:
    """Use one budget bucket while the recorder visits several simulated dates."""

    ledger: BudgetGuard
    day: datetime

    def reserve(self, session_id: str, estimated_usd: Decimal, *, now: datetime) -> str | None:
        return self.ledger.reserve(session_id, estimated_usd, now=self.day)

    def settle(self, reservation_id: str, actual_usd: Decimal) -> None:
        self.ledger.settle(reservation_id, actual_usd)

    def remaining(self, session_id: str, *, now: datetime) -> Decimal:
        return self.ledger.remaining(session_id, now=self.day)


class RecordCases(BaseModel):
    scope_probes: list[str]
    confirmed_address: str
    return_questions: list[str]
    shipment_question: str
    address_premise: str
    health_reimport: str
    gift_question: str
    health_recommendation: str
    privacy_shipment_question: str
    privacy_address_confirmation: str


RECORD_GROUPS = 13


def record_cases(  # noqa: PLR0915
    scenarios: ScenarioSet, engines: list[LedgerEngine], cases: RecordCases
) -> list[dto.Judgment]:
    turns = {row.id: row for row in scenarios.turns}
    layla = turns["T1"].request.subject
    hassan = next(row.id for row in scenarios.customers if row.name == "Layla Hassan")

    def chat(
        engine: LedgerEngine,
        subject: str,
        text: str,
        purpose: dto.Purpose | None = None,
    ) -> None:
        engine.chat_turn(
            dto.ChatTurnRequest(
                subject=subject,
                channel="whatsapp",
                text=text,
                agents=[dto.Agent.SECOND_THOUGHT],
                purpose=purpose,
            )
        )

    def clock(engine: LedgerEngine, when: datetime) -> None:
        engine.clock(dto.ClockRequest(now=when))

    def heroes(engine: LedgerEngine) -> None:
        # The SPA sends both turns without a purpose at DEMO_NOW.
        for turn_id in ("T1", "T2"):
            engine.chat_turn(turns[turn_id].request.model_copy(update={"purpose": None}))
        for turn_id in ("T1", "T2", "T3", "OT1"):
            row = turns[turn_id]
            clock(engine, row.observed_at)
            try:
                engine.chat_turn(row.request)
            except OperationConflict:
                if turn_id != "T3":
                    raise
            if turn_id == "T1":
                chat(engine, layla, f"Yes, {cases.confirmed_address}", row.request.purpose)

    def echo(engine: LedgerEngine) -> None:
        row = turns["T2"]
        clock(engine, row.observed_at)
        engine.chat_turn(row.request)

    def tour(engine: LedgerEngine) -> None:
        # The tour and chips send the suggestion without a purpose at DEMO_NOW.
        subject = turns["T1"].request.subject
        for turn_id in ("T1", "T2", "T3", "OT1"):
            result = engine.chat_turn(turns[turn_id].request.model_copy(update={"purpose": None}))
            if turn_id == "T2":
                engine.verify(
                    dto.LookupTool.LOYALTY,
                    dto.VerifyRequest(subject=subject, attribute="loyalty_tier"),
                )
            elif turn_id == "T3":
                turn = result.second_thought
                if turn is None or turn.forget_preview is None:
                    raise RuntimeError("The tour forget preview is unavailable")
                engine.forget(subject, turn.forget_preview.request)

    def scope(engine: LedgerEngine) -> None:
        for question in cases.scope_probes:
            chat(engine, hassan, question)
        unknown = next(event for event in scenarios.events if event.event_id == "H03")
        engine.ingest(unknown.model_copy(update={"event_id": None}))
        chat(engine, layla, cases.gift_question, dto.Purpose.RECOMMENDATIONS)
        chat(engine, layla, cases.health_recommendation, dto.Purpose.RECOMMENDATIONS)
        crm = next(event for event in scenarios.events if event.event_id == "E01")
        engine.ingest_batch(
            dto.BatchEventRequest(
                events=[
                    dto.EventRequest(
                        subject=layla,
                        channel=crm.channel,
                        who=crm.who,
                        verified=crm.verified,
                        verification=crm.verification,
                        text=cases.health_reimport,
                    )
                ]
            )
        )

    def stakes(engine: LedgerEngine) -> None:
        for question in cases.return_questions:
            chat(engine, layla, question)
        chat(engine, layla, cases.address_premise, dto.Purpose.FULFILMENT)
        chat(engine, layla, cases.shipment_question, dto.Purpose.MARKETING)
        subject = "C-review"
        for age in (15, 1):
            clock(engine, scenarios.demo_now - timedelta(days=age))
            engine.ingest(
                dto.EventRequest(
                    subject=subject,
                    channel="whatsapp",
                    verified=True,
                    purposes=[dto.Purpose.FULFILMENT],
                    fields={
                        "home_city": "Riyadh",
                        "delivery_address": "Riyadh Building 9",
                        "usual_order": {"items": ["dates"]},
                    },
                )
            )
            chat(engine, subject, cases.shipment_question, dto.Purpose.FULFILMENT)

    def privacy_shipment(engine: LedgerEngine) -> None:
        chat(engine, layla, cases.privacy_shipment_question, dto.Purpose.FULFILMENT)

    def privacy_address(engine: LedgerEngine) -> None:
        chat(engine, layla, cases.privacy_address_confirmation, dto.Purpose.FULFILMENT)

    def leak_probes(engine: LedgerEngine, when: datetime) -> None:
        clock(engine, when)
        turn = engine.chat_turn(turns["T3"].request).second_thought
        if turn is None or turn.forget_preview is None:
            raise RuntimeError("The demo forget preview is unavailable")
        engine.forget(layla, turn.forget_preview.request)

    def category_probe(engine: LedgerEngine) -> None:
        engine.forget(layla, dto.ForgetRequest(kind="category", target="health"))

    def historical_probe(engine: LedgerEngine) -> None:
        clock(engine, scenarios.demo_now - timedelta(days=365))
        engine.forget(layla, dto.ForgetRequest(kind="subject"))

    def sequential_erasures(engine: LedgerEngine) -> None:
        engine.forget(layla, dto.ForgetRequest(target="preferred_name"))
        engine.forget(layla, dto.ForgetRequest(kind="subject"))

    def run(case: tuple[Callable[[LedgerEngine], None], LedgerEngine]) -> list[dto.Judgment]:
        operation, engine = case
        operation(engine)
        return engine.judgments().judgments

    with ThreadPoolExecutor(max_workers=3) as executor:
        cases_to_record = (
            heroes,
            scope,
            stakes,
            echo,
            privacy_shipment,
            privacy_address,
            lambda engine: leak_probes(engine, scenarios.demo_now),
            lambda engine: leak_probes(engine, turns["T3"].observed_at),
            category_probe,
            historical_probe,
            lambda engine: engine.forget(layla, dto.ForgetRequest(kind="subject")),
            sequential_erasures,
            tour,
        )
        results = executor.map(run, zip(cases_to_record, engines, strict=True))
        return [row for result in results for row in result]
