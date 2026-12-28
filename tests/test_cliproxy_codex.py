from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sub_helper.codex import fetch_codex_usage
from sub_helper.settings import Settings, load_settings


def make_settings(data_dir: Path, **overrides) -> Settings:
    base = {
        "new_api_base_url": "http://127.0.0.1:3000",
        "new_api_access_token": "newapi-tok",
        "new_api_user_id": "1",
        "new_api_channel_name": "codex",
        "excluded_models": (),
        "cliproxyapi_base_url": "http://127.0.0.1:8317",
        "cliproxyapi_management_key": "mgmt-key",
        "cliproxyapi_auth_note": "team",
        "data_dir": data_dir,
        "display_tz": "UTC",
        "request_timeout_seconds": 30.0,
        "log_retention_days": 35,
        "user_credit_shares": {"users": {"alice": 50, "bob": 50}},
        "write_local_json": False,
        "collector_interval_seconds": 300,
        "telegram_bot_token": "tg-token",
        "telegram_notify_chat_ids": (-1001,),
        "telegram_allowed_chat_ids": (-1001, 42),
        "telegram_poll_timeout_seconds": 25,
    }
    base.update(overrides)
    return Settings(**base)


class CodexAndSettingsTests(unittest.TestCase):
    def test_fetch_codex_usage_over_cliproxy_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_settings(Path(tmp))

            def fake_request(method: str, url: str, *, headers=None, params=None, json_body=None, timeout=60):
                if url.endswith("/v0/management/auth-files"):
                    return (
                        200,
                        {
                            "files": [
                                {"type": "codex", "note": "other", "name": "a.json", "auth_index": "h0"},
                                {"type": "codex", "note": "team", "name": "b.json", "auth_index": "h1"},
                            ]
                        },
                        "",
                    )
                if url.endswith("/v0/management/auth-files/download"):
                    self.assertEqual(params, {"name": "b.json"})
                    return 200, {"access_token": "tok-123", "account_id": "acct-9"}, ""
                if url.endswith("/wham/usage"):
                    self.assertEqual(headers["Authorization"], "Bearer tok-123")
                    self.assertEqual(headers["Chatgpt-Account-Id"], "acct-9")
                    return (
                        200,
                        {
                            "account_id": "acct-9",
                            "rate_limit": {
                                "primary_window": {
                                    "used_percent": 25,
                                    "limit_window_seconds": 7 * 86400,
                                    "reset_at": 1_800_000_000,
                                }
                            },
                        },
                        "",
                    )
                raise AssertionError(f"unexpected url: {url}")

            with patch("sub_helper.cliproxy.request_json", side_effect=fake_request), patch(
                "sub_helper.codex.request_json", side_effect=fake_request
            ):
                windows = fetch_codex_usage(settings)
            self.assertEqual(len(windows), 1)
            self.assertEqual(windows[0]["auth_index"], "h1")
            self.assertEqual(windows[0]["used_percent"], 25.0)

    def test_load_settings_env(self) -> None:
        env = {
            "NEW_API_BASE_URL": "http://10.0.0.1:3000/",
            "NEW_API_ACCESS_TOKEN": "tok",
            "NEW_API_CHANNEL_NAME": "codex",
            "EXCLUDED_MODELS": "ignored-a, Ignored_B",
            "CLIPROXYAPI_BASE_URL": "http://10.0.0.1:8317/",
            "CLIPROXYAPI_MANAGEMENT_KEY": "mgmt",
            "USER_CREDIT_SHARES_JSON": '{"users":{"alice":60,"bob":40}}',
            "TELEGRAM_NOTIFY_CHAT_IDS": "-1001",
            "TELEGRAM_ALLOWED_CHAT_IDS": "-1001,2002",
        }
        with patch.dict(os.environ, env, clear=True):
            s = load_settings()
        self.assertEqual(s.new_api_base_url, "http://10.0.0.1:3000")
        self.assertEqual(s.excluded_models, ("ignored-a", "ignored-b"))
        self.assertEqual(s.telegram_allowed_chat_ids, (-1001, 2002))


if __name__ == "__main__":
    unittest.main()
