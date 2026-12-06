"""Read one JSON object from model text and report safe repair hints."""

import json
import math
import re
from typing import Annotated

from pydantic import BaseModel, ValidationError, ValidatorFunctionWrapHandler, WrapValidator

_THINK = re.compile(r"<think\b[^>]*>.*?(?:</think\s*>|\Z)", re.I | re.S)
_QUOTED_OR_THINK = re.compile(r'("(?:[^"\\]|\\.)*")|' + _THINK.pattern, re.I | re.S)
_FENCE = re.compile(r"^[ \t]*```(?:json)?[ \t]*$", re.I | re.M)
_TRAILING_COMMA = re.compile(r'("(?:[^"\\]|\\.)*")|,\s*(?=[}\]])', re.S)


class ModelOutputError(ValueError):
    """Contains validation hints, never the submitted text or unknown field names."""


def _object(text: str) -> str:
    text = _FENCE.sub("", _QUOTED_OR_THINK.sub(lambda match: match[1] or "", text))
    depth = 0
    start = 0
    in_string = escaped = False
    for index, character in enumerate(text):
        if not depth:
            if character == "{":
                start = index
                depth = 1
        elif in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if not depth:
                return text[start : index + 1]
    raise ModelOutputError("Expected a complete JSON object.")


def _reject_constant(_value: str) -> None:
    raise ValueError("Non-finite JSON number")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def parse_output[Model: BaseModel](text: str, model: type[Model]) -> Model:
    candidate = _object(text)
    try:
        try:
            data = json.loads(candidate, parse_constant=_reject_constant, parse_float=_finite_float)
        except json.JSONDecodeError:
            cleaned = _TRAILING_COMMA.sub(lambda match: match[1] or "", candidate)
            data = json.loads(cleaned, parse_constant=_reject_constant, parse_float=_finite_float)
    except ValueError, RecursionError:
        raise ModelOutputError("Expected valid JSON syntax.") from None
    try:
        return model.model_validate(data)
    except ValidationError as error:
        # Keep locations and error codes; Pydantic's input/ctx may contain raw data.
        hints = (
            f"{'.'.join(map(str, item['loc'])) or 'object'} ({item['type']})"
            for item in error.errors(include_url=False, include_context=False, include_input=False)
        )
        raise ModelOutputError("; ".join(hints)) from None


def _drop_invalid(value: object, handler: ValidatorFunctionWrapHandler) -> object:
    try:
        return handler(value)
    except ValidationError as error:
        if not isinstance(value, list):
            raise
        locations = [item["loc"] for item in error.errors(include_input=False)]
        bad_indices = {loc[0] for loc in locations if loc and isinstance(loc[0], int)}
        if not bad_indices or any(not loc or loc[0] not in bad_indices for loc in locations):
            raise
        return handler([item for index, item in enumerate(value) if index not in bad_indices])


type Items[T] = Annotated[list[T], WrapValidator(_drop_invalid)]
