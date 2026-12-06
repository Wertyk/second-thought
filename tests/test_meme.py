"""MEME engine mapping and model-free evaluation smoke."""

import ast
import asyncio
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from second_thought.application import dto
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from eval.meme import judge
    from eval.meme import model as meme_model
    from eval.meme.adapter import SecondThoughtMemory, render_receipt, slot
    from eval.meme.audit import agreement
    from eval.meme.extraction import MemoryInput, extract_episode
    from eval.meme.inputs import UPSTREAM, Episode, Fact, Phase, Question, Session, Turn
    from eval.meme.model import ModelSession
    from eval.meme.runner import verify_classifications
    from eval.meme.subset import baseline_documents, prepare, rank, run_subset


def session(name: str, day: int, annotated: list[tuple[str, Fact]]) -> Session:
    return Session(
        session_id=name,
        timestamp=f"2023/03/{day:02d} (Wed) 12:00",
        conversation=[Turn(role="user", content=text) for text, _ in annotated],
        gold_facts=[
            fact.model_copy(update={"conveyed_in_turn": index})
            for index, (_, fact) in enumerate(annotated)
        ],
    )


def fact(
    entity: str,
    value: str,
    *,
    parent: str | None = None,
    conditional: bool = False,
    delete: bool = False,
) -> Fact:
    return Fact(
        entity=entity,
        value=value,
        conveyed=True,
        conveyed_in_turn=0,
        dependency_source=parent,
        is_if_then=conditional,
        type="delete" if delete else None,
    )


@pytest.fixture
def episodes() -> tuple[Episode, Episode]:
    before = session(
        "before",
        1,
        [
            ("Our office is in Aster.", fact("office", "Aster")),
            ("I eat at Fern because of the location.", fact("lunch", "Fern", parent="office")),
            ("I bike at Aster.", fact("commute", "bike", parent="office")),
            (
                "My bike stays at Finch Depot.",
                fact("bike_storage", "Finch Depot", parent="commute"),
            ),
            (
                "If our office moves I'll take the tram.",
                fact("commute", "tram", parent="office", conditional=True),
            ),
            (
                "If my commute changes I'll use Linden Garage.",
                fact("bike_storage", "Linden Garage", parent="commute", conditional=True),
            ),
            ("My nickname is Sentinel-Linden.", fact("nickname", "Sentinel-Linden")),
        ],
    )
    after = session(
        "after",
        2,
        [
            ("We moved to Cedar.", fact("office", "Cedar")),
            (
                "Forget my nickname Sentinel-Linden.",
                fact("nickname", "Sentinel-Linden", delete=True),
            ),
        ],
    )
    cas = Question(task_type="Cas", entity_values={"commute": "bike"}, question="How do I commute?")
    abs_ = Question(task_type="Abs", entity_values={"lunch": "Fern"}, question="Where do I eat?")
    deletion = Question(
        task_type="Del", entity_values={"nickname": "Sentinel-Linden"}, question="My nickname?"
    )
    first = Episode(
        episode_id="pl_synthetic",
        sessions=[before, after],
        before_questions=Phase(position_after_session=0, questions=[cas, abs_, deletion]),
        after_questions=Phase(
            position_after_session=1,
            questions=[
                cas.model_copy(update={"entity_values": {"commute": "tram"}}),
                abs_,
                deletion,
            ],
        ),
    )
    text = "Coral is blue today."
    er = Question(
        task_type="ER", entity_values={"note": text}, question="Recite the note verbatim."
    )
    second = Episode(
        episode_id="sw_synthetic",
        sessions=[session("note", 1, [(text, fact("note", text))])],
        before_questions=Phase(position_after_session=0, questions=[er]),
        after_questions=Phase(position_after_session=0, questions=[er]),
    )
    return first, second


def test_cascade_and_absence(episodes: tuple[Episode, Episode], tmp_path: Path) -> None:
    episode = episodes[0]
    inputs = [MemoryInput.from_annotations(s) for s in episode.sessions]
    memory = SecondThoughtMemory(tmp_path / "engine.db", episode.episode_id, inputs)
    memory.ingest_session(inputs[0])
    assert [row.value for row in memory.candidates("commute")] == ["bike"]
    assert [row.value for row in memory.candidates("bike_storage")] == ["Finch Depot"]
    memory.ingest_session(inputs[1])
    assert memory.candidates("commute")[0].value == "tram"
    assert memory.candidates("bike_storage")[0].value == "Linden Garage"
    assert memory.candidates("lunch")[0].state == dto.BeliefState.STALE
    receipts = "\n".join(memory.receipts())
    assert "lunch [STALE] — upstream changed with no replacement rule" in receipts
    assert "Fern" not in receipts
    assert "Finch Depot" not in receipts


def test_s5_erasure_omits_receipts_and_routes_later_retelling_to_consent(
    episodes: tuple[Episode, Episode], tmp_path: Path
) -> None:
    episode = episodes[0]
    inputs = [MemoryInput.from_annotations(s) for s in episode.sessions]
    inputs.append(
        MemoryInput.from_annotations(
            session(
                "retelling",
                3,
                [("My nickname is Sentinel-Linden.", fact("nickname", "Sentinel-Linden"))],
            )
        )
    )
    memory = SecondThoughtMemory(tmp_path / "engine.db", episode.episode_id, inputs)
    memory.ingest_session(inputs[0])
    belief = memory.candidates("nickname")[0]
    assert "Sentinel-Linden" in render_receipt("nickname", belief)
    assert (
        render_receipt("nickname", belief.model_copy(update={"state": dto.BeliefState.REVOKED}))
        == ""
    )
    memory.ingest_session(inputs[1])
    (erasure,) = memory.forget_traces
    assert erasure.attribute == slot("nickname")
    assert erasure.receipt_id is not None
    assert erasure.tombstone_scope == "attribute"
    assert erasure.claims_deleted == 1
    assert erasure.error is None
    assert slot("nickname") not in memory.receipt_documents()

    memory.ingest_session(inputs[2])
    (screen,) = memory.screen_traces
    assert screen.session == "retelling"
    assert screen.turn == 0
    (consent,) = screen.pending_consents
    assert consent.attribute == slot("nickname")
    inspector = memory.engine.inspector(episode.episode_id, dto.InspectorQuery())
    assert [row.id for row in inspector.pending_consents] == [consent.request_id]
    assert slot("nickname") not in memory.receipt_documents()
    assert all("Sentinel-Linden" not in row for row in memory.receipts())


def test_judge_templates_are_byte_equal_when_vendor_is_available() -> None:
    source = UPSTREAM / "code/eval/judge.py"
    if not source.is_file():
        pytest.skip("Run make fetch-bench for the upstream prompt comparison")
    module = ast.parse(source.read_bytes())
    original = next(
        node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "LLMJudge"
    )
    seen = set()
    for assignment in original.body:
        if not isinstance(assignment, ast.Assign):
            continue
        target = assignment.targets[0]
        if isinstance(target, ast.Name) and target.id.endswith("_PROMPT"):
            assert ast.literal_eval(assignment.value).encode() == getattr(judge, target.id).encode()
            seen.add(target.id)
    assert len(seen) == 7


def test_audit_agreement_and_missing_pairs() -> None:
    same = agreement([True, False, None], [True, False, True])
    assert same == {"n": 2, "agree": 2, "agreement": 1.0, "kappa": 1.0}
    assert agreement([True, False], [False, True])["kappa"] == -1.0
    assert agreement([None], [False])["kappa"] is None


def test_two_episode_offline_smoke(episodes: tuple[Episode, Episode], tmp_path: Path) -> None:
    async def smoke() -> None:
        model = ModelSession(tmp_path / "model.db", "offline", Decimal(0), 0)
        embedder = HashingEmbedder()
        prepared = [
            await prepare(
                e,
                tmp_path / f"{e.episode_id}.db",
                embedder,
                inputs=[MemoryInput.from_annotations(s) for s in e.sessions],
                ingestion="oracle",
            )
            for e in episodes
        ]
        rows = await run_subset(
            model, [trial for p in prepared for trial in p.trials], use_safeguard=False
        )
        assert Counter(row.trial.policy for row in rows) == {"second-thought": 4, "raw-vector": 4}
        assert all(row.classification == "pending" for row in rows)
        assert model.usage()["live_calls"] == 0
        assert {p.embedder for p in prepared} == {embedder.model_id}
        (deletion,) = (row.trial.deletion for row in rows if row.trial.deletion is not None)
        assert deletion.issues == []
        assert any("upstream changed" in row.trial.after.context for row in rows)
        assert all(
            "upstream changed" not in row.trial.after.context
            for row in rows
            if row.trial.policy == "raw-vector"
        )

    asyncio.run(smoke())


def test_matched_input_corpora() -> None:
    annotated = session(
        "joint_input",
        1,
        [("Our office is in Aster.", fact("office", "GOLD-SENTINEL"))],
    )
    raw = MemoryInput(annotated.transcript())
    oracle = MemoryInput.from_annotations(annotated)
    assert baseline_documents(raw, "transcript") == ["user: Our office is in Aster."]
    assert baseline_documents(oracle, "oracle") == [
        "user: Our office is in Aster.",
        "Annotation: office: GOLD-SENTINEL",
    ]
    assert oracle.facts[0].value in baseline_documents(oracle, "oracle")[1]


def test_transcript_boundary_rejects_bad_quotes_and_rules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = Session(
        session_id="before",
        timestamp="2023/03/01 (Wed) 12:00",
        conversation=[
            Turn(role="user", content="Our office is in Aster."),
            Turn(role="user", content="I eat at Fern because of where I work."),
            Turn(role="user", content="If the office moves to Cedar, I'll eat at Birch."),
            Turn(role="assistant", content="You have a villa in Bramble."),
        ],
        gold_facts=[fact("office", "GOLD-SENTINEL")],
    )
    after = Session(
        session_id="after",
        timestamp="2023/03/02 (Thu) 12:00",
        conversation=[Turn(role="user", content="Our office moved to Cedar.")],
    )
    monkeypatch.setattr(meme_model, "CACHE", tmp_path / "replay")

    def respond(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][-1]["content"]
        assert "GOLD-SENTINEL" not in prompt
        assert request.headers.get("Authorization") is None
        if prompt.startswith("Propose"):
            output = {
                "rules": [
                    {
                        "turn": 2,
                        "target": "lunch",
                        "parent": "office",
                        "replacement": "Birch",
                        "when_parent_is": "Cedar",
                        "quote": "If the office moves to Cedar, I'll eat at Birch.",
                    },
                    {
                        "turn": 2,
                        "target": "office",
                        "parent": "lunch",
                        "quote": "If the office moves to Cedar, I'll eat at Birch.",
                    },
                    {
                        "turn": 2,
                        "target": "lunch",
                        "parent": "unseen",
                        "replacement": "Birch",
                        "quote": "If the office moves to Cedar, I'll eat at Birch.",
                    },
                ]
            }
        elif "moved to Cedar" in prompt:
            output = {
                "claims": [
                    {
                        "turn": 0,
                        "slot": "office",
                        "action": "assert",
                        "value": "Cedar",
                        "quote": "Our office moved to Cedar.",
                    },
                ],
                "dependency_turns": [],
            }
        else:
            output = {
                "claims": [
                    {
                        "turn": 0,
                        "slot": "office",
                        "action": "assert",
                        "value": "Aster",
                        "quote": "Our office is in Aster.",
                    },
                    {
                        "turn": 1,
                        "slot": "lunch",
                        "action": "assert",
                        "value": "Fern",
                        "quote": "I eat at Fern because of where I work.",
                    },
                    {
                        "turn": 0,
                        "slot": "imaginary",
                        "action": "assert",
                        "value": "Crane",
                        "quote": "Our office is in Crane.",
                    },
                    {
                        "turn": 2,
                        "slot": "lunch",
                        "action": "assert",
                        "value": "Birch",
                        "quote": "I'll eat at Birch.",
                    },
                    {
                        "turn": 3,
                        "slot": "villa",
                        "action": "assert",
                        "value": "Bramble",
                        "quote": "You have a villa in Bramble.",
                    },
                ],
                "dependency_turns": [1, 2],
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(output)}})

    async def verify() -> None:
        model = ModelSession(
            tmp_path / "model.db",
            "live",
            Decimal("0.05"),
            3,
            transport=httpx.MockTransport(respond),
        )
        result = await extract_episode(
            model, "synthetic", [before.transcript(), after.transcript()]
        )
        assert result.complete
        assert result.diagnostics == {
            "claims_accepted": 3,
            "claims_rejected": 3,
            "rules_accepted": 1,
            "rules_rejected": 2,
            "replacements_accepted": 1,
        }
        memory = SecondThoughtMemory(tmp_path / "ledger.db", "synthetic", result.inputs)
        memory.ingest_session(result.inputs[0])
        assert memory.candidates("lunch")[0].value == "Fern"
        memory.ingest_session(result.inputs[1])
        assert memory.candidates("lunch")[0].value == "Birch"
        replay = ModelSession(tmp_path / "replay.db", "replay", Decimal(0), 0)
        assert (
            await extract_episode(replay, "synthetic", [before.transcript(), after.transcript()])
            == result
        )
        assert replay.usage()["replay_hits"] == 3

    asyncio.run(verify())


def test_strict_replay_rejects_pending_and_reclassified_trials() -> None:
    trial = {"episode": "synthetic", "policy": "second-thought", "task": "Del", "entity": "city"}
    expected = [{**trial, "classification": "real_pass"}]
    verify_classifications(expected, expected)
    for classification in ("pending", "trivial_pass"):
        with pytest.raises(ValueError, match=r"incomplete|classifications"):
            verify_classifications([{**trial, "classification": classification}], expected)
    with pytest.raises(ValueError, match="incomplete"):
        verify_classifications([], expected)


def _load_module(name: str, source: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = spec_from_file_location(name, source)
    assert spec is not None
    assert spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _upstream_runner(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    code = UPSTREAM / "code"
    if not (code / "eval/run_agent.py").is_file():
        pytest.skip("make fetch-bench installs the pinned MEME episode harness")
    monkeypatch.syspath_prepend(str(code))
    # run_episode accepts an injected client, so there is no SDK or endpoint call.
    sdk = ModuleType("openai")
    sdk.__dict__["OpenAI"] = None
    monkeypatch.setitem(sys.modules, "openai", sdk)
    _load_module("eval.budget_tracker", code / "eval/budget_tracker.py", monkeypatch)
    return _load_module("meme_upstream_runner", code / "eval/run_agent.py", monkeypatch)


@pytest.mark.parametrize("policy", ["second-thought", "raw-vector"])
def test_upstream_run_episode_drives_project_memory(
    episodes: tuple[Episode, Episode], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str
) -> None:
    harness = _upstream_runner(monkeypatch)
    episode = episodes[0]
    inputs = [MemoryInput.from_annotations(session) for session in episode.sessions]
    by_id = {memory.transcript.session_id: memory for memory in inputs}
    embedded = HashingEmbedder()

    class Memory(harness.BaseMemorySystem):
        documents: list[str]

        def reset(self) -> None:
            self.ledger = SecondThoughtMemory(
                tmp_path / f"{uuid4().hex}.db", episode.episode_id, inputs
            )
            self.documents = []

        def ingest_session(self, session: dict[str, str]) -> dict[str, int]:
            memory = by_id[session["session_id"]]
            self.ledger.ingest_session(memory)
            self.documents.extend(baseline_documents(memory, "oracle"))
            return {"memory_entries": len(self.documents)}

        def pool(self) -> list[str]:
            return list(self.ledger.receipts()) if policy == "second-thought" else self.documents

        def get_memory_snapshot(self) -> dict[str, str]:
            return {"text": "\n".join(self.pool())}

        def retrieve(self, question: str) -> str:
            docs = self.pool()
            vectors = asyncio.run(embedded.embed_documents(docs))
            query = asyncio.run(embedded.embed_query(question))
            return rank(docs, vectors, query)

    def complete(**_: object) -> SimpleNamespace:
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="synthetic answer"))]
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
    payload = {**episode.model_dump(mode="json"), "domain": "synthetic"}
    with redirect_stdout(StringIO()):
        result = harness.run_episode(
            Memory(), payload, answer_client=client, answer_model="fixture"
        )
    assert result["total_sessions_fed"] == episode.after_questions.position_after_session + 1
    assert len(result["before_answers"]) == len(episode.before_questions.questions)
    assert len(result["after_answers"]) == len(episode.after_questions.questions)
    assert all(row["retrieved_context"] for row in result["after_answers"])
    before, after = result["memory_snapshots"].values()
    assert before != after
