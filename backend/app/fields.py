"""Request body validation helpers. Everything is typed and length limited."""

from __future__ import annotations

import json

from .errors import ValidationError


def has(payload: dict, key: str) -> bool:
    return key in payload and payload[key] is not None


def text_field(payload: dict, key: str, *, max_length: int, required: bool = False, strip: bool = True) -> str:
    value = payload.get(key)
    if value is None:
        if required:
            raise ValidationError(f"{key} is required")
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{key} must be a string")
    value = value.strip() if strip else value
    if required and not value:
        raise ValidationError(f"{key} must not be empty")
    if len(value) > max_length:
        raise ValidationError(f"{key} must be {max_length} characters or fewer")
    return value


def optional_text(payload: dict, key: str, *, max_length: int) -> str | None:
    if key not in payload or payload[key] is None:
        return None
    return text_field(payload, key, max_length=max_length)


def int_field(payload: dict, key: str, *, minimum: int | None = None, maximum: int | None = None) -> int | None:
    if key not in payload or payload[key] is None or payload[key] == "":
        return None
    value = payload[key]
    if isinstance(value, bool):
        raise ValidationError(f"{key} must be a number")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{key} must be a whole number") from None
    if minimum is not None and number < minimum:
        raise ValidationError(f"{key} must be {minimum} or greater")
    if maximum is not None and number > maximum:
        raise ValidationError(f"{key} must be {maximum} or smaller")
    return number


def float_field(payload: dict, key: str, *, minimum: float | None = None, maximum: float | None = None) -> float | None:
    if key not in payload or payload[key] is None or payload[key] == "":
        return None
    try:
        number = float(payload[key])
    except (TypeError, ValueError):
        raise ValidationError(f"{key} must be a number") from None
    if minimum is not None and number < minimum:
        raise ValidationError(f"{key} must be {minimum} or greater")
    if maximum is not None and number > maximum:
        raise ValidationError(f"{key} must be {maximum} or smaller")
    return round(number, 4)


def bool_field(payload: dict, key: str, default: bool = False) -> bool:
    value = payload.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false", "1", "0"):
        return value.lower() in ("true", "1")
    raise ValidationError(f"{key} must be a boolean")


def string_list_field(payload: dict, key: str, *, max_items: int = 200) -> list:
    value = payload.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{key} must be a list")
    if len(value) > max_items:
        raise ValidationError(f"{key} must contain at most {max_items} items")
    for item in value:
        if not isinstance(item, (str, int)) or isinstance(item, bool):
            raise ValidationError(f"{key} items must be strings or numbers")
    return value


def json_field(payload: dict, key: str, *, max_length: int = 32768) -> str | None:
    """Normalise free-form generation parameters into a JSON string."""
    if key not in payload or payload[key] is None:
        return None
    value = payload[key]
    if isinstance(value, (dict, list)):
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError:
            encoded = json.dumps({"text": stripped}, ensure_ascii=False)
        else:
            encoded = json.dumps(decoded, ensure_ascii=False, sort_keys=True) if isinstance(decoded, (dict, list)) else json.dumps({"text": stripped}, ensure_ascii=False)
    else:
        raise ValidationError(f"{key} must be an object, an array or a string")
    if len(encoded) > max_length:
        raise ValidationError(f"{key} is too large ({max_length} characters max)")
    return encoded
