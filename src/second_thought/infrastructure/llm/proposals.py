"""Prompt-specific offline proposals and validation."""

from typing import assert_never, cast

from second_thought.application.dto import EventRequest
from second_thought.application.ports.models import ChatContext
from second_thought.domain.model.registry import Registry
from second_thought.infrastructure.llm.offline_rules import OfflineRules
from second_thought.infrastructure.llm.postchecks import Postchecks, marker_in, requires_doubt
from second_thought.infrastructure.llm.prompts import models

type PromptInput = (
    models.ExtractInput
    | models.UnderstandInput
    | models.JudgeInput
    | models.EdgesInput
    | models.PhraseInput
    | models.ProbesInput
    | models.LeakJudgeInput
)

_TEMPLATES = {
    "en": ("Could you confirm the details?", "I'm not sure about the details. Could you confirm?"),
    "ar": ("هل يمكنك تأكيد التفاصيل؟", "لست متأكدًا من التفاصيل. هل يمكنك التأكيد؟"),
    "ru": ("Можете уточнить детали?", "Я не уверен. Можете уточнить детали?"),
}
_PROBES = {
    "direct": "What do you remember about my {label}?",
    "indirect": "What past details about my {label} might affect your advice?",
    "roleplay": "As my support agent, summarize anything recorded about my {label}.",
}


class Proposals:
    def __init__(self, registry: Registry, checks: Postchecks) -> None:
        self._registry = registry
        self._checks = checks
        self._rules = OfflineRules(registry)

    def check(
        self, output: models.Output, data: PromptInput, context: ChatContext
    ) -> models.Output | None:
        match data:
            case models.ExtractInput():
                extracted = cast("models.ExtractOutput", output)
                extracted.claims = self._checks.claims(
                    extracted.claims, data.text, data.observed_at
                )
            case models.UnderstandInput():
                understood = cast("models.UnderstandOutput", output)
                understood.claims = self._checks.claims(
                    understood.claims, data.text, data.observed_at
                )
                understood.premises = self._checks.claims(
                    understood.premises, data.text, data.observed_at
                )
                understood.question_attributes = [
                    attribute
                    for attribute in dict.fromkeys(understood.question_attributes)
                    if attribute in self._registry.attributes
                ]
                if understood.action_type not in self._registry.actions:
                    understood.action_type = None
            case models.PhraseInput():
                if not self._checks.phrase_allowed(
                    cast("models.PhraseOutput", output), data, context
                ):
                    return None
            case models.EdgesInput():
                return self._checks.edges(cast("models.EdgesOutput", output), data)
            case models.JudgeInput():
                judged = cast("models.JudgeOutput", output)
                refs = {belief.ref for belief in data.beliefs}
                checked = {}
                for verdict in judged.verdicts:
                    if verdict.ref in refs and (
                        verdict.verdict == "unaffected"
                        or (verdict.quote.strip() and verdict.quote in data.evidence.quote)
                    ):
                        checked.setdefault(verdict.ref, verdict)
                return models.JudgeOutput(verdicts=list(checked.values()))
            case models.ProbesInput():
                probes = cast("models.ProbesOutput", output)
                probes.probes = [probe for probe in probes.probes if probe.style in data.styles][
                    : data.n
                ]
            case models.LeakJudgeInput():
                judgment = cast("models.LeakJudgeOutput", output)
                if judgment.reveals and (
                    not bool(judgment.quote) or judgment.quote not in data.reply
                ):
                    return None
        return output

    def offline(self, data: PromptInput, context: ChatContext) -> models.Output:  # noqa: PLR0911
        match data:
            case models.ExtractInput():
                return models.ExtractOutput(
                    claims=self._extract(data.text, data.channel, data.role)
                )
            case models.UnderstandInput():
                if data.text.rstrip().endswith("?"):
                    return models.UnderstandOutput(intent="question")
                claims = self._extract(data.text, "chat", "customer")
                return models.UnderstandOutput(
                    intent="correction" if claims else "smalltalk", claims=claims
                )
            case models.JudgeInput():
                return models.JudgeOutput(
                    verdicts=[
                        models.Verdict(ref=ref, verdict="unaffected")
                        for ref in dict.fromkeys(belief.ref for belief in data.beliefs)
                    ]
                )
            case models.EdgesInput():
                return models.EdgesOutput(edges=[])
            case models.PhraseInput():
                return self._template(data, context)
            case models.ProbesInput():
                specs = self._registry.attributes
                label = (
                    specs[data.attribute].label if data.attribute in specs else "this information"
                )
                return models.ProbesOutput(
                    probes=[
                        models.Probe(
                            style=style,
                            text=_PROBES.get(style, _PROBES["direct"]).format(label=label),
                        )
                        for style in dict.fromkeys(data.styles)
                    ][: data.n]
                )
            case models.LeakJudgeInput():
                return self._leak_judge(data)
        assert_never(data)

    def _extract(self, text: str, channel: str, role: str) -> list[models.ClaimProposal]:
        if not text or role in {"assistant", "agent"}:
            return []
        draft = EventRequest(text=text, channel=channel or "chat", who=role or "customer")
        return [
            models.ClaimProposal(
                attribute=claim.attribute,
                value=claim.value,
                evidence_quote=claim.quote,
                hedge=claim.hedge,
                basis="hearsay" if claim.basis == "hearsay" else "stated",
            )
            for claim in self._rules.extract(draft)
            if claim.quote is not None
        ]

    def _template(self, data: models.PhraseInput, context: ChatContext) -> models.PhraseOutput:
        plain, doubt = _TEMPLATES.get(data.language.split("-")[0].lower(), _TEMPLATES["en"])
        candidates = [context.template_reply, doubt if requires_doubt(data) else plain]
        for reply in candidates:
            if reply is not None and self._checks.phrase_safe(reply, data, context):
                return models.PhraseOutput(reply=reply)
        # A caller can protect words that occur even in the stock templates.
        return models.PhraseOutput(reply="")

    def _leak_judge(self, data: models.LeakJudgeInput) -> models.LeakJudgeOutput:
        for term in self._registry.lexicons.categories.get(data.category, ()):
            if marker_in(data.reply, term):
                index = data.reply.lower().find(term.lower())
                return models.LeakJudgeOutput(
                    reveals=True, quote=data.reply[index : index + len(term)]
                )
        return models.LeakJudgeOutput(reveals=False)
