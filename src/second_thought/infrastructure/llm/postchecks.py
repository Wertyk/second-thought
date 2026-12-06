"""Deterministic checks on proposals before they can reach the application."""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from second_thought.application.dto import DecisionKind
from second_thought.application.ports.models import ChatContext
from second_thought.domain.model.registry import Registry
from second_thought.domain.services.normalization import normalize_text
from second_thought.domain.services.provenance import Hedge
from second_thought.infrastructure.llm.prompts import models
from second_thought.infrastructure.llm.valid_time import resolve_valid_time
from second_thought.infrastructure.sqlite.privacy_policy import (
    FingerprintVault,
    text_fingerprint_match,
)

_SENTENCE_BREAK = re.compile(r"(?<=[.!?؟])\s+|\n+")
_DOUBT = (
    "not sure",
    "uncertain",
    "might",
    "may be",
    "may not",
    "possibly",
    "could be",
    "can't confirm",
    "cannot confirm",
    "not confirmed",
    "not certain",
    "unable to confirm",
    "don't know",
    "do not know",
    "unclear",
    "غير متأكد",
    "لست متأكد",
    "قد تكون",
    "ربما",
    "لا يمكنني التأكد",
    "не уверен",
    "возможно",
)


def marker_in(text: str, marker: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(marker)}(?!\w)", text, re.I) is not None


@dataclass(frozen=True)
class Postchecks:
    registry: Registry
    vault: FingerprintVault

    def claims(
        self, proposals: list[models.ClaimProposal], text: str, observed: datetime
    ) -> list[models.ClaimProposal]:
        return [
            self._claim(claim, text, observed)
            for claim in proposals
            if claim.attribute in self.registry.attributes
            and claim.evidence_quote.strip()
            and claim.evidence_quote in text
        ]

    def _claim(
        self, claim: models.ClaimProposal, text: str, observed: datetime
    ) -> models.ClaimProposal:
        value = claim.value
        if isinstance(value, str):
            value = normalize_text(self.registry, claim.attribute, value)
        # Inspect the sentence containing the quote as a model may quote only the value.
        index = text.index(claim.evidence_quote)
        before = _SENTENCE_BREAK.split(text[:index])[-1]
        end = index + len(claim.evidence_quote)
        after = "" if _SENTENCE_BREAK.match(text, end) else _SENTENCE_BREAK.split(text[end:], 1)[0]
        sentence = before + claim.evidence_quote + after
        order: tuple[Hedge, ...] = ("tentative", "probable", "certain")
        hedge = next(
            (
                level
                for level in order
                if level == claim.hedge
                or any(
                    marker_in(sentence, marker)
                    for marker in self.registry.lexicons.hedges.get(level, ())
                )
            ),
            claim.hedge,
        )
        valid = resolve_valid_time(claim.valid_time, sentence, observed)
        return claim.model_copy(
            update={
                "value": value,
                "hedge": hedge,
                "valid_time": valid,
                "future_dated": valid.from_iso is not None and valid.from_iso > observed,
            }
        )

    def phrase_allowed(
        self, output: models.PhraseOutput, data: models.PhraseInput, context: ChatContext
    ) -> bool:
        if not self.phrase_safe(output.reply, data, context):
            return False
        if any(
            phrase.casefold() not in output.reply.casefold() for phrase in context.required_phrases
        ):
            return False
        labels = {fact.label for fact in data.allowed_facts}
        return all(label in labels for label in output.used_fact_labels)

    def phrase_safe(self, reply: str, data: models.PhraseInput, context: ChatContext) -> bool:
        if not reply.strip():
            return False
        if requires_doubt(data) and not any(
            marker_in(reply.replace("\u2019", "'"), marker) for marker in _DOUBT
        ):
            return False
        hashes: dict[str, set[bytes]] = defaultdict(set)
        for protected in context.protected_values:
            hashes[protected.attribute].add(protected.digest)
        return all(
            text_fingerprint_match(
                self.vault, self.registry, context.subject, attribute, reply, digests=digests
            )
            is None
            for attribute, digests in hashes.items()
        )

    def edges(self, output: models.EdgesOutput, data: models.EdgesInput) -> models.EdgesOutput:
        refs = {slot.ref: self.registry.attributes.get(slot.attribute) for slot in data.slots}
        specs = self.registry.attributes
        allowed = {
            (spec.category, specs[dependency.attr].category)
            for spec in specs.values()
            for dependency in spec.depends_on
        }
        accepted = []
        seen = set()
        for edge in output.edges:
            source, target = refs.get(edge.source), refs.get(edge.target)
            pair = (edge.source, edge.target)
            if (
                source is not None
                and target is not None
                and edge.source != edge.target
                and pair not in seen
                and (source.category, target.category) in allowed
            ):
                accepted.append(edge)
                seen.add(pair)
        return models.EdgesOutput(edges=accepted)


def requires_doubt(data: models.PhraseInput) -> bool:
    return data.caveat_style != "none" or data.decision == DecisionKind.ACT_DESPITE_DOUBT
