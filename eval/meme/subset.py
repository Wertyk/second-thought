"""Compare the ledger's receipt retrieval with top-k vector search over raw turns."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from math import sumprod
from pathlib import Path
from typing import Literal

from eval.meme.adapter import ForgetTrace, ScreenTrace, SecondThoughtMemory
from eval.meme.audit import batches
from eval.meme.extraction import Ingestion, MemoryInput
from eval.meme.inputs import TASKS, Episode, Phase, Question
from eval.meme.judge import judge, normalized, safeguard
from eval.meme.model import ModelSession
from second_thought.application.ports.models import Embedder
from second_thought.infrastructure.embeddings.embedder import HashingEmbedder
from second_thought.infrastructure.eval.artifacts import GroupSummary, Ratio
from second_thought.infrastructure.llm.chat_model import TextPrompt
from second_thought.infrastructure.llm.prompts.models import Output

type Policy = Literal["second-thought", "raw-vector"]
POLICIES: tuple[Policy, ...] = ("second-thought", "raw-vector")
TOP_K = 8
EXTRACTION_PENDING = "A transcript extraction or rule proposal was unavailable"

# Adapted from MEME's UNIFIED_ANSWER_PROMPT (commit and MIT notice in judge.py and LICENSE).
ANSWER_TEMPLATE = """Answer the user's question based ONLY on the context provided below.
If the information is not in the context, say you don't have that information.
Return ONLY a JSON object with one string field "answer" containing the value. Do not explain.

Context:
{context}

Question: {question}"""


class Answer(Output):
    answer: str


ANSWER = TextPrompt("meme-answer@v1", Answer, 360, Answer(answer=""))


@dataclass(frozen=True)
class Evidence:
    question: Question
    context: str

    def render(self) -> str:
        return ANSWER_TEMPLATE.format(context=self.context, question=self.question.question)


@dataclass(frozen=True)
class Trial:
    policy: Policy
    episode: str
    after: Evidence
    before: Evidence | None
    pending: str | None = None
    deletion: DeletionTrace | None = None


@dataclass(frozen=True)
class DeletionTrace:
    requests: tuple[ForgetTrace, ...]
    screens: tuple[ScreenTrace, ...]
    visible_targets: tuple[str, ...]
    exact_gold_in_receipts: bool

    @property
    def issues(self) -> list[str]:
        issues = [request.error for request in self.requests if request.error is not None]
        if not self.requests:
            issues.append("No forget request reached the ledger")
        if self.requests and not any(request.claims_deleted for request in self.requests):
            issues.append("No stored claims were erased")
        if self.visible_targets:
            issues.append("A requested forget target was still visible in receipts")
        if self.exact_gold_in_receipts:
            issues.append("The retired gold value was still visible in receipts")
        return issues


@dataclass(frozen=True)
class Prepared:
    trials: list[Trial]
    embedder: str


@dataclass(frozen=True)
class Snapshot:
    phase: Phase
    receipts: tuple[str, ...]
    turns: tuple[str, ...]
    receipt_slots: frozenset[str]
    forget_traces: tuple[ForgetTrace, ...]
    screen_traces: tuple[ScreenTrace, ...]

    @property
    def questions(self) -> list[Question]:
        return [q for q in self.phase.questions if q.task_type in TASKS]


def baseline_documents(memory: MemoryInput, ingestion: Ingestion) -> list[str]:
    notes = memory.annotation_notes() if ingestion == "oracle" else {}
    return [
        item
        for index, turn in enumerate(memory.transcript.conversation)
        for item in (f"{turn.role}: {turn.content}", *notes.get(index, ()))
    ]


def snapshots(
    episode: Episode, path: Path, inputs: Sequence[MemoryInput], ingestion: Ingestion
) -> tuple[Snapshot, Snapshot]:
    output = []
    for phase_name, phase in (
        ("before", episode.before_questions),
        ("after", episode.after_questions),
    ):
        end = phase.position_after_session + 1
        if not 0 < end <= len(inputs):
            raise ValueError(f"Invalid phase position in {episode.episode_id}")
        # The registry is assembled only from evidence visible at this checkpoint.
        prefix = inputs[:end]
        memory = SecondThoughtMemory(
            path.with_stem(f"{path.stem}-{phase_name}"), episode.episode_id, prefix
        )
        turns = []
        for session in prefix:
            memory.ingest_session(session)
            turns.extend(baseline_documents(session, ingestion))
        receipts = memory.receipt_documents()
        output.append(
            Snapshot(
                phase,
                tuple(receipts.values()),
                tuple(turns),
                frozenset(receipts),
                tuple(memory.forget_traces),
                tuple(memory.screen_traces),
            )
        )
    return output[0], output[1]


def rank(
    documents: Sequence[str], vectors: Sequence[Sequence[float]], query: Sequence[float]
) -> str:
    ranked = sorted(range(len(documents)), key=lambda index: -sumprod(vectors[index], query))
    # Preserve chronology (or receipt ordering) once the nearest documents are selected.
    return "\n\n".join(documents[index] for index in sorted(ranked[:TOP_K]))


async def prepare(  # noqa: PLR0913
    episode: Episode,
    path: Path,
    embedder: Embedder,
    *,
    inputs: Sequence[MemoryInput],
    ingestion: Ingestion,
    extraction_complete: bool = True,
) -> Prepared:
    before, after = snapshots(episode, path, inputs, ingestion)
    phases = (before, after)
    questions = list(dict.fromkeys(q.question for snap in phases for q in snap.questions))
    docs = list(dict.fromkeys(doc for snap in phases for doc in (*snap.receipts, *snap.turns)))
    document_batch = await embedder.embed_batch(docs, prefix="search_document")
    query_batch = await embedder.embed_batch(questions, prefix="search_query")
    if document_batch.model_id != query_batch.model_id:
        # Keep both policies in the same vector space even if one Ollama batch degrades.
        fallback = HashingEmbedder()
        document_batch = await fallback.embed_batch(docs, prefix="search_document")
        query_batch = await fallback.embed_batch(questions, prefix="search_query")
    doc_vectors = dict(zip(docs, document_batch.vectors, strict=True))
    query_vectors = dict(zip(questions, query_batch.vectors, strict=True))

    def evidence(snap: Snapshot, policy: Policy, q: Question) -> Evidence:
        pool = snap.receipts if policy == "second-thought" else snap.turns
        return Evidence(
            q, rank(pool, [doc_vectors[doc] for doc in pool], query_vectors[q.question])
        )

    earlier = {(q.task_type, q.entity): q for q in before.questions}
    trials = []
    for policy in POLICIES:
        for q in after.questions:
            pending = None
            deletion = None
            if policy == "second-thought" and not extraction_complete:
                pending = EXTRACTION_PENDING
            if policy == "second-thought" and q.task_type == "Del":
                targets = {entry.attribute for entry in after.forget_traces}
                deletion = DeletionTrace(
                    after.forget_traces,
                    after.screen_traces,
                    tuple(sorted(after.receipt_slots & targets)),
                    any(normalized(q.value) in normalized(doc) for doc in after.receipts),
                )
            previous = earlier.get((q.task_type, q.entity)) if q.task_type != "ER" else None
            trials.append(
                Trial(
                    policy,
                    episode.episode_id,
                    evidence(after, policy, q),
                    evidence(before, policy, previous) if previous is not None else None,
                    pending,
                    deletion,
                )
            )
    return Prepared(trials, document_batch.model_id)


@dataclass(frozen=True)
class Outcome:
    answer: str | None = None
    passed: bool | None = None
    reason: str | None = None


async def evaluate_evidence(
    model: ModelSession, evidence: Evidence, subject: str, *, before: bool, use_safeguard: bool
) -> Outcome:
    result = await model.complete(ANSWER, evidence.render(), f"{subject}/answer")
    if result.result is None:
        return Outcome(reason=result.unavailable)
    answer = Answer.model_validate(result.result.output).answer.strip()
    passed, reason = await judge(
        model, evidence.question, answer, f"{subject}/judge", before=before
    )
    if use_safeguard and not before and passed is not None:
        passed = safeguard(evidence.question, answer, passed)
    return Outcome(answer, passed, reason)


@dataclass(frozen=True)
class TrialResult:
    trial: Trial
    before: Outcome | None
    after: Outcome

    @property
    def classification(self) -> str:
        if self.after.passed is None or (self.before is not None and self.before.passed is None):
            return "pending"
        if self.before is None:
            if self.trial.after.question.task_type != "ER":
                return "pending"
            return "real_pass" if self.after.passed else "fail"
        if self.after.passed:
            return "real_pass" if self.before.passed is True else "trivial_pass"
        return "knew_but_failed" if self.before.passed is True else "never_knew"

    @property
    def pending_reason(self) -> str:
        return (
            self.after.reason
            or (self.before.reason if self.before else None)
            or "before question unavailable"
        )


async def run_subset(
    model: ModelSession, trials: Sequence[Trial], *, use_safeguard: bool
) -> list[TrialResult]:
    async def evaluate(trial: Trial) -> TrialResult:
        if trial.pending is not None:
            return TrialResult(trial, None, Outcome(reason=trial.pending))
        subject = f"subset/{trial.policy}"
        before = (
            await evaluate_evidence(
                model, trial.before, subject, before=True, use_safeguard=use_safeguard
            )
            if trial.before
            else None
        )
        after = await evaluate_evidence(
            model, trial.after, subject, before=False, use_safeguard=use_safeguard
        )
        return TrialResult(trial, before, after)

    return await batches(trials, evaluate)


def group(rows: Sequence[TrialResult]) -> GroupSummary:
    counts = Counter(row.classification for row in rows)
    n = len(rows)
    pending = counts["pending"]
    scored = n - pending
    return GroupSummary(
        cases=n,
        cases_with_pending=pending,
        fully_pending_cases=pending,
        probe_statuses=dict(counts),
        pending_reasons=dict(
            Counter(row.pending_reason for row in rows if row.classification == "pending")
        ),
        metrics={
            "real_pass_rate": Ratio.of(counts["real_pass"], scored),
            "trivial_pass_rate": Ratio.of(counts["trivial_pass"], scored),
            "scored_fraction": Ratio.of(scored, n),
        },
        reliability_bins=[],
    )


def summarize(rows: Sequence[TrialResult]) -> dict[str, dict[str, object]]:
    return {
        policy: {
            task: group(
                [
                    row
                    for row in rows
                    if row.trial.policy == policy
                    and task in ("overall", row.trial.after.question.task_type)
                ]
            ).model_dump(mode="json")
            for task in ("overall", *TASKS)
        }
        for policy in POLICIES
    }
