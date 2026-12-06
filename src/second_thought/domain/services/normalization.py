"""Canonical forms shared by structured and text extraction."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from unicodedata import normalize

from second_thought.domain.model.registry import Registry
from second_thought.domain.services.provenance import ClaimOrigin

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


def preferred_name_prefix(short: str, long: str) -> bool:
    """A complete token prefix supports the shorter preferred name."""
    return normalized_key(long).startswith(f"{normalized_key(short)} ")


def _preferred_name_aliases(values: Mapping[bytes, str]) -> dict[bytes, bytes]:
    """Project unambiguous expansions onto the shortest attested name.

    An abbreviated name shared by two different full names cannot corroborate
    either expansion. Keys and source payloads remain distinct in the ledger.
    """
    names = {tuple(normalized_key(value).split()): key for key, value in values.items()}
    extended = {name[:end] for name in names for end in range(1, len(name))}
    choices = Counter(
        name[:end] for name in names.keys() - extended for end in range(1, len(name) + 1)
    )
    aliases: dict[bytes, bytes] = {}
    for name, key in names.items():
        for end in range(1, len(name)):
            prefix = name[:end]
            if prefix in names and choices[prefix] == 1:
                aliases[key] = names[prefix]
                break
    return aliases


def preferred_name_projection_keys(
    origins: Sequence[ClaimOrigin],
    values: Mapping[bytes, object],
    now: datetime,
    resolutions: frozenset[str],
) -> dict[bytes, bytes]:
    """Keep distinct validity intervals, denials, and explicit corrections intact."""
    active = [
        claim
        for claim in origins
        if claim.provenance.observed_at <= now
        and claim.provenance.basis != "intent"
        and (claim.valid_from is None or claim.valid_from <= claim.provenance.observed_at)
        and (claim.valid_to is None or now < claim.valid_to)
    ]
    denied = {claim.slot.value_key for claim in active if claim.slot.polarity == -1}
    fixed = {claim.slot.value_key for claim in active if claim.claim_id in resolutions}
    names = {
        claim.slot.value_key: value
        for claim in active
        if claim.slot.polarity == 1 and isinstance(value := values.get(claim.slot.value_key), str)
    }
    return {
        key: prefix
        for key, prefix in _preferred_name_aliases(names).items()
        if key not in denied and prefix not in denied and key not in fixed
    }
