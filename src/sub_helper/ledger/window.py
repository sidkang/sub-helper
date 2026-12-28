from __future__ import annotations

from typing import Any


class QuotaWindow:
    """One upstream Codex usage window."""

    def __init__(self, raw: dict[str, Any]):
        self.raw = raw

    @property
    def kind(self) -> str:
        return str(self.raw.get("window_kind") or "")

    def consumed(self, totals: dict[str, Any]) -> float:
        return float(totals.get("credits") or 0.0)

    def divisor_percent(self) -> float:
        return float(self.raw.get("used_percent") or 0.0)

    def usage_bounds(self) -> tuple[int, int]:
        start = int(self.raw["window_start"])
        observed = int(self.raw["observed_at"])
        window_end = int(self.raw["window_end"])
        return start, min(observed, window_end)

    def cost_clocks(self) -> tuple[int, int, int] | None:
        start = int(self.raw.get("window_start") or 0)
        observed = int(self.raw.get("observed_at") or 0)
        if start <= 0 or observed <= start:
            return None
        return start, int(self.raw.get("window_end") or observed), observed

    def same_pool(self, row: dict[str, Any]) -> bool:
        if str(row.get("window_kind") or "") != self.kind:
            return False
        if row.get("window_start") is None or self.raw.get("window_start") is None:
            return True
        return int(row.get("window_start") or 0) == int(self.raw.get("window_start") or 0)
