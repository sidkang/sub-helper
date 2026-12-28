from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sub_helper.ledger import UsageLedger
from sub_helper.pricing import credit_card
from sub_helper.utils import number

WINDOW_KINDS = {"5h", "7d"}


def usage_metric(row: dict[str, Any]) -> float:
    return float(row.get("credits") or 0.0)


def expected_share_for_row(row: dict[str, Any], config: dict[str, Any]) -> float | None:
    if not config:
        return None
    username = str(row.get("username") or "")
    user_id = str(row.get("user_id") or "")
    window_kind = str(row.get("window_kind") or "")

    candidates: list[Any] = []
    if isinstance(config.get(window_kind), dict):
        candidates.append(config[window_kind])
    if isinstance(config.get("default"), dict):
        candidates.append(config["default"])
    if isinstance(config.get("users"), dict):
        candidates.append(config["users"])
    candidates.append(config)

    for mapping in candidates:
        if not isinstance(mapping, dict):
            continue
        lowered = {str(key).strip().lower(): value for key, value in mapping.items() if not isinstance(value, dict)}
        for key in (username, user_id):
            lookup = str(key or "").strip().lower()
            if lookup and lookup in lowered:
                value = number(lowered.get(lookup), -1.0)
                if value < 0:
                    return None
                return value / 100.0 if value > 1.0 else value
    return None


def apply_expected_share(row: dict[str, Any], config: dict[str, Any]) -> None:
    share = expected_share_for_row(row, config)
    row["expected_share"] = share
    capacity = row.get("inferred_capacity_credit")
    usage = usage_metric(row)
    if share is None or capacity is None:
        row["expected_credit_budget"] = None
        row["expected_credit_delta"] = None
        row["expected_credit_ratio"] = None
        row["over_expected"] = None
        return
    budget = float(capacity) * share
    row["expected_credit_budget"] = budget
    row["expected_credit_delta"] = usage - budget
    row["expected_credit_ratio"] = usage / budget if budget > 0 else None
    row["over_expected"] = usage > budget if budget > 0 else usage > 0


def window_identity(window: dict[str, Any], observed_value: float, capacity: float | None) -> dict[str, Any]:
    return {
        "provider": "codex",
        "auth_index": window.get("auth_index"),
        "account_id": window.get("account_id"),
        "plan_type": window.get("plan_type"),
        "feature_name": window.get("feature_name"),
        "window_kind": window.get("window_kind"),
        "window_start": window.get("window_start"),
        "window_end": window.get("window_end"),
        "observed_credit_total": observed_value,
        "inferred_capacity_credit": capacity,
    }


def add_shares(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        usage = usage_metric(row)
        observed = float(row.get("observed_credit_total") or 0.0)
        capacity = row.get("inferred_capacity_credit")
        if capacity is None:
            capacity = row.get("final_capacity_credit")
        row["share_of_observed"] = usage / observed if observed > 0 else None
        row["share_of_capacity"] = usage / float(capacity) if capacity is not None and float(capacity) > 0 else None


def share_usernames(config: dict[str, Any], window_kind: str) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    candidates: list[Any] = []
    if isinstance(config.get(window_kind), dict):
        candidates.append(config[window_kind])
    if isinstance(config.get("default"), dict):
        candidates.append(config["default"])
    if isinstance(config.get("users"), dict):
        candidates.append(config["users"])
    candidates.append(config)
    for mapping in candidates:
        if not isinstance(mapping, dict):
            continue
        for key, value in mapping.items():
            if key in {"default", "users", "5h", "7d"} or isinstance(value, dict):
                continue
            name = str(key).strip()
            lookup = name.lower()
            if name and lookup not in seen:
                seen.add(lookup)
                names.append(name)
    return names


def ensure_share_users(
    rows: list[dict[str, Any]],
    identity: dict[str, Any],
    config: dict[str, Any],
    window_kind: str,
) -> None:
    existing = {str(row.get("username") or "").strip().lower() for row in rows}
    for username in share_usernames(config, window_kind):
        if username.lower() in existing:
            continue
        row = {
            "user_id": 0,
            "username": username,
            "request_count": 0,
            "input_tokens": 0,
            "cached_input_tokens": 0,
            "uncached_input_tokens": 0,
            "output_tokens": 0,
            "credits": 0.0,
            "api_usd": 0.0,
        }
        row.update(identity)
        rows.append(row)


def summarize_ledger(
    windows: list[dict[str, Any]],
    ledger: UsageLedger,
    user_credit_shares: dict[str, Any],
    quality_cutoff: int,
) -> dict[str, Any]:
    if not windows:
        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "error": "no subscription windows found",
            "user_credit_shares": user_credit_shares,
        }

    window_rows: list[dict[str, Any]] = []
    user_rows: list[dict[str, Any]] = []
    model_rows: list[dict[str, Any]] = []
    provider_errors = [
        {
            "provider": "codex",
            "error": window.get("error"),
        }
        for window in windows
        if str(window.get("window_kind") or "") == "error"
    ]
    for window in windows:
        window_kind = str(window.get("window_kind") or "")
        if window_kind not in WINDOW_KINDS:
            continue
        pooled = ledger.pool(window)
        start = int(pooled["start"])
        end = int(pooled["end"])
        totals = pooled["totals"]
        observed_value = float(pooled["consumed"])
        capacity = pooled["capacity"]
        window_record = dict(window)
        window_record.update(
            {
                "provider": "codex",
                "observed_credit": observed_value,
                "inferred_capacity_credit": capacity,
                "request_count": int(totals.get("request_count") or 0),
                "api_usd": float(totals.get("api_usd") or 0.0),
                "window_start_iso": datetime.fromtimestamp(start, UTC).isoformat(),
                "window_end_iso": datetime.fromtimestamp(int(window["window_end"]), UTC).isoformat(),
                "observed_until_iso": datetime.fromtimestamp(end, UTC).isoformat(),
            }
        )
        window_rows.append(window_record)

        identity = window_identity(window_record, observed_value, capacity)
        window_users = []
        for row in pooled["users"]:
            row.update(identity)
            window_users.append(row)
        ensure_share_users(window_users, identity, user_credit_shares, window_kind)
        for row in window_users:
            apply_expected_share(row, user_credit_shares)
            user_rows.append(row)
        for row in pooled["models"]:
            row.update(identity)
            model_rows.append(row)

    add_shares(user_rows)
    add_shares(model_rows)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "pricing_credits_per_1m": credit_card(),
        "windows": window_rows,
        "user_window_usage": user_rows,
        "model_window_usage": model_rows,
        "unknown_models": ledger.unknown_models(quality_cutoff),
        "data_quality": ledger.data_quality(quality_cutoff),
        "provider_errors": provider_errors,
        "user_credit_shares": user_credit_shares,
    }


def compact_windows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for window in summary.get("windows") or []:
        if not isinstance(window, dict) or window.get("window_kind") not in WINDOW_KINDS:
            continue
        rows.append(
            {
                "provider": "codex",
                "auth_index": window.get("auth_index"),
                "account_id": window.get("account_id"),
                "feature_name": window.get("feature_name") or "default",
                "window_kind": window.get("window_kind"),
                "window_start": int(window.get("window_start") or 0),
                "window_end": int(window.get("window_end") or 0),
                "observed_at": int(window.get("observed_at") or 0),
                "used_percent": float(window.get("used_percent") or 0.0),
                "limit_reached": bool(window.get("limit_reached")),
                "reset_after_seconds": int(window.get("reset_after_seconds") or 0),
                "reset_at": int(window.get("reset_at") or 0),
            }
        )
    return rows
