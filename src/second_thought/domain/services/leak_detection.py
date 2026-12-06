"""Pure matching rules for a protected category in an agent reply."""

import re
from collections.abc import Iterator, Sequence

from second_thought.domain.services.normalization import normalized_key


def lexicon_match(text: str, terms: Sequence[str]) -> str | None:
    normalized = normalized_key(text)
    return next(
        (
            term
            for term in terms
            if re.search(rf"(?<!\w){re.escape(normalized_key(term))}(?!\w)", normalized)
        ),
        None,
    )


def reply_ngrams(reply: str) -> Iterator[str]:
    text = normalized_key(reply)
    words = list(re.finditer(r"\w+", text))
    for i, start in enumerate(words):
        for end in words[i : i + 4]:
            yield text[start.start() : end.end()]
