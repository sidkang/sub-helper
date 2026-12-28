from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from sub_helper.ledger import UsageLedger
from sub_helper.pricing import PRICING_CUTOVER_AT
from sub_helper.summarize import summarize_ledger


class FakeNewApiClient:
    def __init__(self, channel_id: int, logs: list[dict]):
        self.channel_id = channel_id
        self.logs = logs
        self.calls: list[tuple[int, int, int]] = []

    def find_active_channel(self, channel_name: str) -> int:
        return self.channel_id

    def fetch_logs(self, channel_id: int, *, after_id: int, start_timestamp: int):
        self.calls.append((channel_id, after_id, start_timestamp))
        return [
            row
            for row in self.logs
            if int(row["id"]) > after_id and int(row["created_at"]) >= start_timestamp
        ]


class LedgerAndCostTests(unittest.TestCase):
    def test_incremental_sync_tiered_expr_and_cost_periods(self) -> None:
        base_ts = PRICING_CUTOVER_AT + 100_000
        logs = [
            {
                "id": 10,
                "channel_id": 5,
                "user_id": 1,
                "username": "alice",
                "created_at": base_ts + 100,
                "model_name": "gpt-6.2-sol",
                "quota": 200_000,
                "prompt_tokens": 100_000,
                "completion_tokens": 10_000,
                "other": json.dumps({"billing_mode": "tiered_expr", "group_ratio": 1}),
            },
            {
                "id": 11,
                "channel_id": 5,
                "user_id": 2,
                "username": "bob",
                "created_at": base_ts + 200,
                "model_name": "ignored-model-x",
                "quota": 100_000,
                "prompt_tokens": 10_000,
                "completion_tokens": 10_000,
                "other": "{}",
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            ledger = UsageLedger(Path(tmp) / "usage-meter.db")
            client = FakeNewApiClient(5, logs)
            result = ledger.sync_from_new_api(
                client,
                "codex",
                base_ts - 86400,
                excluded_models=("ignored-model",),
            )
            self.assertEqual(result.new_rows, 1)
            self.assertEqual(result.source_max_id, 11)
            self.assertEqual(ledger.row_count(), 1)

            window = {
                "provider": "codex",
                "auth_index": "auth-1",
                "account_id": "acct-1",
                "feature_name": "default",
                "window_kind": "7d",
                "window_start": base_ts,
                "window_end": base_ts + 7 * 86400,
                "observed_at": base_ts + 3600,
                "used_percent": 10.0,
            }
            summary = summarize_ledger(
                [window],
                ledger,
                {"users": {"alice": 50, "bob": 50}},
                base_ts - 86400,
            )
            win = summary["windows"][0]
            # tiered_expr: quota 200_000 / 20_000 = 10.0 credits -> capacity = 10 / 0.1 = 100.0
            self.assertAlmostEqual(win["observed_credit"], 10.0)
            self.assertAlmostEqual(win["inferred_capacity_credit"], 100.0)
            ledger.persist_windows(summary["windows"])
            ledger.finish_snapshot(result.generation)

            periods = ledger.cost_periods(result.generation, win, base_ts - 86400)
            self.assertIsNotNone(periods)
            self.assertEqual(len(periods), 1)
            self.assertAlmostEqual(periods[0]["capacity"], 100.0)

            # Second sync uses incremental cursor & overlap timestamp
            result2 = ledger.sync_from_new_api(
                client,
                "codex",
                base_ts - 86400,
                excluded_models=("ignored-model",),
            )
            self.assertEqual(result2.new_rows, 0)
            self.assertEqual(client.calls[1][1], 11)
            self.assertEqual(client.calls[1][2], base_ts + 200 - 60)

            # Channel ID change resets request rows for re-backfill but preserves quota_samples & capacity_estimates.
            client2 = FakeNewApiClient(99, logs)
            result3 = ledger.sync_from_new_api(
                client2,
                "codex",
                base_ts - 86400,
                excluded_models=("ignored-model",),
            )
            self.assertTrue(result3.source_scope_reset)
            self.assertEqual(len(ledger.capacity_estimate_series(win)), 1)


if __name__ == "__main__":
    unittest.main()
