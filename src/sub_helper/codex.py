from __future__ import annotations

import time
from typing import Any

from sub_helper.cliproxy import (
    download_auth_file,
    fetch_auth_files,
    pick_account_id,
    pick_auth_index,
    pick_auth_name,
    provider_name,
)
from sub_helper.http import request_json
from sub_helper.quota import interpret_quota_payload
from sub_helper.settings import Settings
from sub_helper.utils import json_loads_maybe

CODEX_USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
CODEX_USER_AGENT = "codex_cli_rs/0.76.0 (Debian 13.0.0; x86_64) WindowsTerminal"


def is_codex_auth(item: dict[str, Any], *, auth_note: str = "") -> bool:
    if provider_name(item) != "codex":
        return False
    expected = auth_note.strip().lower()
    if expected:
        return str(item.get("note") or "").strip().lower() == expected
    return True


def fetch_codex_usage(
    settings: Settings,
    auth_items: list[dict[str, Any]] | None = None,
    *,
    auth_files_error: str | None = None,
) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    observed_at = int(time.time())
    if auth_items is None:
        auth_items, auth_files_error = fetch_auth_files(settings)
    if auth_files_error:
        windows.append(
            {
                "provider": "codex",
                "auth_index": "codex",
                "account_id": "codex",
                "feature_name": "default",
                "window_kind": "error",
                "status_code": 0,
                "observed_at": observed_at,
                "error": auth_files_error,
            }
        )
        return windows

    codex_auths = [
        item for item in (auth_items or []) if is_codex_auth(item, auth_note=settings.cliproxyapi_auth_note)
    ]
    if len(codex_auths) != 1:
        note_hint = f" with note {settings.cliproxyapi_auth_note!r}" if settings.cliproxyapi_auth_note else ""
        windows.append(
            {
                "provider": "codex",
                "auth_index": "codex",
                "account_id": "codex",
                "feature_name": "default",
                "window_kind": "error",
                "status_code": 0,
                "observed_at": observed_at,
                "error": f"expected one active Codex auth{note_hint}, found {len(codex_auths)}",
            }
        )
        return windows

    auth = codex_auths[0]
    auth_index = pick_auth_index(auth) or "codex"
    auth_name = pick_auth_name(auth)
    account_id = pick_account_id(auth)
    try:
        if not auth_name:
            raise RuntimeError("missing auth file name")
        auth_file = download_auth_file(settings, auth_name)
        access_token = str(auth_file.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("missing access token")
        id_token = auth_file.get("id_token") if isinstance(auth_file.get("id_token"), dict) else {}
        account_id = (
            str(auth_file.get("account_id") or id_token.get("chatgpt_account_id") or account_id or "").strip()
            or None
        )
        request_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "User-Agent": CODEX_USER_AGENT,
        }
        if account_id:
            request_headers["Chatgpt-Account-Id"] = account_id
        status_code, body, text = request_json(
            "GET",
            CODEX_USAGE_URL,
            headers=request_headers,
            timeout=settings.request_timeout_seconds,
        )
        if body is None:
            body = json_loads_maybe(text)
    except Exception as exc:
        windows.append(
            {
                "provider": "codex",
                "auth_index": auth_index,
                "account_id": account_id,
                "feature_name": "default",
                "window_kind": "error",
                "status_code": 0,
                "observed_at": observed_at,
                "error": f"codex usage fetch failed: {type(exc).__name__}",
            }
        )
        return windows

    if status_code < 200 or status_code >= 300 or not isinstance(body, dict):
        windows.append(
            {
                "provider": "codex",
                "auth_index": auth_index,
                "account_id": account_id,
                "feature_name": "default",
                "window_kind": "error",
                "status_code": status_code,
                "observed_at": observed_at,
                "error": f"codex usage failed: HTTP {status_code}",
            }
        )
        return windows

    interpretation = interpret_quota_payload(
        body,
        auth_index=auth_index,
        fallback_account_id=account_id,
        observed_at=observed_at,
        source_status_code=status_code,
    )
    windows.extend(interpretation.windows)
    return windows
