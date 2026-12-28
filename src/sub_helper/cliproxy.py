from __future__ import annotations

from typing import Any

from sub_helper.http import request_json
from sub_helper.settings import Settings


def find_list_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("data", "items", "auth_files", "files"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def provider_name(item: dict[str, Any]) -> str:
    return str(item.get("provider") or item.get("type") or "").strip().lower()


def pick_auth_index(item: dict[str, Any]) -> str | None:
    for key in ("auth_index", "authIndex", "AuthIndex", "index", "id", "name"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def pick_auth_name(item: dict[str, Any]) -> str | None:
    for key in ("name", "id", "filename", "file"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def pick_account_id(item: dict[str, Any]) -> str | None:
    for key in ("chatgpt_account_id", "chatgptAccountId", "account_id", "accountId", "email", "sub"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def management_headers(settings: Settings) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.cliproxyapi_management_key}",
        "Accept": "application/json",
    }


def fetch_auth_files(settings: Settings) -> tuple[list[dict[str, Any]], str | None]:
    try:
        status, payload, _text = request_json(
            "GET",
            f"{settings.cliproxyapi_base_url}/v0/management/auth-files",
            headers=management_headers(settings),
            timeout=settings.request_timeout_seconds,
        )
    except Exception as exc:
        return [], f"cliproxyapi auth-files failed: {type(exc).__name__}"
    if status < 200 or status >= 300:
        return [], f"cliproxyapi auth-files failed: HTTP {status}"
    items = [item for item in find_list_payload(payload) if item.get("disabled") is not True]
    return items, None


def download_auth_file(settings: Settings, name: str) -> dict[str, Any]:
    status, payload, _text = request_json(
        "GET",
        f"{settings.cliproxyapi_base_url}/v0/management/auth-files/download",
        headers=management_headers(settings),
        params={"name": name},
        timeout=settings.request_timeout_seconds,
    )
    if status < 200 or status >= 300 or not isinstance(payload, dict):
        raise RuntimeError(f"auth file download failed: HTTP {status}")
    return payload
