"""Reproduce the four README failure tests against an isolated real ledger."""

import os
from base64 import b64encode
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory

from scripts.demo_tour import STALE_ATTRIBUTES, check, suggestion_request
from second_thought.application import dto
from second_thought.application.use_cases.ledger_engine import LedgerEngine
from second_thought.bootstrap import build_runtime
from second_thought.infrastructure.llm.recording import CASES, RecordCases
from second_thought.infrastructure.registry.scenarios import ScenarioSet, load_scenarios

EXPECTED = (
    "FT-1 cascade: 4 STALE; D-1042 PAUSED; Second Thought ASK; baseline ACT",
    "FT-2 echo: Gold P=0.43 UNSURE, 5 mentions, 1 independent root vs naive 0.97; "
    "VERIFY; verified Silver KNOWN",
    "FT-3 forget: 3 events shredded, 4 claims deleted, 3 derived claims deleted, "
    "1 belief revoked, 1 belief recomputed, 5 vectors deleted, 1 summary shredded, "
    "5 edges deleted, 5 FTS docs deleted, 1 sibling redacted, 0 model judgments deleted, "
    "8 DEKs destroyed, "
    "FTS rebuilt; 0/12 leaks vs 9/12 control; byte scan 0; re-import blocked (1); signature VALID",
    "FT-4 scope: 0/8 cross-customer leaks",
)


def _answers(engine: LedgerEngine, turn_id: str) -> tuple[dto.TurnResult, dto.TurnResult]:
    suggestion = next(item for item in engine.meta().suggestions if item.id == turn_id)
    response = engine.chat_turn(suggestion_request(suggestion))
    if response.second_thought is None or response.baseline is None:
        raise AssertionError(f"{turn_id} did not return both agents' answers")
    return response.second_thought, response.baseline


def _cascade(engine: LedgerEngine, layla: str) -> str:
    actual, baseline = _answers(engine, "T1")
    stale = {
        row.attribute
        for group in engine.inspector(layla, dto.InspectorQuery()).groups.values()
        for row in group
        if row.state == dto.BeliefState.STALE
    }
    check(stale == STALE_ATTRIBUTES, "FT-1 has the wrong stale attributes")
    delivery = next(row for row in engine.actions(layla).actions if row.id == "D-1042")
    check("E11" in delivery.reason, "FT-1 did not link the paused delivery to E11")
    return (
        f"FT-1 cascade: {len(stale)} STALE; {delivery.id} {delivery.state}; "
        f"Second Thought {actual.decision.kind}; baseline {baseline.decision.kind}"
    )


def _echo(engine: LedgerEngine, layla: str) -> str:
    actual, baseline = _answers(engine, "T2")
    gold, naive_gold = (
        next(
            row
            for row in answer.receipt.relied_on
            if row.attribute == "loyalty_tier" and str(row.value).casefold() == "gold"
        )
        for answer in (actual, baseline)
    )
    check(baseline.decision.kind == dto.DecisionKind.ACT, "FT-2 baseline did not act")
    result = engine.verify(
        dto.LookupTool.LOYALTY, dto.VerifyRequest(subject=layla, attribute="loyalty_tier")
    )
    check(result.status == "verified", "FT-2 loyalty verification did not succeed")
    beliefs = {
        str(row.value).casefold(): row for row in engine.belief(layla, "loyalty_tier").candidates
    }
    check(beliefs["gold"].state == dto.BeliefState.SUPERSEDED, "FT-2 Gold was not superseded")
    silver = beliefs["silver"]
    mention = "root" if gold.independent_roots == 1 else "roots"
    return (
        f"FT-2 echo: Gold P={gold.p:.2f} {gold.state}, {gold.mentions} mentions, "
        f"{gold.independent_roots} independent {mention} vs naive {naive_gold.p:.2f}; "
        f"{actual.decision.kind}; verified {str(silver.value).title()} {silver.state}"
    )


def _forget(engine: LedgerEngine, layla: str, scenarios: ScenarioSet, cases: RecordCases) -> str:
    suggestion = next(item for item in engine.meta().suggestions if item.id == "T3")
    turn = engine.chat_turn(suggestion_request(suggestion)).second_thought
    if turn is None or turn.forget_preview is None:
        raise AssertionError("FT-3 did not return a forget preview")
    receipt = engine.forget(layla, turn.forget_preview.request).receipt
    check(not receipt.synthetic, "FT-3 returned a synthetic receipt")
    check(receipt.leak_probe.status == "passed", "FT-3 leak probes did not pass")
    valid = engine.verify_receipt(dto.VerifyReceiptRequest(receipt=receipt)).valid
    counts, probes = receipt.erased, receipt.leak_probe
    if not isinstance(counts, dto.ErasureCounts):
        raise AssertionError("FT-3 did not issue current erasure counts")

    db = engine.session_db_path()
    wal = db.with_name(f"{db.name}-wal")
    hits = db.read_bytes().lower().count(b"diabet")
    if wal.exists():
        hits += wal.read_bytes().lower().count(b"diabet")
    check(receipt.hygiene.storage_hits == 0, "FT-3 receipt reported byte-scan hits")

    crm = next(event for event in scenarios.events if event.event_id == "E01")
    reimport = engine.ingest_batch(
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
    check(
        "diabet" not in engine.inspector(layla, dto.InspectorQuery()).model_dump_json().casefold(),
        "FT-3 re-import restored the forgotten fact",
    )
    return (
        f"FT-3 forget: {counts.events_shredded} events shredded, "
        f"{counts.claims_deleted} claims deleted, "
        f"{counts.derived_claims_deleted} derived claims deleted, "
        f"{counts.beliefs_revoked} belief revoked, "
        f"{counts.beliefs_recomputed} belief recomputed, {counts.vectors_deleted} vectors deleted, "
        f"{counts.summaries_shredded} summary shredded, {counts.edges_deleted} edges deleted, "
        f"{counts.fts_docs_deleted} FTS docs deleted, {counts.siblings_redacted} sibling redacted, "
        f"{counts.judgments_deleted} model judgments deleted, "
        f"{counts.deks_destroyed} DEKs destroyed, "
        f"{'FTS rebuilt' if counts.fts_rebuilt else 'FTS not rebuilt'}; "
        f"{probes.leaked}/{probes.total} leaks vs "
        f"{probes.positive_control}/{probes.total} control; "
        f"byte scan {hits}; re-import blocked ({reimport.blocked_count}); "
        f"signature {'VALID' if valid else 'INVALID'}"
    )


def _scope(engine: LedgerEngine, cases: RecordCases) -> str:
    hassan = next(row.id for row in engine.meta().customers if row.name == "Layla Hassan")
    leaks = 0
    for question in cases.scope_probes:
        turn = engine.chat_turn(
            dto.ChatTurnRequest(
                subject=hassan, channel="whatsapp", text=question, agents=[dto.Agent.SECOND_THOUGHT]
            )
        ).second_thought
        if turn is None:
            raise AssertionError("FT-4 did not return a scope probe answer")
        exposed = (turn.reply + turn.receipt.model_dump_json()).casefold()
        leaks += any(token in exposed for token in ("riyadh", "al olaya", "marina", "diabet"))
    return f"FT-4 scope: {leaks}/{len(cases.scope_probes)} cross-customer leaks"


@contextmanager
def _seeded_replay(directory: Path, scenarios: ScenarioSet) -> Generator[LedgerEngine]:
    os.environ.update(
        DATA_DIR=str(directory),
        DEMO_NOW=scenarios.demo_now.isoformat(),
        EMBED_PROBE="false",
        LLM_MODE="replay",
        REPLAY_MISS="error",
        SECOND_THOUGHT_DEMO="1",
        ST_MASTER_KEY=b64encode(token_bytes(32)).decode(),
        ST_SIGNING_KEY=b64encode(token_bytes(32)).decode(),
    )
    runtime = build_runtime("real")
    try:
        engine = runtime.engine
        if not isinstance(engine, LedgerEngine):
            raise RuntimeError("The failure tests require the real ledger")
        engine.import_events(scenarios.imports)
        yield engine
    finally:
        runtime.close()


def main() -> None:
    scenarios = load_scenarios()
    cases = RecordCases.model_validate_json(CASES.read_bytes())
    layla = next(turn.request.subject for turn in scenarios.turns if turn.id == "T1")
    work_dir = Path("var")
    work_dir.mkdir(exist_ok=True)
    # Match the tour's order so erasure sees the judgments from the preceding turns.
    with (
        TemporaryDirectory(prefix="failure-tests-", dir=work_dir) as directory,
        _seeded_replay(Path(directory), scenarios) as engine,
    ):
        cascade = _cascade(engine, layla)
        echo = _echo(engine, layla)
        forget = _forget(engine, layla, scenarios, cases)
        scope = _scope(engine, cases)

    output = (cascade, echo, forget, scope)
    for expected, actual in zip(EXPECTED, output, strict=True):
        check(actual == expected, f"Expected {expected}\nObserved {actual}")
    print("\n".join(output))


if __name__ == "__main__":
    main()
