from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sub_helper.http import request_json
from sub_helper.settings import Settings

DEFAULT_PAGE_SIZE = 100
MAX_CHANNEL_PAGES = 20
MAX_LOG_PAGES = 2000


def _extract_page(payload: Any, requested_size: int) -> tuple[list[dict[str, Any]], int, int | None]:
    """Return (items, effective_page_size, total_or_none)."""
    if isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
        return items, requested_size, None
    if not isinstance(payload, dict):
        return [], requested_size, None
    data = payload.get("data")
    if isinstance(data, list):
        items = [item for item in data if isinstance(item, dict)]
        return items, requested_size, None
    if isinstance(data, dict):
        raw_items = data.get("items")
        items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
        try:
            eff_size = int(data.get("page_size") or requested_size)
        except (TypeError, ValueError):
            eff_size = requested_size
        if eff_size <= 0:
            eff_size = requested_size
        total: int | None = None
        if data.get("total") is not None:
            try:
                total = int(data["total"])
            except (TypeError, ValueError):
                total = None
        return items, eff_size, total
    return [], requested_size, None


class NewApiClient:
    """Read-only HTTP client for New API admin endpoints (/api/channel/, /api/log/)."""

    def __init__(
        self,
        base_url: str,
        access_token: str,
        *,
        user_id: str = "1",
        timeout: float = 60.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.access_token = access_token
        self.user_id = user_id
        self.timeout = timeout

    @classmethod
    def from_settings(cls, settings: Settings) -> NewApiClient:
        return cls(
            settings.new_api_base_url,
            settings.new_api_access_token,
            user_id=settings.new_api_user_id,
            timeout=settings.request_timeout_seconds,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "New-Api-User": self.user_id,
            "Accept": "application/json",
        }

    def _get_json(self, path: str, *, params: dict[str, Any]) -> Any:
        status, payload, _text = request_json(
            "GET",
            f"{self.base_url}{path}",
            headers=self._headers(),
            params=params,
            timeout=self.timeout,
        )
        if status < 200 or status >= 300 or not isinstance(payload, dict):
            raise RuntimeError(f"new-api {path} failed: HTTP {status}")
        if payload.get("success") is False:
            message = str(payload.get("message") or "request failed")
            raise RuntimeError(f"new-api {path} error: {message}")
        return payload

    def find_active_channel(self, channel_name: str, *, page_size: int = DEFAULT_PAGE_SIZE) -> int:
        target = channel_name.strip()
        if not target:
            raise RuntimeError("NEW_API_CHANNEL_NAME must not be empty")
        matches: list[int] = []
        seen_ids: set[int] = set()
        fetched = 0
        for page in range(1, MAX_CHANNEL_PAGES + 1):
            payload = self._get_json("/api/channel/", params={"p": page, "page_size": page_size})
            items, eff_size, total = _extract_page(payload, page_size)
            if not items:
                break
            fetched += len(items)
            for item in items:
                try:
                    cid = int(item.get("id") or 0)
                    status = int(item.get("status") or 0)
                except (TypeError, ValueError):
                    continue
                if cid <= 0 or cid in seen_ids:
                    continue
                seen_ids.add(cid)
                if status == 1 and str(item.get("name") or "").strip() == target:
                    matches.append(cid)
            if total is not None and fetched >= total:
                break
            if len(items) < eff_size:
                break
        if len(matches) != 1:
            raise RuntimeError(
                f"expected one active New API channel named {target!r}, found {len(matches)}"
            )
        return matches[0]

    def iter_log_pages(
        self,
        channel_id: int,
        *,
        after_id: int,
        start_timestamp: int,
        page_size: int = DEFAULT_PAGE_SIZE,
        max_pages: int = MAX_LOG_PAGES,
    ) -> Iterator[list[dict[str, Any]]]:
        """Yield bounded pages of consumption logs (type=2) with id > after_id.

        Raises RuntimeError if max_pages is exhausted before reaching after_id or
        the end of the result set, preventing silent cursor skips.
        """
        fetched = 0
        for page in range(1, max_pages + 1):
            # Omit `channel` from the query so New API's SQLite uses idx_created_at_type
            # (sub-millisecond) instead of scanning all historical rows via idx_logs_channel_id.
            payload = self._get_json(
                "/api/log/",
                params={
                    "type": 2,
                    "start_timestamp": max(0, int(start_timestamp)),
                    "p": page,
                    "page_size": page_size,
                },
            )
            items, eff_size, total = _extract_page(payload, page_size)
            if not items:
                return
            fetched += len(items)
            reached_cursor = False
            batch: list[dict[str, Any]] = []
            for item in items:
                try:
                    log_id = int(item.get("id") or 0)
                except (TypeError, ValueError):
                    continue
                if log_id <= 0:
                    continue
                if log_id <= after_id:
                    reached_cursor = True
                    continue
                row = dict(item)
                if "channel_id" not in row and "channel" in row:
                    row["channel_id"] = row["channel"]
                try:
                    row_channel_id = int(row.get("channel_id") or 0)
                except (TypeError, ValueError):
                    continue
                if row_channel_id != channel_id:
                    continue
                batch.append(row)
            if batch:
                yield batch
            if reached_cursor:
                return
            if total is not None and fetched >= total:
                return
            if len(items) < eff_size:
                return
        raise RuntimeError(
            f"new-api /api/log/ exceeded max_pages={max_pages} without reaching cursor {after_id}"
        )

    def fetch_logs(
        self,
        channel_id: int,
        *,
        after_id: int,
        start_timestamp: int,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        collected: dict[int, dict[str, Any]] = {}
        for batch in self.iter_log_pages(
            channel_id,
            after_id=after_id,
            start_timestamp=start_timestamp,
            page_size=page_size,
        ):
            for row in batch:
                collected[int(row["id"])] = row
        return [collected[log_id] for log_id in sorted(collected)]
