"""Read and validate local YAML fixtures with errors addressed to the data."""

from pathlib import Path

import yaml
from pydantic import TypeAdapter, ValidationError

DATA_VERSION = 1


class DataValidationError(ValueError):
    """A fixture has invalid structure or references."""


def read_yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise DataValidationError(f"{path}: {exc}") from exc


def validate[T](path: Path, adapter: TypeAdapter[T], data: object, key: str = "") -> T:
    try:
        return adapter.validate_python(data, extra="forbid")
    except ValidationError as exc:
        errors = []
        for err in exc.errors(include_url=False, include_context=False, include_input=False):
            location = ".".join(str(part) for part in err["loc"])
            field = ".".join(part for part in (key, location) if part) or "<document>"
            errors.append(f"{path}: {field}: {err['msg']}")
        raise DataValidationError("\n".join(errors)) from exc


def check_version(path: Path, version: object) -> None:
    if type(version) is not int or version != DATA_VERSION:
        raise DataValidationError(f"{path}: version: expected {DATA_VERSION}")
