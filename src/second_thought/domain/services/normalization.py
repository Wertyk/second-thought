"""Canonical forms shared by structured and text extraction."""

from unicodedata import normalize

from second_thought.domain.model.registry import Registry


def clean_text(value: str) -> str:
    return " ".join(normalize("NFKC", value).split())


def normalize_text(registry: Registry, attribute: str, value: str) -> str:
    text = clean_text(value)
    key = text.casefold()
    aliases = registry.lexicons.normalisation.get(attribute)
    if aliases is None:
        return text
    for canonical, variations in aliases.items():
        if key == clean_text(canonical).casefold() or any(
            key == clean_text(variation).casefold() for variation in variations
        ):
            return canonical
    return text


def normalized_key(value: str) -> str:
    return clean_text(value).casefold()
