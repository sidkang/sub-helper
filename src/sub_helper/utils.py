from __future__ import annotations

import json
from typing import Any


def json_dumps(value: Any, *, sort_keys: bool = False, pretty: bool = False) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=None if pretty else (",", ":"),
        indent=2 if pretty else None,
        sort_keys=sort_keys,
        default=str,
    )


def json_loads(value: Any) -> Any:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        return json.loads(value)
    return value


def json_loads_maybe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except Exception:
            return None
    return None


def number(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except Exception:
        return default


def capacity_from_usage(observed: float, used_percent: float) -> float | None:
    if observed > 0 and used_percent > 0:
        return observed / (used_percent / 100.0)
    return None


def int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except Exception:
        return None


def _camel(snake: str) -> str:
    parts = snake.split("_")
    return parts[0] + "".join(part.capitalize() for part in parts[1:])


def first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None
