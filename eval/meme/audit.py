"""Re-run the published binary judge audit against its human labels."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from eval.meme.inputs import AUDIT_PATH, Episode, Question, Task
from eval.meme.judge import judge, render_question, safeguard
from eval.meme.model import ModelSession

_TASK: dict[str, Task] = {
    "Cascade": "Cas",
    "Absence": "Abs",
    "Deletion": "Del",
    "Exact Recall": "ER",
    "Tracking": "Tr",
    "Aggregation": "Agg",
}
# Keep a single batch in flight when checking daemon availability.
_WORKERS = 3


class AuditRow(BaseModel):
    episode: str
    task: str
    question: str
    gold_answer: str
    system_answer: str
    judge_label: str
    human_label: str


class AuditFile(BaseModel):
    judge_model: str
    n: int
    agreement: int
    cohen_kappa: float
    items: list[AuditRow]


@dataclass(frozen=True)
class Item:
    question: Question
    row: AuditRow


def load_audit(episodes: Sequence[Episode]) -> tuple[AuditFile, list[Item]]:
    audit = AuditFile.model_validate_json(AUDIT_PATH.read_bytes())
    by_id = {episode.episode_id: episode for episode in episodes}
    items = []
    for row in audit.items:
        task = _TASK[row.task]
        # Audit labels display a deletion description or an Absence explanation. Recover
        # the underlying judge inputs from the published episode/question where possible.
        matches = [
            q
            for q in by_id[row.episode].after_questions.questions
            if q.task_type == task and q.question == row.question
        ]
        if len(matches) == 1:
            question = matches[0]
        elif task == "Abs" and (
            match := re.fullmatch(r"Uncertain — previously '(.*)', but .*", row.gold_answer)
        ):
            # The pinned nofiller revision omits two copies of one audit question.
            question = Question(
                task_type=task, entity_values={"audit": match[1]}, question=row.question
            )
        else:
            raise ValueError(f"No unique audit question for {row.episode} {task}")
        items.append(Item(question, row))
    return audit, items


def agreement(
    actual: Sequence[bool | None], expected: Sequence[bool]
) -> dict[str, int | float | None]:
    pairs = [
        (guess, gold) for guess, gold in zip(actual, expected, strict=True) if guess is not None
    ]
    n = len(pairs)
    matches = sum(guess == gold for guess, gold in pairs)
    pp = sum(guess for guess, _ in pairs)
    gp = sum(gold for _, gold in pairs)
    chance = pp * gp + (n - pp) * (n - gp)
    return {
        "n": n,
        "agree": matches,
        "agreement": matches / n if n else None,
        "kappa": (matches * n - chance) / (n * n - chance) if n * n != chance else None,
    }


def audit_plan(items: Sequence[Item]) -> tuple[int, int, int]:
    prompts = [
        render_question(item.question, item.row.system_answer)
        for item in items
        if item.question.task_type != "ER"
    ]
    return (
        len(prompts),
        sum(token_estimate(text) for _, text in prompts),
        sum(prompt.max_tokens for prompt, _ in prompts),
    )


def token_estimate(text: str) -> int:
    return (len(text.encode()) + 3) // 4 + 20


async def run_audit(
    model: ModelSession, audit: AuditFile, items: Sequence[Item]
) -> dict[str, object]:
    async def evaluate(item: Item) -> tuple[bool | None, str | None]:
        return await judge(model, item.question, item.row.system_answer, "audit")

    results = await batches(items, evaluate)
    actual = [verdict for verdict, _ in results]
    expected = [item.row.human_label == "pass" for item in items]
    published = [item.row.judge_label == "pass" for item in items]
    measured = agreement(actual, expected)
    complete = measured["n"] == audit.n
    ratio = measured["agreement"]
    use_safeguard = complete and ratio is not None and ratio < 0.9  # noqa: PLR2004
    adjusted = [
        safeguard(item.question, item.row.system_answer, verdict)
        for item, verdict in zip(items, actual, strict=True)
    ]
    return {
        "status": "complete" if complete else "pending",
        "expected_n": audit.n,
        "deepseek_vs_human": measured,
        "deepseek_vs_gpt4o": agreement(actual, published),
        "gpt4o_vs_human": {"n": audit.n, "agree": audit.agreement, "kappa": audit.cohen_kappa},
        "safeguard_used": use_safeguard,
        "safeguard_vs_human": agreement(adjusted, expected) if use_safeguard else None,
        "usage": model.usage("audit"),
        "unavailable": sorted({reason for _, reason in results if reason is not None}),
        "verdicts": actual,
    }


async def batches[T, R](items: Sequence[T], evaluate: Callable[[T], Awaitable[R]]) -> list[R]:
    outcomes = []
    for offset in range(0, len(items), _WORKERS):
        outcomes.extend(
            await asyncio.gather(*(evaluate(item) for item in items[offset : offset + _WORKERS]))
        )
    return outcomes
