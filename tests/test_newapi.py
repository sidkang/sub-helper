from __future__ import annotations

import unittest
from unittest.mock import patch

from sub_helper.newapi import NewApiClient


class NewApiClientTests(unittest.TestCase):
    def test_find_active_channel_paginates_and_filters_status(self) -> None:
        pages = {
            1: (
                200,
                {
                    "success": True,
                    "data": {
                        "items": [
                            {"id": 1, "name": "codex", "status": 2},
                            {"id": 2, "name": "other", "status": 1},
                        ]
                    },
                },
                "",
            ),
            2: (
                200,
                {
                    "success": True,
                    "data": {
                        "items": [
                            {"id": 7, "name": "codex", "status": 1},
                        ]
                    },
                },
                "",
            ),
        }

        def fake_request(method: str, url: str, *, headers=None, params=None, json_body=None, timeout=60):
            self.assertEqual(headers["Authorization"], "Bearer tok")
            self.assertEqual(headers["New-Api-User"], "1")
            return pages[params["p"]]

        client = NewApiClient("http://127.0.0.1:3000", "tok", user_id="1")
        with patch("sub_helper.newapi.request_json", side_effect=fake_request):
            self.assertEqual(client.find_active_channel("codex", page_size=2), 7)

    def test_fetch_logs_stops_at_cursor_and_sorts_ascending(self) -> None:
        pages = {
            1: (
                200,
                {
                    "success": True,
                    "data": {
                        "items": [
                            {"id": 105, "channel": 7, "created_at": 1005},
                            {"id": 104, "channel": 7, "created_at": 1004},
                        ]
                    },
                },
                "",
            ),
            2: (
                200,
                {
                    "success": True,
                    "data": {
                        "items": [
                            {"id": 103, "channel": 7, "created_at": 1003},
                            {"id": 102, "channel": 7, "created_at": 1002},
                        ]
                    },
                },
                "",
            ),
        }
        calls: list[int] = []

        def fake_request(method: str, url: str, *, headers=None, params=None, json_body=None, timeout=60):
            self.assertNotIn("channel", params)
            calls.append(params["p"])
            return pages[params["p"]]

        client = NewApiClient("http://127.0.0.1:3000", "tok")
        with patch("sub_helper.newapi.request_json", side_effect=fake_request):
            rows = client.fetch_logs(7, after_id=102, start_timestamp=1000, page_size=2)
        self.assertEqual(calls, [1, 2])
        self.assertEqual([r["id"] for r in rows], [103, 104, 105])
        self.assertTrue(all(r["channel_id"] == 7 for r in rows))

    def test_fetch_logs_filters_other_channels_client_side(self) -> None:
        def fake_request(method: str, url: str, *, headers=None, params=None, json_body=None, timeout=60):
            return (
                200,
                {
                    "success": True,
                    "data": {
                        "items": [
                            {"id": 50, "channel": 9, "created_at": 2000},
                            {"id": 49, "channel": 7, "created_at": 1999},
                        ]
                    },
                },
                "",
            )

        client = NewApiClient("http://127.0.0.1:3000", "tok")
        with patch("sub_helper.newapi.request_json", side_effect=fake_request):
            rows = client.fetch_logs(7, after_id=0, start_timestamp=1000, page_size=10)
        self.assertEqual([r["id"] for r in rows], [49])

    def test_iter_log_pages_respects_server_page_size_and_raises_on_max_pages(self) -> None:
        # Server caps page_size at 1 even though client requested 100.
        pages = {
            1: (200, {"success": True, "data": {"items": [{"id": 20, "channel": 7}], "page_size": 1, "total": 2}}, ""),
            2: (200, {"success": True, "data": {"items": [{"id": 19, "channel": 7}], "page_size": 1, "total": 2}}, ""),
        }

        def fake_request(method: str, url: str, *, headers=None, params=None, json_body=None, timeout=60):
            return pages[params["p"]]

        client = NewApiClient("http://127.0.0.1:3000", "tok")
        with patch("sub_helper.newapi.request_json", side_effect=fake_request):
            rows = client.fetch_logs(7, after_id=0, start_timestamp=0, page_size=100)
        self.assertEqual([r["id"] for r in rows], [19, 20])

        with patch("sub_helper.newapi.request_json", side_effect=fake_request):
            with self.assertRaises(RuntimeError):
                list(client.iter_log_pages(7, after_id=0, start_timestamp=0, page_size=100, max_pages=1))


if __name__ == "__main__":
    unittest.main()
