"""Canonical forms shared by structured and text extraction."""

import re
from unicodedata import normalize

from second_thought.domain.model.registry import Registry

_ADDRESS_INTRO = re.compile(
    r"^(?:(?:(?:please )?(?:always )?deliver to|"
    r"(?:my |the )?(?:flat|apartment|place|address) (?:in|at|is))(?: |$))+"
)
_ADDRESS_WORDS = re.compile(r"\w+(?:[-/]\w+)*")
_ADDRESS_ABBREVIATIONS = {
    "building": "bldg",
    "apartment": "apt",
    "flat": "apt",
    "road": "rd",
}


def clean_text(value: str) -> str:
    return " ".join(normalize("NFKC", value).split())


def normalize_text(registry: Registry, attribute: str, value: str) -> str:
    text = clean_text(value)
    key = normalized_key(text, attribute=attribute)
    if not key:
        return ""
    aliases = registry.lexicons.normalisation.get(attribute)
    if aliases is None:
        return text
    for canonical, variations in aliases.items():
        if any(
            normalized_key(form, attribute=attribute) == key for form in (canonical, *variations)
        ):
            return canonical
    return text


def normalized_key(value: str, *, attribute: str | None = None) -> str:
    key = clean_text(value).casefold()
    if attribute == "delivery_address":
        # Keep street and unit identifiers. Explicit registry aliases resolve omitted details.
        address = " ".join(_ADDRESS_WORDS.findall(key))
        words = _ADDRESS_INTRO.sub("", address).split()
        return " ".join(_ADDRESS_ABBREVIATIONS.get(word, word) for word in words)
    return key
