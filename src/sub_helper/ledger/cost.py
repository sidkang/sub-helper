from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from sub_helper.ledger.constants import (
    CYCLE_START_CONFIRMATIONS,
    CYCLE_START_TOLERANCE_SECONDS,
    MIN_HISTORICAL_COST_PERIOD_SECONDS,
)
from sub_helper.ledger.window import QuotaWindow
from sub_helper.utils import capacity_from_usage


def _estimate_unchanged(
    previous_consumed: float,
    previous_percent: float,
    previous_usd: float | None,
    consumed: float,
    percent: float,
    api_usd: float | None,
) -> bool:
    if abs(previous_percent - percent) >= 1e-9 or round(previous_consumed, 2) != round(consumed, 2):
        return False
    if api_usd is None and previous_usd is None:
        return True
    if api_usd is None or previous_usd is None:
        return False
    return round(previous_usd, 2) == round(api_usd, 2)


def _codex_dollars(window: dict[str, Any], consumed: float, capacity: float) -> tuple[float | None, float | None]:
    api_usd = float(window.get("api_usd") or 0.0)
    if api_usd <= 0 or consumed <= 0:
        return None, None
    return api_usd, api_usd / consumed * capacity


class CostMixin:
    @staticmethod
    def _identity(window: dict[str, Any]) -> tuple[str, str, str, str]:
        return tuple(
            str(window.get(key) or "")
            for key in ("auth_index", "account_id", "feature_name", "window_kind")
        )

    def preferred_auth_index(self, account_id: str) -> str | None:
        account = (account_id or "").strip()
        if not account:
            return None
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT auth_index
                FROM quota_samples
                WHERE account_id = ? AND auth_index != ''
                GROUP BY auth_index
                ORDER BY COUNT(*) DESC, MAX(observed_at) DESC
                LIMIT 1
                """,
                (account,),
            ).fetchone()
        if not row or not row["auth_index"]:
            return None
        return str(row["auth_index"])

    def record_quota_samples(self, windows: Iterable[dict[str, Any]]) -> int:
        payload = []
        for window in windows:
            if window.get("window_kind") not in ("5h", "7d"):
                continue
            auth_index, account_id, feature_name, window_kind = self._identity(window)
            payload.append(
                (
                    auth_index,
                    account_id,
                    feature_name,
                    window_kind,
                    int(window.get("observed_at") or 0),
                    int(window.get("window_start") or 0),
                    int(window.get("window_end") or 0),
                    float(window.get("used_percent") or 0.0),
                )
            )
        if not payload:
            return 0
        with self._connection() as connection:
            before = connection.total_changes
            connection.executemany(
                """
                INSERT OR REPLACE INTO quota_samples (
                    auth_index, account_id, feature_name, window_kind,
                    observed_at, window_start, window_end, used_percent
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
            return connection.total_changes - before

    def record_capacity_estimates(self, windows: Iterable[dict[str, Any]]) -> int:
        written = 0
        with self._connection() as connection:
            for window in windows:
                if window.get("window_kind") != "7d":
                    continue
                percent = float(window.get("used_percent") or 0.0)
                capacity = window.get("inferred_capacity_credit")
                if capacity is None:
                    continue
                consumed = float(window.get("observed_credit") or 0.0)
                capacity_value = float(capacity)
                api_usd, usd_capacity = _codex_dollars(window, consumed, capacity_value)
                observed_at = int(window.get("observed_at") or 0)
                window_start = int(window.get("window_start") or 0)
                if consumed <= 0 or percent <= 0 or capacity_value <= 0 or observed_at <= 0 or window_start <= 0:
                    continue
                auth_index, account_id, feature_name, window_kind = self._identity(window)
                previous = connection.execute(
                    """
                    SELECT consumed, used_percent, api_usd
                    FROM capacity_estimates
                    WHERE auth_index = ? AND account_id = ? AND feature_name = ?
                      AND window_kind = ? AND window_start = ?
                    ORDER BY observed_at DESC
                    LIMIT 1
                    """,
                    (auth_index, account_id, feature_name, window_kind, window_start),
                ).fetchone()
                if previous is not None and _estimate_unchanged(
                    float(previous["consumed"]),
                    float(previous["used_percent"]),
                    None if previous["api_usd"] is None else float(previous["api_usd"]),
                    consumed,
                    percent,
                    api_usd,
                ):
                    continue
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO capacity_estimates (
                        auth_index, account_id, feature_name, window_kind,
                        window_start, observed_at, window_end,
                        consumed, used_percent, capacity, api_usd, usd_capacity
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        auth_index,
                        account_id,
                        feature_name,
                        window_kind,
                        window_start,
                        observed_at,
                        int(window.get("window_end") or 0),
                        consumed,
                        percent,
                        capacity_value,
                        api_usd,
                        usd_capacity,
                    ),
                )
                written += cursor.rowcount
        return written

    def capacity_estimate_series(self, window: dict[str, Any]) -> list[dict[str, Any]]:
        auth_index, account_id, feature_name, window_kind = self._identity(window)
        window_start = int(window.get("window_start") or 0)
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT observed_at, window_start, window_end, consumed, used_percent, capacity, api_usd, usd_capacity
                FROM capacity_estimates
                WHERE auth_index = ? AND account_id = ? AND feature_name = ?
                  AND window_kind = ? AND window_start = ?
                ORDER BY observed_at
                """,
                (auth_index, account_id, feature_name, window_kind, window_start),
            ).fetchall()
        return [dict(row) for row in rows]

    def _period_used_percent(
        self,
        connection: sqlite3.Connection,
        identity_window: dict[str, Any],
        start: int,
        end: int,
    ) -> float:
        auth_index, account_id, feature_name, window_kind = self._identity(identity_window)
        row = connection.execute(
            """
            SELECT used_percent
            FROM quota_samples
            WHERE auth_index = ? AND account_id = ? AND feature_name = ?
              AND window_kind = ? AND observed_at >= ? AND observed_at < ?
              AND used_percent > 0
            ORDER BY observed_at DESC
            LIMIT 1
            """,
            (auth_index, account_id, feature_name, window_kind, start, end),
        ).fetchone()
        return float(row["used_percent"]) if row else 0.0

    def _cycle_starts(
        self,
        connection: sqlite3.Connection,
        identity_window: dict[str, Any],
        current_start: int,
        observed_at: int,
        coverage_start: int,
    ) -> list[int]:
        auth_index, account_id, feature_name, window_kind = self._identity(identity_window)
        rows = connection.execute(
            """
            SELECT window_start, observed_at, used_percent
            FROM quota_samples
            WHERE auth_index = ? AND account_id = ? AND feature_name = ?
              AND window_kind = ? AND observed_at >= ? AND observed_at <= ?
            ORDER BY observed_at
            """,
            (auth_index, account_id, feature_name, window_kind, coverage_start, observed_at),
        ).fetchall()

        starts: list[int] = []
        candidate_start: int | None = None
        candidate_count = 0

        for row in rows:
            start = int(row["window_start"])
            sample_at = int(row["observed_at"])
            used_percent = float(row["used_percent"] or 0.0)
            if used_percent <= 0 and abs(start - sample_at) <= CYCLE_START_TOLERANCE_SECONDS:
                continue
            if not starts:
                starts.append(start)
            elif start <= starts[-1] + CYCLE_START_TOLERANCE_SECONDS:
                candidate_start = None
                candidate_count = 0
            elif candidate_start is None or abs(start - candidate_start) > CYCLE_START_TOLERANCE_SECONDS:
                candidate_start = start
                candidate_count = 1
            else:
                candidate_count += 1
                if candidate_count >= CYCLE_START_CONFIRMATIONS:
                    starts.append(candidate_start)
                    candidate_start = None
                    candidate_count = 0

        starts = [start for start in starts if start <= observed_at]
        if not starts:
            starts.append(current_start)
        elif current_start > starts[-1] + CYCLE_START_TOLERANCE_SECONDS:
            starts.append(current_start)
        elif abs(current_start - starts[-1]) <= CYCLE_START_TOLERANCE_SECONDS:
            starts[-1] = current_start
        return starts

    def _cycle_window_end(
        self,
        connection: sqlite3.Connection,
        identity_window: dict[str, Any],
        cycle_start: int,
        observed_at: int,
    ) -> int | None:
        auth_index, account_id, feature_name, window_kind = self._identity(identity_window)
        row = connection.execute(
            """
            SELECT window_end
            FROM quota_samples
            WHERE auth_index = ? AND account_id = ? AND feature_name = ?
              AND window_kind = ? AND observed_at <= ?
              AND window_start BETWEEN ? AND ?
            ORDER BY observed_at DESC
            LIMIT 1
            """,
            (
                auth_index,
                account_id,
                feature_name,
                window_kind,
                observed_at,
                cycle_start - CYCLE_START_TOLERANCE_SECONDS,
                cycle_start + CYCLE_START_TOLERANCE_SECONDS,
            ),
        ).fetchone()
        return int(row["window_end"]) if row else None

    def cost_periods(
        self,
        generation: int,
        window: dict[str, Any],
        coverage_start: int,
    ) -> list[dict[str, Any]] | None:
        clocks = QuotaWindow(window).cost_clocks()
        if clocks is None:
            return []
        start, window_end, observed_at = clocks
        return self.cost_snapshot(generation, window, start, window_end, observed_at, coverage_start)

    def persist_windows(self, windows: Iterable[dict[str, Any]]) -> None:
        self.record_quota_samples(windows)
        self.record_capacity_estimates(windows)

    def cost_snapshot(
        self,
        expected_generation: int,
        identity_window: dict[str, Any],
        current_start: int,
        current_window_end: int,
        observed_at: int,
        coverage_start: int,
        max_periods: int = 4,
    ) -> list[dict[str, Any]] | None:
        with self._connection() as connection:
            connection.execute("BEGIN")
            completed_generation = int(self._metadata(connection, "completed_generation", "0") or 0)
            if self._metadata(connection, "sync_in_progress") == "1" or completed_generation != expected_generation:
                return None
            starts = self._cycle_starts(
                connection,
                identity_window,
                current_start,
                observed_at,
                coverage_start,
            )
            periods: list[dict[str, Any]] = []
            first_index = max(0, len(starts) - max_periods)
            for index in range(len(starts) - 1, first_index - 1, -1):
                start = starts[index]
                is_current = index == len(starts) - 1
                end = min(observed_at, current_window_end) if is_current else starts[index + 1]
                if start < coverage_start or end <= start:
                    continue
                if not is_current and (end - start) < MIN_HISTORICAL_COST_PERIOD_SECONDS:
                    continue
                if is_current and abs(start - current_start) <= CYCLE_START_TOLERANCE_SECONDS:
                    display_end = current_window_end
                elif is_current:
                    display_end = self._cycle_window_end(connection, identity_window, start, observed_at) or observed_at
                else:
                    display_end = end
                totals = self._totals(connection, start, end)
                used_percent = (
                    float(identity_window.get("used_percent") or 0.0)
                    if is_current
                    else self._period_used_percent(connection, identity_window, start, end)
                )
                periods.append(
                    {
                        "current": is_current,
                        "start": start,
                        "end": end,
                        "display_end": display_end,
                        "totals": totals,
                        "capacity": capacity_from_usage(float(totals.get("credits") or 0.0), used_percent),
                    }
                )
            return periods
