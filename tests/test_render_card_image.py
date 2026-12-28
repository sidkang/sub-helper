from __future__ import annotations

import unittest

from sub_helper.card import cost_card, usage_card
from sub_helper.image import render_png
from sub_helper.render import render_cost, render_usage


class RenderCardImageTests(unittest.TestCase):
    def test_usage_and_cost_cards_render_deterministic_png(self) -> None:
        window = {
            "provider": "codex",
            "window_kind": "7d",
            "window_start": 1_800_000_000,
            "window_end": 1_800_000_000 + 7 * 86400,
            "observed_at": 1_800_000_000 + 2 * 86400,
            "used_percent": 32.5,
            "inferred_capacity_credit": 1000.0,
        }
        summary = {
            "generated_at": "2026-10-18T12:00:00+00:00",
            "windows": [window],
            "user_window_usage": [
                {
                    "provider": "codex",
                    "window_kind": "7d",
                    "window_start": window["window_start"],
                    "user_id": 1,
                    "username": "alice",
                    "credits": 250.0,
                    "inferred_capacity_credit": 1000.0,
                    "expected_share": 0.2,
                    "over_expected": True,
                },
                {
                    "provider": "codex",
                    "window_kind": "7d",
                    "window_start": window["window_start"],
                    "user_id": 99,
                    "username": "中文用户",
                    "credits": 50.0,
                    "inferred_capacity_credit": 1000.0,
                    "expected_share": 0.5,
                    "over_expected": False,
                },
            ],
            "data_quality": {"malformed_other_count": 0},
            "provider_errors": [],
        }
        html_usage = render_usage(summary)
        self.assertIn("Codex 周窗口", html_usage)
        self.assertIn("alice", html_usage)

        ucard = usage_card(summary)
        self.assertIsNotNone(ucard)
        self.assertRegex(ucard.sections[0].range, r"^\d{2}-\d{2} \d{2}:\d{2} → \d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(ucard.sections[0].meters[0].label, "Remaining")
        self.assertEqual(ucard.sections[0].meters[0].value, "67.50%")
        self.assertIn("Used 32.50% · Time ", ucard.sections[0].meters[0].time_note)
        self.assertEqual(ucard.sections[0].users[0].over, True)
        self.assertEqual(ucard.sections[0].users[1].name, "user #99")

        png1 = render_png(ucard)
        png2 = render_png(ucard)
        self.assertTrue(png1.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(png1, png2)

        periods = [
            {
                "current": True,
                "start": window["window_start"],
                "end": window["observed_at"],
                "display_end": window["window_end"],
                "totals": {"api_usd": 12.5, "credits": 325.0, "request_count": 10},
                "capacity": 1000.0,
            }
        ]
        html_cost = render_cost(summary, periods)
        self.assertIn("Codex API 成本估算", html_cost)
        ccard = cost_card(summary, periods)
        self.assertIsNotNone(ccard)
        cpng = render_png(ccard)
        self.assertTrue(cpng.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
