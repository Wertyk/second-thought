"""Resolve a small grammar of quoted dates against the evidence clock."""

import re
from datetime import datetime, time, timedelta

from second_thought.infrastructure.llm.prompts.models import ValidTime

_DAY = timedelta(days=1)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_OFFSETS = {"yesterday": -1, "today": 0, "tomorrow": 1, "أمس": -1, "اليوم": 0, "غدا": 1, "غدًا": 1}
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_RELATIVE = re.compile(
    r"\b(?:(?P<direction>next|last|this) (?P<period>week|month|"
    + "|".join(_WEEKDAYS)
    + r")|in (?P<future>\d{1,3}) days?|(?P<past>\d{1,3}) days? ago|"
    r"day after tomorrow|day before yesterday|today|tomorrow|yesterday|now|اليوم|أمس|غدًا|غدا)\b",
    re.I,
)


def resolve_valid_time(proposal: ValidTime, quote: str, observed: datetime) -> ValidTime:
    # Treat a model-supplied expression as a hint only if it was actually spoken.
    source = proposal.expression if proposal.expression.casefold() in quote.casefold() else ""
    for text in (source, quote):
        if match := _RELATIVE.search(text):
            try:
                return _relative_date(match, observed)
            except OverflowError, ValueError:
                return ValidTime()
        if match := _DATE.search(text):
            try:
                start = datetime.fromisoformat(match[0]).replace(tzinfo=observed.tzinfo)
                return _window(match[0], observed, start, start + _DAY)
            except OverflowError, ValueError:
                continue
    return ValidTime()


def _relative_date(match: re.Match[str], observed: datetime) -> ValidTime:
    term = match[0].lower()
    midnight = datetime.combine(observed.date(), time.min, tzinfo=observed.tzinfo)
    if term == "now":
        return ValidTime(kind="now", expression=match[0], from_iso=observed)
    if direction := match["direction"]:
        shift = {"last": -1, "this": 0, "next": 1}[direction]
        start, end = _period(match["period"].lower(), midnight, shift)
    else:
        offset = _OFFSETS.get(term)
        if offset is None:
            offset = _day_offset(term, match)
        start = midnight + offset * _DAY
        end = start + _DAY
    return _window(match[0], observed, start, end)


def _day_offset(term: str, match: re.Match[str]) -> int:
    if match["future"] is not None:
        return int(match["future"])
    if match["past"] is not None:
        return -int(match["past"])
    return 2 if term == "day after tomorrow" else -2


def _period(period: str, midnight: datetime, shift: int) -> tuple[datetime, datetime]:
    if period == "month":

        def first_month(offset: int) -> datetime:
            year, month = divmod(midnight.year * 12 + midnight.month - 1 + offset, 12)
            return midnight.replace(year=year, month=month + 1, day=1)

        return first_month(shift), first_month(shift + 1)
    if period == "week":
        start = midnight + (shift * 7 - midnight.weekday()) * _DAY
        return start, start + 7 * _DAY
    weekday = _WEEKDAYS.index(period)
    difference = weekday - midnight.weekday()
    if shift > 0:
        difference = difference % 7 or 7
    elif shift < 0:
        difference = -((-difference) % 7 or 7)
    start = midnight + difference * _DAY
    return start, start + _DAY


def _window(expression: str, observed: datetime, start: datetime, end: datetime) -> ValidTime:
    if start > observed:
        return ValidTime(kind="future", expression=expression, from_iso=start, to_iso=end)
    kind = "past" if end <= observed else "now"
    return ValidTime(kind=kind, expression=expression, from_iso=start, to_iso=end)
