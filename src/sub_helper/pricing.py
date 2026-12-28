from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from sub_helper.utils import json_loads_maybe, number

PRICING_CUTOVER_AT = 1_785_427_200  # 2026-07-31 00:00:00 Asia/Shanghai
_RATE_KEYS = ("input", "cached_input", "output")


def _rate(block: dict[str, Any], *, where: str) -> dict[str, float]:
    missing = [key for key in _RATE_KEYS if key not in block]
    if missing:
        raise ValueError(f"{where} missing {', '.join(missing)}")
    return {key: float(block[key]) for key in _RATE_KEYS}


def _scale(rate: dict[str, float], multiplier: float) -> dict[str, float]:
    return {key: round(value * multiplier, 10) for key, value in rate.items()}


def _gpt_long_rate(rate: dict[str, float]) -> dict[str, float]:
    return {
        "input": round(rate["input"] * 2.0, 10),
        "cached_input": round(rate["cached_input"] * 2.0, 10),
        "output": round(rate["output"] * 1.5, 10),
    }


def _load_model_prices() -> dict[str, Any]:
    path = Path(__file__).with_name("model_prices.toml")
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    fast_multiplier = float(raw["fast_multiplier"])
    specs = list(raw.get("models") or [])
    seen: set[str] = set()
    api_usd: dict[str, dict[str, float]] = {}
    api_long: dict[str, dict[str, float]] = {}
    credits: dict[str, dict[str, float]] = {}
    fast_models: list[str] = []
    long_models: set[str] = set()

    for spec in specs:
        model_id = str(spec.get("id") or "").strip()
        if not model_id or model_id in seen:
            raise ValueError(f"model id must be unique, got {model_id!r}")
        seen.add(model_id)
        match = [str(prefix) for prefix in spec.get("match") or []]
        if not match:
            raise ValueError(f"{model_id} needs match")
        kind = str(spec.get("kind") or "")
        long_kind = str(spec.get("long") or "")
        if long_kind not in ("", "gpt"):
            raise ValueError(f"{model_id} long must be empty or 'gpt'")
        if kind == "image":
            if spec.get("fast") or long_kind:
                raise ValueError(f"{model_id} image rows do not take fast or long")
            for column, table in (("api", api_usd), ("credits", credits)):
                rates = spec.get(column) or {}
                for variant in ("image", "text"):
                    block = rates.get(variant)
                    if not isinstance(block, dict):
                        raise ValueError(f"{model_id} {column}.{variant} is required")
                    table[f"{model_id}:{variant}"] = _rate(block, where=f"{model_id} {column}.{variant}")
            continue
        if kind:
            raise ValueError(f"{model_id} kind must be image")
        api = _rate(spec.get("api") or {}, where=f"{model_id} api")
        credit = _rate(spec.get("credits") or {}, where=f"{model_id} credits")
        api_usd[model_id] = api
        credits[model_id] = credit
        if long_kind == "gpt":
            long_models.add(model_id)
            api_long[model_id] = _gpt_long_rate(api)
        if spec.get("fast"):
            fast_models.append(model_id)
            multiplier = float(spec.get("fast_multiplier", fast_multiplier))
            for table in (api_usd, api_long, credits):
                if model_id in table:
                    table[f"{model_id}:fast"] = _scale(table[model_id], multiplier)

    legacy_api: dict[str, dict[str, float]] = {}
    legacy_credits: dict[str, dict[str, float]] = {}
    legacy_long_api: dict[str, dict[str, float]] = {}
    for spec in raw.get("legacy") or []:
        model_id = str(spec.get("id") or "").strip()
        if model_id not in api_usd:
            raise ValueError(f"legacy {model_id} has no current model")
        legacy_api[model_id] = _rate(spec.get("api") or {}, where=f"legacy {model_id} api")
        legacy_credits[model_id] = _rate(spec.get("credits") or {}, where=f"legacy {model_id} credits")
        if model_id in long_models:
            legacy_long_api[model_id] = _gpt_long_rate(legacy_api[model_id])

    legacy_credit_table = dict(credits)
    legacy_credit_table.update(legacy_credits)
    return {
        "fast_multiplier": fast_multiplier,
        "long_context_tokens": int(raw["long_context_tokens"]),
        "fast_models": tuple(fast_models),
        "specs": specs,
        "api_usd": api_usd,
        "api_long": api_long,
        "credits": credits,
        "legacy_api": legacy_api,
        "legacy_long_api": legacy_long_api,
        "legacy_credits": legacy_credit_table,
    }


_PRICES = _load_model_prices()
FAST_MULTIPLIER = _PRICES["fast_multiplier"]
LONG_CONTEXT_INPUT_TOKENS = _PRICES["long_context_tokens"]
FAST_MODELS = _PRICES["fast_models"]
API_USD_PER_1M: dict[str, dict[str, float]] = _PRICES["api_usd"]
API_LONG_CONTEXT_USD_PER_1M: dict[str, dict[str, float]] = _PRICES["api_long"]
PRICING_CREDITS_PER_1M: dict[str, dict[str, float]] = _PRICES["credits"]
LEGACY_API_USD_PER_1M: dict[str, dict[str, float]] = _PRICES["legacy_api"]
LEGACY_API_LONG_CONTEXT_USD_PER_1M: dict[str, dict[str, float]] = _PRICES["legacy_long_api"]
LEGACY_PRICING_CREDITS_PER_1M: dict[str, dict[str, float]] = _PRICES["legacy_credits"]


def credit_card() -> dict[str, dict[str, float]]:
    return PRICING_CREDITS_PER_1M


def price_fingerprint_fields() -> dict[str, Any]:
    return {
        "long_context_input_tokens": LONG_CONTEXT_INPUT_TOKENS,
        "credits": PRICING_CREDITS_PER_1M,
        "api_usd": API_USD_PER_1M,
        "api_long_context_usd": API_LONG_CONTEXT_USD_PER_1M,
        "legacy_api_long_context_usd": LEGACY_API_LONG_CONTEXT_USD_PER_1M,
        "cutover_at": PRICING_CUTOVER_AT,
    }


def request_service_tier(other: dict[str, Any]) -> str:
    candidates: list[Any] = [other.get("service_tier")]
    for key in ("request", "body", "params"):
        nested = other.get(key)
        if isinstance(nested, str):
            nested = json_loads_maybe(nested)
        if isinstance(nested, dict):
            candidates.append(nested.get("service_tier"))
    for value in candidates:
        text = str(value or "").strip().lower()
        if text:
            return text
    return ""


def is_fast_request(model: str, other: dict[str, Any]) -> bool:
    if model.endswith(":fast") or model.endswith("-fast"):
        return True
    return request_service_tier(other) in {"priority", "fast"}


def base_pricing_key(pricing_key: str) -> str:
    if pricing_key.endswith(":fast"):
        return pricing_key[: -len(":fast")]
    return pricing_key


def _image_or_text(other: dict[str, Any]) -> str:
    request_path = str(other.get("request_path") or "")
    if request_path.startswith("/v1/images/"):
        return "image"
    return "text"


def normalize_model(model_name: str, other: dict[str, Any]) -> str | None:
    model = (model_name or "").strip().lower()
    if not model:
        return None
    upstream = str(other.get("upstream_model_name") or "").strip().lower()
    if upstream:
        model = upstream
    model = model.replace("_", "-")

    if ":" in model and model in PRICING_CREDITS_PER_1M:
        return model
    for spec in _PRICES["specs"]:
        prefixes = [str(prefix) for prefix in spec.get("match") or []]
        if not any(model.startswith(prefix) for prefix in prefixes):
            continue
        model_id = str(spec["id"])
        if spec.get("kind") == "image":
            return f"{model_id}:{_image_or_text(other)}"
        if spec.get("fast"):
            return f"{model_id}:fast" if is_fast_request(model, other) else model_id
        return model_id
    return None


def api_usd_for_row(row: dict[str, Any]) -> float | None:
    pricing_key = str(row.get("pricing_key") or "")
    created_at = int(number(row.get("created_at"), 0.0))
    prices = API_USD_PER_1M if created_at >= PRICING_CUTOVER_AT else {**API_USD_PER_1M, **LEGACY_API_USD_PER_1M}
    price = prices.get(pricing_key)
    if not price:
        return None
    uncached_input = number(row.get("uncached_input_tokens"), 0.0)
    cached_input = number(row.get("cached_input_tokens"), 0.0)
    output = number(row.get("output_tokens"), 0.0)
    if uncached_input + cached_input > LONG_CONTEXT_INPUT_TOKENS:
        long_prices = (
            API_LONG_CONTEXT_USD_PER_1M
            if created_at >= PRICING_CUTOVER_AT
            else LEGACY_API_LONG_CONTEXT_USD_PER_1M
        )
        price = long_prices.get(pricing_key, price)
    return (
        uncached_input * price["input"] / 1_000_000.0
        + cached_input * price["cached_input"] / 1_000_000.0
        + output * price["output"] / 1_000_000.0
    )


def credits_for_row(row: dict[str, Any]) -> float | None:
    pricing_key = str(row.get("pricing_key") or "")
    created_at = int(number(row.get("created_at"), 0.0))
    prices = PRICING_CREDITS_PER_1M if created_at >= PRICING_CUTOVER_AT else LEGACY_PRICING_CREDITS_PER_1M
    price = prices.get(pricing_key)
    if not price:
        return None
    uncached_input = number(row.get("uncached_input_tokens"), 0.0)
    cached_input = number(row.get("cached_input_tokens"), 0.0)
    output = number(row.get("output_tokens"), 0.0)
    return (
        uncached_input * price["input"] / 1_000_000.0
        + cached_input * price["cached_input"] / 1_000_000.0
        + output * price["output"] / 1_000_000.0
    )
