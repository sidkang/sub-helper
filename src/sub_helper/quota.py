from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sub_helper.utils import _camel, first_present, int_or_none, number

SECONDS_PER_DAY = 24 * 60 * 60


@dataclass(frozen=True)
class QuotaInterpretation:
    windows: list[dict[str, Any]]


def interpret_quota_payload(
    body: Mapping[str, Any],
    *,
    auth_index: str,
    fallback_account_id: str | None,
    observed_at: int,
    source_status_code: int,
) -> QuotaInterpretation:
    if not isinstance(body, Mapping):
        raise TypeError("body must be a mapping")
    if not auth_index.strip():
        raise ValueError("auth_index must not be empty")
    if observed_at < 0:
        raise ValueError("observed_at must be non-negative")

    rate_limit = body.get("rate_limit") or body.get("rateLimit") or {}
    windows: list[dict[str, Any]] = []
    if isinstance(rate_limit, Mapping):
        for raw_window, window_kind in _classified_default_windows(rate_limit):
            row = _normalize_window(
                raw_window,
                auth_index=auth_index,
                account_id=body.get("account_id") or fallback_account_id,
                email=body.get("email"),
                plan_type=body.get("plan_type") or body.get("planType"),
                window_kind=window_kind,
                observed_at=observed_at,
                allowed=rate_limit.get("allowed"),
                limit_reached=first_present(rate_limit, "limit_reached", "limitReached"),
                source_status_code=source_status_code,
            )
            if row:
                windows.append(row)

    return QuotaInterpretation(windows=windows)


def _quota_window_kind(raw_window: Any) -> str | None:
    if not isinstance(raw_window, Mapping):
        return None
    label = str(
        first_present(
            raw_window,
            "limit_name",
            "limitName",
            "window_name",
            "windowName",
            "name",
        )
        or ""
    ).lower()
    if re.search(r"(?:^|\W)5\s*(?:h|hours?)(?:$|\W)", label):
        return "5h"
    if re.search(r"(?:^|\W)7\s*(?:d|days?)(?:$|\W)", label) or "week" in label:
        return "7d"

    limit_seconds = int_or_none(first_present(raw_window, "limit_window_seconds", "limitWindowSeconds"))
    if limit_seconds == 5 * 60 * 60:
        return "5h"
    if limit_seconds == 7 * SECONDS_PER_DAY:
        return "7d"
    return None


def _classified_default_windows(rate_limit: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], str]]:
    result: list[tuple[Mapping[str, Any], str]] = []
    seen_kinds: set[str] = set()
    for window_key in ("primary_window", "secondary_window"):
        raw_window = rate_limit.get(window_key) or rate_limit.get(_camel(window_key))
        window_kind = _quota_window_kind(raw_window)
        if isinstance(raw_window, Mapping) and window_kind and window_kind not in seen_kinds:
            result.append((raw_window, window_kind))
            seen_kinds.add(window_kind)
    return result


def _normalize_used_percent(value: Any) -> float:
    parsed = number(value, 0.0)
    return max(0.0, parsed)


def _normalize_window(
    raw_window: Mapping[str, Any],
    *,
    auth_index: str,
    account_id: Any,
    email: Any,
    plan_type: Any,
    window_kind: str,
    observed_at: int,
    allowed: Any,
    limit_reached: Any,
    source_status_code: int,
) -> dict[str, Any] | None:
    limit_seconds = int_or_none(first_present(raw_window, "limit_window_seconds", "limitWindowSeconds"))
    reset_at = int_or_none(first_present(raw_window, "reset_at", "resetAt"))
    reset_after = int_or_none(first_present(raw_window, "reset_after_seconds", "resetAfterSeconds"))
    if reset_at is None and reset_after is not None:
        reset_at = observed_at + reset_after
    if limit_seconds is None or reset_at is None:
        return None
    used_percent = _normalize_used_percent(first_present(raw_window, "used_percent", "usedPercent"))
    return {
        "provider": "codex",
        "auth_index": auth_index,
        "account_id": account_id,
        "email": email,
        "plan_type": plan_type,
        "feature_name": "default",
        "window_kind": window_kind,
        "window_start": reset_at - limit_seconds,
        "window_end": reset_at,
        "observed_at": observed_at,
        "used_percent": used_percent,
        "limit_window_seconds": limit_seconds,
        "reset_after_seconds": max(reset_at - observed_at, 0),
        "reset_at": reset_at,
        "allowed": bool(allowed),
        "limit_reached": bool(limit_reached),
        "source_status_code": source_status_code,
    }
