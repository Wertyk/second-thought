"""Pure restatement matching for protected values and category terms."""

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from second_thought.domain.services.normalization import clean_text, normalized_key

_TEXT_TOKENS = re.compile(r"\w+|[^\w\s]")


@dataclass(frozen=True, slots=True)
class Restatement:
    terms: tuple[str, ...]
    fingerprint: str | None

    def __bool__(self) -> bool:
        return bool(self.terms) or self.fingerprint is not None


def match_restatement(
    text: str,
    terms: Sequence[str] = (),
    *,
    fingerprint_matches: Callable[[str], bool] | None = None,
) -> Restatement:
    """Match normalized whole terms and complete values held as keyed fingerprints."""
    normalized = normalized_key(text)
    matched_terms = tuple(
        term
        for term in terms
        if (key := normalized_key(term))
        for _ in re.finditer(rf"(?<!\w){re.escape(key)}(?!\w)", normalized)
    )
    matched_value = (
        next((span for span in _text_spans(clean_text(text)) if fingerprint_matches(span)), None)
        if fingerprint_matches is not None
        else None
    )
    return Restatement(matched_terms, matched_value)


def lexicon_match(text: str, terms: Sequence[str]) -> str | None:
    return next(iter(match_restatement(text, terms).terms), None)


def _text_spans(text: str) -> Iterator[str]:
    # A tombstone contains no plaintext or word count. Check spans of every length.
    tokens = list(_TEXT_TOKENS.finditer(text))
    for i, start in enumerate(tokens):
        for end in tokens[i:]:
            yield text[start.start() : end.end()]
