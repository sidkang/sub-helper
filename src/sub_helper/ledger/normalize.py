from __future__ import annotations

import hashlib
from typing import Any, Iterable

from sub_helper.ledger.constants import (
    API_COST_ALGORITHM_VERSION,
    MODEL_NORMALIZATION_VERSION,
    NEW_API_QUOTA_PER_CODEX_CREDIT,
)
from sub_helper.pricing import (
    PRICING_CREDITS_PER_1M,
    api_usd_for_row,
    base_pricing_key,
    credits_for_row,
    normalize_model,
    price_fingerprint_fields,
)
from sub_helper.utils import json_dumps, json_loads_maybe, number


def is_excluded_source_model(row: dict[str, Any], excluded_prefixes: Iterable[str] = ()) -> bool:
    prefixes = tuple(prefix for prefix in excluded_prefixes if prefix)
    if not prefixes:
        return False
    other = json_loads_maybe(row.get("other"))
    if not isinstance(other, dict):
        other = {}
    for name in (other.get("upstream_model_name"), row.get("model_name")):
        model = str(name or "").strip().lower().replace("_", "-")
        if model and any(model.startswith(prefix) for prefix in prefixes):
            return True
    return False


def _has_unusual_model_ratio(model_name: str, model_ratio: float) -> bool:
    model = model_name.lower()
    expected: set[float] | None = None
    if model.startswith("gpt-5.6-luna"):
        expected = {0.0, 0.5}
    elif model.startswith("gpt-5.6-terra"):
        expected = {0.0, 1.25}
    elif model.startswith("gpt-5.6-sol"):
        expected = {0.0, 2.5}
    return expected is not None and model_ratio not in expected


def pricing_fingerprint() -> str:
    payload = {
        "normalization_version": MODEL_NORMALIZATION_VERSION,
        "api_cost_algorithm_version": API_COST_ALGORITHM_VERSION,
        **price_fingerprint_fields(),
    }
    return hashlib.sha256(json_dumps(payload, sort_keys=True).encode()).hexdigest()


def _price_fields(
    pricing_key: str | None,
    created_at: Any,
    uncached_tokens: float,
    cached_tokens: float,
    output_tokens: float,
) -> dict[str, Any]:
    return {
        "pricing_key": pricing_key,
        "created_at": created_at,
        "uncached_input_tokens": uncached_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": output_tokens,
    }


def scale_usd_to_billed(usd_1x: float | None, billed_credits: float, table_1x_credits: float) -> float | None:
    if usd_1x is None or table_1x_credits <= 0:
        return usd_1x
    return usd_1x * (billed_credits / table_1x_credits)


def normalize_source_row(row: dict[str, Any]) -> dict[str, Any]:
    other_raw = row.get("other")
    other = json_loads_maybe(other_raw)
    other_parse_error = bool(str(other_raw or "").strip()) and not isinstance(other, dict)
    if not isinstance(other, dict):
        other = {}

    source_model_name = str(row.get("model_name") or "")
    upstream_model_name = str(other.get("upstream_model_name") or "")
    model_ratio = number(other.get("model_ratio"), 0.0)
    request_path = str(other.get("request_path") or "")
    prompt_tokens = number(row.get("prompt_tokens"), 0.0)
    input_total = number(other.get("input_tokens_total"), prompt_tokens)
    if input_total <= 0:
        input_total = prompt_tokens
    cached_tokens = number(other.get("cache_tokens"), 0.0)
    cached_tokens = min(max(cached_tokens, 0.0), max(input_total, 0.0))
    uncached_tokens = max(input_total - cached_tokens, 0.0)
    output_tokens = number(row.get("completion_tokens"), 0.0)
    pricing_key = normalize_model(source_model_name, other)
    price_row = _price_fields(
        pricing_key,
        row.get("created_at"),
        uncached_tokens,
        cached_tokens,
        output_tokens,
    )
    credits = credits_for_row(price_row) or 0.0
    base_key = base_pricing_key(pricing_key or "")
    table_1x_row = _price_fields(
        base_key,
        row.get("created_at"),
        uncached_tokens,
        cached_tokens,
        output_tokens,
    )
    table_1x_credits = credits_for_row(table_1x_row) or 0.0
    usd_1x = api_usd_for_row(table_1x_row)

    source_quota_raw = row.get("quota")
    source_quota = number(source_quota_raw, 0.0)
    billing_mode = str(other.get("billing_mode") or "")
    billing_multiplier = 1.0
    billed_credits: float | None = None
    if billing_mode == "tiered_expr" and source_quota_raw is not None:
        group_ratio = number(other.get("group_ratio"), 1.0)
        if group_ratio <= 0:
            group_ratio = 1.0
        billed_credits = source_quota / NEW_API_QUOTA_PER_CODEX_CREDIT / group_ratio
        billing_multiplier = billed_credits / credits if credits > 0 else 1.0
        credits = billed_credits

    is_priced = bool(pricing_key and pricing_key in PRICING_CREDITS_PER_1M)
    stream_status = other.get("stream_status")
    stream_status = str(stream_status.get("status") or "") if isinstance(stream_status, dict) else ""

    normalized = {
        "source_log_id": int(row.get("id") or 0),
        "source_channel_id": int(row.get("channel_id") or row.get("channel") or 0),
        "provider": "codex",
        "created_at": int(row.get("created_at") or 0),
        "user_id": int(row.get("user_id") or 0),
        "username": str(row.get("username") or ""),
        "source_model_name": source_model_name,
        "upstream_model_name": upstream_model_name,
        "model_ratio": float(model_ratio),
        "request_path": request_path,
        "input_tokens": float(input_total),
        "cached_input_tokens": float(cached_tokens),
        "uncached_input_tokens": float(uncached_tokens),
        "output_tokens": float(output_tokens),
        "use_time_seconds": float(number(row.get("use_time"), 0.0)),
        "first_response_ms": float(number(other.get("frt"), 0.0)),
        "is_stream": int(bool(row.get("is_stream"))),
        "stream_status": stream_status,
        "pricing_key": pricing_key or "unknown",
        "source_quota": float(source_quota),
        "billing_mode": billing_mode,
        "billing_multiplier": float(billing_multiplier),
        "credits": float(credits),
        "is_priced": int(is_priced),
        "other_parse_error": int(other_parse_error),
        "unusual_model_ratio": int(_has_unusual_model_ratio(source_model_name, float(model_ratio))),
    }
    if billed_credits is not None:
        normalized["api_usd"] = scale_usd_to_billed(usd_1x, billed_credits, table_1x_credits)
    else:
        normalized["api_usd"] = api_usd_for_row(normalized)
    return normalized
