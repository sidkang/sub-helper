from __future__ import annotations

import sqlite3
from typing import Any

from sub_helper.ledger.window import QuotaWindow
from sub_helper.utils import capacity_from_usage


class QueryMixin:
    @staticmethod
    def _priced_clause(*, priced_only: bool = True) -> str:
        if priced_only:
            return "provider = 'codex' AND (is_priced = 1 OR billing_mode = 'tiered_expr')"
        return "provider = 'codex'"

    def _totals(self, connection: sqlite3.Connection, start: int, end: int) -> dict[str, Any]:
        clause = self._priced_clause(priced_only=True)
        row = connection.execute(
            f"""
            SELECT COUNT(*) AS request_count,
                   COALESCE(SUM(input_tokens), 0) AS input_tokens,
                   COALESCE(SUM(cached_input_tokens), 0) AS cached_input_tokens,
                   COALESCE(SUM(uncached_input_tokens), 0) AS uncached_input_tokens,
                   COALESCE(SUM(output_tokens), 0) AS output_tokens,
                   COALESCE(SUM(credits), 0) AS credits,
                   COALESCE(SUM(api_usd), 0) AS api_usd
            FROM request_usage
            WHERE {clause}
              AND created_at >= ? AND created_at < ?
            """,
            (start, end),
        ).fetchone()
        return dict(row)

    def totals(self, start: int, end: int) -> dict[str, Any]:
        with self._connection() as connection:
            return self._totals(connection, start, end)

    def _aggregate(
        self,
        start: int,
        end: int,
        dimensions: str,
        *,
        priced_only: bool = True,
    ) -> list[dict[str, Any]]:
        if dimensions == "users":
            select = "user_id, username"
            group_by = "user_id, username"
        elif dimensions == "models":
            select = "pricing_key, source_model_name AS model_name"
            group_by = "pricing_key, source_model_name"
        else:
            raise ValueError(f"unsupported aggregation dimensions: {dimensions}")
        clause = self._priced_clause(priced_only=priced_only)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT {select},
                       COUNT(*) AS request_count,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(cached_input_tokens), 0) AS cached_input_tokens,
                       COALESCE(SUM(uncached_input_tokens), 0) AS uncached_input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(credits), 0) AS credits,
                       COALESCE(SUM(api_usd), 0) AS api_usd
                FROM request_usage
                WHERE {clause}
                  AND created_at >= ? AND created_at < ?
                GROUP BY {group_by}
                ORDER BY credits DESC
                """,
                (start, end),
            ).fetchall()
            return [dict(row) for row in rows]

    def pool(self, window: dict[str, Any]) -> dict[str, Any]:
        quota = QuotaWindow(window)
        start, end = quota.usage_bounds()
        totals = self.totals(start, end)
        consumed = quota.consumed(totals)
        return {
            "start": start,
            "end": end,
            "totals": totals,
            "consumed": consumed,
            "capacity": capacity_from_usage(consumed, quota.divisor_percent()),
            "users": self.aggregate_users(start, end),
            "models": self.aggregate_models(start, end, priced_only=False),
        }

    def aggregate_users(self, start: int, end: int) -> list[dict[str, Any]]:
        return self._aggregate(start, end, "users")

    def aggregate_models(self, start: int, end: int, *, priced_only: bool = True) -> list[dict[str, Any]]:
        return self._aggregate(start, end, "models", priced_only=priced_only)

    def data_quality(self, cutoff: int) -> dict[str, Any]:
        with self._connection() as connection:
            malformed = connection.execute(
                "SELECT COUNT(*) FROM request_usage WHERE provider = 'codex' AND created_at >= ? AND other_parse_error = 1",
                (cutoff,),
            ).fetchone()[0]
            unusual = connection.execute(
                """
                SELECT source_model_name AS model_name, model_ratio, pricing_key,
                       COUNT(*) AS request_count
                FROM request_usage
                WHERE provider = 'codex' AND created_at >= ? AND unusual_model_ratio = 1
                GROUP BY source_model_name, model_ratio, pricing_key
                ORDER BY request_count DESC
                """,
                (cutoff,),
            ).fetchall()
            return {
                "malformed_other_count": int(malformed),
                "unusual_model_ratios": [dict(row) for row in unusual],
            }

    def unknown_models(self, cutoff: int) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT source_model_name AS model_name, COUNT(*) AS request_count
                FROM request_usage
                WHERE provider = 'codex' AND created_at >= ? AND pricing_key = 'unknown'
                GROUP BY source_model_name
                ORDER BY request_count DESC
                """,
                (cutoff,),
            ).fetchall()
            return [dict(row) for row in rows]

    def row_count(self) -> int:
        with self._connection() as connection:
            return int(
                connection.execute("SELECT COUNT(*) FROM request_usage WHERE provider = 'codex'").fetchone()[0]
            )

    def is_ready(self) -> bool:
        with self._connection() as connection:
            return (
                self._metadata(connection, "sync_complete") == "1"
                and self._metadata(connection, "sync_in_progress") != "1"
            )
