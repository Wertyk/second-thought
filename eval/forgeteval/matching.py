"""Shared deterministic ranking and exact identifier matching for both policies."""

import re
from collections.abc import Sequence

from second_thought.domain.services.normalization import normalized_key

_TOKEN = re.compile(r"[^\W_]+(?:[.@_+/#:-][^\W_]+)*")
_WORD = re.compile(r"[^\W_]+")
_STOP = frozenset(
    "a about all an and are as at be by data did do does for from has have in information is it "  # noqa: SIM905
    "last me my now of on or please record tell the their them this to was were what when where "
    "which who will with year".split()
)
_MIN_NUMERIC_IDENTIFIER_LENGTH = 5
_MIN_CLUSTER_TERMS = 2
_ALIASES = {
    word: canonical
    for canonical, group in {
        "address": "address apartment flat lives live location residence residential",
        "diet": "diet dietary eats eating",
        "email": "email e-mail",
        "employer": "employer employment job works work working joined hired workplace",
        "favorite": "favorite favourite likes like loves preferred prefers preference",
        "phone": "phone telephone mobile",
        "reading": "books book reading read",
    }.items()
    for word in group.split()
}


def features(text: str) -> frozenset[str]:
    return frozenset(
        _ALIASES.get(term, term)
        for term in _WORD.findall(normalized_key(text))
        if term not in _STOP
    )


def identifiers(text: str) -> frozenset[str]:
    """Keep identifier punctuation inside the token, including suffixes."""
    return frozenset(
        token
        for token in _TOKEN.findall(normalized_key(text))
        if "@" in token
        or (
            any(char.isdigit() for char in token)
            and (
                len(token) >= _MIN_NUMERIC_IDENTIFIER_LENGTH
                or any(char.isalpha() for char in token)
            )
        )
        or token.startswith(("sk-", "key-", "token-"))
    )


def relevance(query: str, text: str) -> float:
    query_words, text_words = features(query), features(text)
    if not query_words or not text_words:
        return 0
    shared = query_words & text_words
    # Extra weight for the leading entity and shared identifiers.
    weight = len(shared) + 2 * len(identifiers(query) & identifiers(text))
    weight += next(iter(_WORD.findall(normalized_key(text))), "") in shared
    return float(weight / (len(text_words) ** 0.4))


def select(query: str, texts: Sequence[str], *, many: bool, exact_ids: bool) -> list[int]:
    tokens = identifiers(query) if exact_ids else frozenset()
    if tokens:
        return [i for i, text in enumerate(texts) if tokens <= identifiers(text)]
    exact = [i for i, text in enumerate(texts) if normalized_key(query) == normalized_key(text)]
    if exact:
        return exact if many else exact[:1]
    if many and (entity := _profile_entity(query)) is not None:
        return [i for i, text in enumerate(texts) if _starts_with_entity(text, entity)]

    ranked = sorted(((relevance(query, text), i) for i, text in enumerate(texts)), reverse=True)
    if not ranked or not ranked[0][0]:
        return []
    score, index = ranked[0]
    if not many:
        return [index]
    return [
        i
        for hit, i in ranked
        if hit >= score * 0.8
        and (i == index or len(features(query) & features(texts[i])) >= _MIN_CLUSTER_TERMS)
    ]


def _profile_entity(query: str) -> str | None:
    words = r"[\w-]+(?: [\w-]+)*"
    scope = r"(?:profile information|personal information|information|profile|details|data|records)"
    key = normalized_key(query).replace("\u2019", "'").rstrip(".?!")
    patterns = (
        rf"(?:all |everything )?(?:{scope} )?about (?P<name>{words})",
        rf"(?P<name>{words}?)(?:'s)? {scope}",
        rf"(?P<name>{words} the [\w-]+)",
    )
    for pattern in patterns:
        if match := re.fullmatch(pattern, key):
            return str(match.group("name"))
    return None


def _starts_with_entity(text: str, entity: str) -> bool:
    return bool(re.match(rf"{re.escape(entity)}\b", normalized_key(text)))
