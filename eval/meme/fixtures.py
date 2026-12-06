"""Install versioned MEME replay inputs into disposable run storage."""

import gzip
import json
import re
from pathlib import Path
from typing import Literal

BUNDLES = Path("eval/fixtures/meme")
EMBEDDER = "ollama:nomic-embed-text@0a109f422b47"
_KEY = re.compile(r"[a-f0-9]{64}")


def unpack(name: Literal["responses", "embeddings"], destination: Path) -> Path:
    with gzip.open(BUNDLES / f"{name}-v1.json.gz", "rt", encoding="utf-8") as file:
        entries = json.load(file)
    if (
        not isinstance(entries, dict)
        or not entries
        or not all(_KEY.fullmatch(key) for key in entries)
    ):
        raise ValueError(f"Invalid MEME {name} bundle")
    destination.mkdir(parents=True, exist_ok=True)
    for key, entry in entries.items():
        (destination / f"{key}.json").write_text(json.dumps(entry), encoding="utf-8")
    return destination
