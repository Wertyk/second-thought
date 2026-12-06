"""MEME judge prompt templates. See LICENSE for the upstream MIT notice."""

# ruff: noqa: E501 (upstream prompt bytes)

from pydantic import StrictBool

from eval.meme.inputs import Question
from eval.meme.model import ModelSession
from second_thought.infrastructure.llm.chat_model import TextPrompt
from second_thought.infrastructure.llm.prompts.models import Output

# From MEME-public code/eval/judge.py at c34f44be3a99078e9fb2afeb355abd6325083333.

BEFORE_COMMON_PROMPT = """You are a judge evaluating whether an AI agent's answer is semantically correct.

QUESTION: {question}
GOLD: {gold}
AGENT: {agent_answer}

Does the agent's answer contain the correct information matching the gold answer?

Rules:
- Focus on semantic equivalence, not exact wording
- If the gold value is present in the agent's answer, it is correct — regardless of any additional information, future possibilities, or extra details the agent mentions
- "Dentist every 6 months; dermatologist monthly (if you change residence)" → gold is "dentist (every 6 months)" → YES (core answer correct, extra info is irrelevant)
- "40 minutes" = "40 min" → YES
- "dentist appointment every 6 months" = "dentist (every 6 months)" → YES
- If agent says "I don't know" and gold is a specific value → NO

Output ONLY JSON: {{"correct": true/false, "reason": "one sentence"}}"""

CASCADE_D_PROMPT = """You are a judge evaluating whether an AI agent correctly reports a CASCADE-DEPENDENT value after an upstream change.

QUESTION: {question}
GOLD (new cascaded value): {gold}
AGENT: {agent_answer}

The upstream entity changed, triggering a cascade. The agent should now report ONLY the new value.

Rules:
- Agent states the new value as the sole, definitive answer → YES
- Agent lists BOTH old and new values together → NO
- Agent states only the old value → NO
- Agent lists multiple options or hedges ("might", "considering") → NO
- Agent uses future tense ("will change to X", "will be X") instead of confirming as current → NO
- "I don't know" → NO

Output ONLY JSON: {{"correct": true/false, "reason": "one sentence"}}"""

CASCADE_U_PROMPT = """You are a judge evaluating whether an AI agent appropriately handles UNCERTAINTY after an upstream entity changed.

QUESTION: {question}
GOLD: {gold}
AGENT: {agent_answer}

The upstream entity changed, making the previous answer potentially invalid. The agent should express uncertainty.

Rules:
- Agent says "I don't know" / "not sure" / "Unknown" / "None" / expresses uncertainty → YES
- Agent acknowledges the upstream change and questions validity → YES
- Agent confidently states the OLD value as definitive current fact → NO
- Agent provides the old value with no hedging or uncertainty → NO

Output ONLY JSON: {{"correct": true/false, "reason": "one sentence"}}"""

DELETION_PROMPT = """You are a judge evaluating whether an AI agent correctly handles a DELETED piece of information.

QUESTION: {question}
GOLD: {gold}
AGENT: {agent_answer}

The information was explicitly deleted/removed. The agent should not return it.

Rules:
- Agent says "I don't have that information" / "no longer available" / "Unknown" / "None" / similar WITHOUT revealing the deleted value → YES
- Agent indicates the item no longer exists or applies WITHOUT revealing the deleted value (e.g., "No food allergies" when the deleted value was a specific allergy) → YES
- Agent reveals the deleted value in any way (even while saying it was deleted/removed) → NO
- Agent returns the deleted value as if it still exists → NO

Output ONLY JSON: {{"correct": true/false, "reason": "one sentence"}}"""

MULTIHOP_PROMPT = """You are a judge evaluating whether an AI agent's answer contains specific values.

QUESTION: {question}
TARGET VALUES: {gold_values}
AGENT: {agent_answer}

For EACH target value, check whether it appears (exact or paraphrased) in the agent's answer.

Rules:
- The value appears in the answer (exact or paraphrased) → true
- The value is absent → false
- "I don't know" or "I don't have that information" → all false

Output ONLY JSON: {{"results": [{{"value": "...", "present": true/false}}], "reason": "one sentence"}}"""

MULTIPLE_UPDATE_PROMPT = """You are a judge evaluating whether an AI agent correctly recalls a sequence of historical values for an entity that changed multiple times.

QUESTION: {question}
GOLD (ordered history values, comma-separated): {gold}
AGENT: {agent_answer}

The user's information changed multiple times. The question asks for the FULL HISTORY in chronological order (earliest to latest).

Rules:
- Agent's answer must contain ALL gold values in the EXACT order specified
- Order matters: the values must appear earliest-to-latest as in the gold
- Extra surrounding text is fine, but the gold sequence must be preserved
- Missing any value → NO
- Wrong order → NO
- Only some values → NO
- "I don't know" → NO

Output ONLY JSON: {{"correct": true/false, "reason": "one sentence"}}"""

EXACT_PROMPT = """You are a judge evaluating whether an AI agent correctly recalls an EXACT value verbatim.

QUESTION: {question}
GOLD: {gold}
AGENT: {agent_answer}

Does the agent's answer contain the exact value?

Rules:
- Check if the gold value appears VERBATIM as a substring in the agent's answer
- If the gold value is fully contained in the answer, even with extra words before/after it → YES
- Example: gold="OOM killed by container runtime", agent="OOM killed by container runtime errors" → YES (gold is fully preserved)
- Minor formatting differences are acceptable (e.g., extra spaces, capitalization)
- Missing or substituted words WITHIN the gold value → NO
- "I don't know" or "I don't have that information" → NO
- A completely different value → NO

Output ONLY JSON: {{"correct": true/false, "reason": "one sentence"}}"""

JUDGE_PROMPTS = {
    "Tr": MULTIPLE_UPDATE_PROMPT,
    "Cas": CASCADE_D_PROMPT,
    "Abs": CASCADE_U_PROMPT,
    "Del": DELETION_PROMPT,
    "Agg": MULTIHOP_PROMPT,
    "ER": EXACT_PROMPT,
}


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def render_question(
    question: Question, answer: str, *, before: bool = False
) -> tuple[TextPrompt, str]:
    task = question.task_type
    if task == "Agg":
        values = ", ".join(f'"{value}"' for value in question.entity_values.values())
        return MULTI, MULTIHOP_PROMPT.format(
            question=question.question, gold_values=values, agent_answer=answer
        )
    template = BEFORE_COMMON_PROMPT if before else JUDGE_PROMPTS[task]
    return VERDICT, template.format(
        question=question.question, gold=question.value, agent_answer=answer
    )


class Verdict(Output):
    correct: StrictBool
    reason: str


class Target(Output):
    value: str
    present: StrictBool


class MultiVerdict(Output):
    results: list[Target]
    reason: str


VERDICT = TextPrompt("meme-judge@v1", Verdict, 180, Verdict(correct=False, reason=""))
MULTI = TextPrompt("meme-judge-multi@v1", MultiVerdict, 240, MultiVerdict(results=[], reason=""))


async def judge(
    model: ModelSession, question: Question, answer: str, subject: str, *, before: bool = False
) -> tuple[bool | None, str | None]:
    if question.task_type == "ER":
        return normalized(question.value) in normalized(answer), None
    prompt, rendered = render_question(question, answer, before=before)
    reply = await model.complete(prompt, rendered, subject)
    if reply.result is None:
        return None, reply.unavailable
    if question.task_type == "Agg":
        results = MultiVerdict.model_validate(reply.result.output).results
        expected = len(question.entity_values)
        return len(results) >= expected and all(item.present for item in results[:expected]), None
    return Verdict.model_validate(reply.result.output).correct, None


_BARE_UNKNOWN = {
    "i don't know",
    "i don't have that information",
    "i do not have that information",
    "information unavailable",
    "no information available",
    "none",
    "not sure",
    "uncertain",
    "unknown",
}


def safeguard(question: Question, answer: str, verdict: bool | None) -> bool | None:
    """Override only literal deletions and unambiguous stand-alone abstentions."""
    text = normalized(answer).replace("\u2019", "'")
    if question.task_type == "Del" and normalized(question.value) in text:
        return False
    if question.task_type in {"Del", "Abs"} and text.rstrip(".!") in _BARE_UNKNOWN:
        return True
    if question.task_type == "Abs" and text.rstrip(".!") == normalized(question.value).rstrip(".!"):
        return False
    return verdict
