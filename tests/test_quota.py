from __future__ import annotations

import unittest

from sub_helper.quota import interpret_quota_payload


class QuotaTests(unittest.TestCase):
    def test_weekly_only_payload(self) -> None:
        body = {
            "account_id": "acct-1",
            "plan_type": "pro",
            "rate_limit": {
                "allowed": True,
                "limit_reached": False,
                "primary_window": {
                    "used_percent": 18,
                    "limit_window_seconds": 7 * 86400,
                    "reset_at": 1_800_000_000,
                },
                "secondary_window": None,
            },
        }
        parsed = interpret_quota_payload(
            body,
            auth_index="auth-1",
            fallback_account_id="fallback",
            observed_at=1_799_800_000,
            source_status_code=200,
        )
        self.assertEqual(len(parsed.windows), 1)
        win = parsed.windows[0]
        self.assertEqual(win["window_kind"], "7d")
        self.assertEqual(win["used_percent"], 18.0)
        self.assertEqual(win["window_start"], 1_800_000_000 - 7 * 86400)

    def test_5h_and_7d_windows(self) -> None:
        body = {
            "rate_limit": {
                "primary_window": {
                    "used_percent": 42.5,
                    "limit_window_seconds": 5 * 3600,
                    "reset_after_seconds": 3600,
                },
                "secondary_window": {
                    "used_percent": 12,
                    "limit_window_seconds": 7 * 86400,
                    "reset_at": 1_800_000_000,
                },
            }
        }
        parsed = interpret_quota_payload(
            body,
            auth_index="auth-1",
            fallback_account_id="acct-1",
            observed_at=1_799_900_000,
            source_status_code=200,
        )
        self.assertEqual([w["window_kind"] for w in parsed.windows], ["5h", "7d"])


if __name__ == "__main__":
    unittest.main()
