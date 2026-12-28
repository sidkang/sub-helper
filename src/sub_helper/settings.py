from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sub_helper.utils import json_loads_maybe

SECONDS_PER_DAY = 24 * 60 * 60
MIN_LOG_RETENTION_DAYS = 35
DEFAULT_LOG_RETENTION_DAYS = 35
DEFAULT_DATA_DIR = "/data"
DEFAULT_COLLECTOR_INTERVAL_SECONDS = 300
DEFAULT_TELEGRAM_POLL_TIMEOUT_SECONDS = 25
DEFAULT_DISPLAY_TZ = "Asia/Shanghai"


@dataclass(frozen=True)
class Settings:
    new_api_base_url: str
    new_api_access_token: str
    new_api_user_id: str
    new_api_channel_name: str
    excluded_models: tuple[str, ...]
    cliproxyapi_base_url: str
    cliproxyapi_management_key: str
    cliproxyapi_auth_note: str
    data_dir: Path
    display_tz: str
    request_timeout_seconds: float
    log_retention_days: int
    user_credit_shares: dict[str, Any]
    write_local_json: bool
    collector_interval_seconds: int
    telegram_bot_token: str
    telegram_notify_chat_ids: tuple[int, ...]
    telegram_allowed_chat_ids: tuple[int, ...]
    telegram_poll_timeout_seconds: int


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or not value.strip():
        raise SystemExit(f"missing required environment variable: {name}")
    return value.strip()


def _env_optional(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        raise SystemExit(f"invalid integer for {name}: {raw}") from None


def parse_chat_ids(raw: str) -> tuple[int, ...]:
    ids: list[int] = []
    seen: set[int] = set()
    for item in (raw or "").split(","):
        trimmed = item.strip()
        if not trimmed:
            continue
        try:
            chat_id = int(trimmed)
        except ValueError:
            continue
        if chat_id in seen:
            continue
        seen.add(chat_id)
        ids.append(chat_id)
    return tuple(ids)


def parse_csv_prefixes(raw: str) -> tuple[str, ...]:
    prefixes: list[str] = []
    seen: set[str] = set()
    for item in (raw or "").split(","):
        normalized = item.strip().lower().replace("_", "-")
        if normalized and normalized not in seen:
            seen.add(normalized)
            prefixes.append(normalized)
    return tuple(prefixes)


def _parse_share_mapping(raw: str, path: str) -> dict[str, Any]:
    if raw:
        parsed = json_loads_maybe(raw)
    elif path:
        share_path = Path(path)
        if not share_path.exists():
            raise SystemExit(f"share file does not exist: {path}")
        parsed = json_loads_maybe(share_path.read_text(encoding="utf-8"))
    else:
        return {}
    if not isinstance(parsed, dict):
        raise SystemExit("user credit shares must be a JSON object")
    validate_user_credit_shares(parsed)
    return parsed


def load_user_credit_shares() -> dict[str, Any]:
    return _parse_share_mapping(
        os.environ.get("USER_CREDIT_SHARES_JSON", "").strip(),
        os.environ.get("USER_CREDIT_SHARES_FILE", "").strip(),
    )


def validate_user_credit_shares(config: dict[str, Any]) -> None:
    errors: list[str] = []

    def validate_mapping(name: str, mapping: dict[str, Any]) -> None:
        for user, value in mapping.items():
            if isinstance(value, dict):
                continue
            try:
                parsed = float(value)
            except Exception:
                errors.append(f"{name}.{user} is not numeric")
                continue
            if parsed < 0:
                errors.append(f"{name}.{user} must be non-negative")

    nested_seen = False
    for key in ("default", "users", "5h", "7d"):
        value = config.get(key)
        if isinstance(value, dict):
            nested_seen = True
            validate_mapping(key, value)
        elif value is not None:
            errors.append(f"{key} must be an object")
    if not nested_seen:
        validate_mapping("root", config)
    if errors:
        raise SystemExit("invalid user credit shares: " + "; ".join(errors))


def load_settings() -> Settings:
    data_dir = Path(_env_optional("DATA_DIR", DEFAULT_DATA_DIR) or DEFAULT_DATA_DIR)
    collector_interval_seconds = _env_int("COLLECTOR_INTERVAL_SECONDS", DEFAULT_COLLECTOR_INTERVAL_SECONDS)
    if collector_interval_seconds < 1:
        raise SystemExit("COLLECTOR_INTERVAL_SECONDS must be >= 1")
    poll_timeout = _env_int("TELEGRAM_POLL_TIMEOUT_SECONDS", DEFAULT_TELEGRAM_POLL_TIMEOUT_SECONDS)
    if poll_timeout < 0 or poll_timeout > 50:
        raise SystemExit("TELEGRAM_POLL_TIMEOUT_SECONDS must be between 0 and 50")
    notify_chat_ids = parse_chat_ids(_env_optional("TELEGRAM_NOTIFY_CHAT_IDS"))
    allowed_raw = _env_optional("TELEGRAM_ALLOWED_CHAT_IDS")
    allowed_chat_ids = parse_chat_ids(allowed_raw) if allowed_raw else notify_chat_ids
    display_tz = _env_optional("DISPLAY_TZ") or _env_optional("TZ") or DEFAULT_DISPLAY_TZ
    return Settings(
        new_api_base_url=env("NEW_API_BASE_URL").rstrip("/"),
        new_api_access_token=env("NEW_API_ACCESS_TOKEN"),
        new_api_user_id=_env_optional("NEW_API_USER_ID", "1") or "1",
        new_api_channel_name=env("NEW_API_CHANNEL_NAME"),
        excluded_models=parse_csv_prefixes(_env_optional("EXCLUDED_MODELS")),
        cliproxyapi_base_url=env("CLIPROXYAPI_BASE_URL").rstrip("/"),
        cliproxyapi_management_key=env("CLIPROXYAPI_MANAGEMENT_KEY"),
        cliproxyapi_auth_note=_env_optional("CLIPROXYAPI_AUTH_NOTE").lower(),
        data_dir=data_dir,
        display_tz=display_tz,
        request_timeout_seconds=float(_env_optional("REQUEST_TIMEOUT_SECONDS", "60") or "60"),
        log_retention_days=max(
            MIN_LOG_RETENTION_DAYS,
            _env_int("LOG_RETENTION_DAYS", DEFAULT_LOG_RETENTION_DAYS),
        ),
        user_credit_shares=load_user_credit_shares(),
        write_local_json=_env_optional("WRITE_LOCAL_JSON", "0").lower() in {"1", "true", "yes"},
        collector_interval_seconds=collector_interval_seconds,
        telegram_bot_token=_env_optional("TELEGRAM_BOT_TOKEN"),
        telegram_notify_chat_ids=notify_chat_ids,
        telegram_allowed_chat_ids=allowed_chat_ids,
        telegram_poll_timeout_seconds=poll_timeout,
    )


def log_retention_cutoff(settings: Settings) -> int:
    return int(time.time()) - settings.log_retention_days * SECONDS_PER_DAY
