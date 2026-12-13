"""Render belief values for replies and receipt text without changing the evidence."""

from pydantic import JsonValue


def _join(parts: list[str]) -> str:
    match parts:
        case []:
            return "nothing listed"
        case [only]:
            return only
        case [first, second]:
            return f"{first} and {second}"
        case _:
            return f"{', '.join(parts[:-1])}, and {parts[-1]}"


def _product(item: dict[str, JsonValue]) -> str:
    product = format_value(item["product"])
    quantity = item.get("quantity")
    count = format_value(quantity) if quantity is not None else ""
    unit = format_value(item["unit"]) if item.get("unit") is not None else ""
    if unit in {"pack", "box"}:
        if count and count != "1":
            unit = "packs" if unit == "pack" else "boxes"
        unit += " of"
    return " ".join(part for part in (count, unit, product) if part)


def format_value(value: JsonValue) -> str:
    if isinstance(value, list):
        return _join([format_value(item) for item in value])
    if isinstance(value, dict):
        if "product" in value and value.keys() <= {"product", "quantity", "unit"}:
            return _product(value)
        return _join(
            [
                format_value(item)
                if key == "items"
                else f"{key.replace('_', ' ')}: {format_value(item)}"
                for key, item in value.items()
            ]
        )
    return str(value)
