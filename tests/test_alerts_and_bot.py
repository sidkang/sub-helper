from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sub_helper.alerts import AlertStore, process_alerts
from sub_helper.bot import ReplyState, dispatch_message
from sub_helper.card import usage_card


class FakeSender:
    def __init__(self, *, fail_photo: bool = False):
        self.fail_photo = fail_photo
        self.photos: list[tuple[int, str]] = []
        self.htmls: list[tuple[int, str]] = []
        self.deleted: list[tuple[int, int]] = []
        self._next_id = 100

    def send_html(self, token: str, chat_id: int, text: str, timeout: float) -> int | None:
        self._next_id += 1
        self.htmls.append((chat_id, text))
        return self._next_id

    def delete_message(self, token: str, chat_id: int, message_id: int, timeout: float) -> bool:
        self.deleted.append((chat_id, message_id))
        return True

    def send_photo(self, token: str, chat_id: int, png: bytes, timeout: float, caption: str = "") -> int | None:
        if self.fail_photo:
            return None
        self._next_id += 1
        self.photos.append((chat_id, caption))
        return self._next_id


class AlertsAndBotTests(unittest.TestCase):
    def test_low_quota_alert_sends_png_with_english_caption(self) -> None:
        window = {
            "provider": "codex",
            "auth_index": "auth-1",
            "account_id": "acct-1",
            "feature_name": "default",
            "window_kind": "7d",
            "window_start": 1_800_000_000,
            "window_end": 1_800_604_800,
            "observed_at": 1_800_100_000,
            "used_percent": 82.0,
        }
        summary = {"generated_at": "2026-10-18T12:00:00+00:00", "windows": [window], "user_window_usage": []}
        card = usage_card(summary)
        sender = FakeSender()
        with tempfile.TemporaryDirectory() as tmp:
            store = AlertStore(Path(tmp) / "usage-meter.db")
            process_alerts(
                store,
                [window],
                "<b>usage</b>",
                bot_token="tok",
                notify_chat_ids=[-1001],
                now=1_800_100_000,
                sender=sender,
                usage_card=card,
            )
            self.assertEqual(sender.photos, [(-1001, "Low quota: Codex 18% left")])
            self.assertEqual(sender.htmls, [])

            # Repeating at the same level does not re-send.
            process_alerts(
                store,
                [window],
                "<b>usage</b>",
                bot_token="tok",
                notify_chat_ids=[-1001],
                now=1_800_100_300,
                sender=sender,
                usage_card=card,
            )
            self.assertEqual(len(sender.photos), 1)

    def test_bot_dispatch_usage_and_rejects_unknown_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AlertStore(Path(tmp) / "usage-meter.db")
            sender = FakeSender()
            state = ReplyState(ok=True, messages={"usage": "<b>ok</b>"}, images={"usage": b"\x89PNG\r\n\x1a\n"})
            dispatch_message(
                {"chat": {"id": -1001}, "message_id": 10, "text": "/usage"},
                allowed={-1001},
                state=state,
                sender=sender,
                store=store,
                token="tok",
                timeout=10,
                now=1_800_000_000,
            )
            self.assertEqual(sender.photos, [(-1001, "")])
            self.assertEqual(sender.deleted, [(-1001, 10)])

            dispatch_message(
                {"chat": {"id": -1001}, "message_id": 11, "text": "/speed"},
                allowed={-1001},
                state=state,
                sender=sender,
                store=store,
                token="tok",
                timeout=10,
                now=1_800_000_010,
            )
            self.assertEqual(len(sender.photos), 1)
            self.assertEqual(sender.deleted[-1], (-1001, 11))


if __name__ == "__main__":
    unittest.main()
