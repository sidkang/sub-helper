from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Iterable

from sub_helper.ledger.constants import FAST_PRICING_KEYS, INCREMENTAL_OVERLAP_SECONDS
from sub_helper.ledger.normalize import (
    is_excluded_source_model,
    normalize_source_row,
    pricing_fingerprint,
    scale_usd_to_billed,
)
from sub_helper.ledger.schema import REQUEST_USAGE_COLUMNS
from sub_helper.newapi import NewApiClient
from sub_helper.pricing import PRICING_CUTOVER_AT, api_usd_for_row, base_pricing_key, credits_for_row


@dataclass(frozen=True)
class SyncResult:
    generation: int
    previous_source_id: int
    source_max_id: int
    new_rows: int
    pruned_rows: int
    source_scope_reset: bool
    repriced_rows: int
    elapsed_seconds: float


class IngestMixin:
    def _insert_rows(self, connection: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> int:
        payload = [tuple(row[name] for name in REQUEST_USAGE_COLUMNS) for row in rows]
        if not payload:
            return 0
        before = connection.total_changes
        columns = ", ".join(REQUEST_USAGE_COLUMNS)
        placeholders = ", ".join("?" for _ in REQUEST_USAGE_COLUMNS)
        connection.executemany(
            f"INSERT OR IGNORE INTO request_usage ({columns}) VALUES ({placeholders})",
            payload,
        )
        return connection.total_changes - before

    def _reprice_if_needed(self) -> int:
        fingerprint = pricing_fingerprint()
        with self._connection() as connection:
            if self._metadata(connection, "pricing_fingerprint") == fingerprint:
                return 0
            placeholders = ",".join("?" for _ in FAST_PRICING_KEYS)
            rows = connection.execute(
                f"""
                SELECT provider, source_log_id, created_at, pricing_key,
                       cached_input_tokens, uncached_input_tokens, output_tokens,
                       credits AS existing_credits, billing_mode
                FROM request_usage
                WHERE provider = 'codex'
                  AND created_at >= ?
                  AND pricing_key IN ({placeholders})
                """,
                (PRICING_CUTOVER_AT, *FAST_PRICING_KEYS),
            ).fetchall()
            updates = []
            for row in rows:
                priced_row = dict(row)
                original_key = str(row["pricing_key"] or "")
                base_key = base_pricing_key(original_key)
                table_1x_row = {**priced_row, "pricing_key": base_key}
                table_1x_credits = credits_for_row(table_1x_row) or 0.0
                usd_1x = api_usd_for_row(table_1x_row)
                existing_credits = float(row["existing_credits"] or 0.0)
                if str(row["billing_mode"]) == "tiered_expr":
                    credits = existing_credits
                    api_usd = scale_usd_to_billed(usd_1x, existing_credits, table_1x_credits)
                else:
                    credits = credits_for_row(priced_row) or 0.0
                    api_usd = api_usd_for_row(priced_row)
                updates.append(
                    (
                        credits,
                        api_usd,
                        original_key,
                        str(row["provider"] or "codex"),
                        int(row["source_log_id"]),
                    )
                )
            connection.executemany(
                "UPDATE request_usage SET credits = ?, api_usd = ?, pricing_key = ? WHERE provider = ? AND source_log_id = ?",
                updates,
            )
            self._set_metadata(connection, "pricing_fingerprint", fingerprint)
            return len(updates)

    def sync_from_new_api(
        self,
        client: NewApiClient,
        channel_name: str,
        cutoff: int,
        *,
        excluded_models: tuple[str, ...] = (),
    ) -> SyncResult:
        started_at = time.perf_counter()
        channel_id = client.find_active_channel(channel_name)
        source_scope = f"channel:{channel_name}:{channel_id}"
        source_scope_reset = False

        with self._connection() as connection:
            sync_in_progress = self._metadata(connection, "sync_in_progress") == "1"
            completed_generation = int(self._metadata(connection, "completed_generation", "0") or 0)
            generation = (
                int(self._metadata(connection, "target_generation", str(completed_generation + 1)))
                if sync_in_progress
                else completed_generation + 1
            )
            self._set_metadata(connection, "sync_in_progress", 1)
            self._set_metadata(connection, "target_generation", generation)

            stored_scope = self._metadata(connection, f"source_scope:{channel_name}")
            previous_source_id = int(self._metadata(connection, f"last_source_id:{channel_name}", "0") or 0)
            if previous_source_id == 0:
                legacy_cursor = int(self._metadata(connection, "last_source_id", "0") or 0)
                if legacy_cursor > 0 and stored_scope is None:
                    previous_source_id = legacy_cursor
                    self._set_metadata(connection, f"last_source_id:{channel_name}", legacy_cursor)

            if stored_scope is None:
                # First run or migrated DB without channel-scoped metadata: preserve existing history.
                self._set_metadata(connection, f"source_scope:{channel_name}", source_scope)
            elif stored_scope != source_scope:
                # Channel ID changed: reset request rows for re-backfill, but NEVER delete
                # quota_samples or capacity_estimates (those cannot be rebuilt from New API logs).
                connection.execute("DELETE FROM request_usage WHERE provider = 'codex'")
                previous_source_id = 0
                source_scope_reset = True
                self._set_metadata(connection, f"source_scope:{channel_name}", source_scope)
                self._set_metadata(connection, f"last_source_id:{channel_name}", 0)
                self._set_metadata(connection, f"last_source_created_at:{channel_name}", 0)

            last_created_at = int(self._metadata(connection, f"last_source_created_at:{channel_name}", "0") or 0)
            if previous_source_id > 0 and last_created_at <= 0:
                row = connection.execute(
                    "SELECT COALESCE(MAX(created_at), 0) FROM request_usage WHERE provider = 'codex'"
                ).fetchone()
                last_created_at = int(row[0] or 0)

        repriced_rows = self._reprice_if_needed()

        start_timestamp = (
            max(cutoff, last_created_at - INCREMENTAL_OVERLAP_SECONDS)
            if previous_source_id > 0 and last_created_at > 0
            else cutoff
        )

        # Stream page-by-page into SQLite to keep memory bounded during 35-day backfills.
        # Cursor metadata only advances AFTER all pages complete without error.
        new_rows = 0
        source_max_id = previous_source_id
        max_created_at = last_created_at
        pages = (
            client.iter_log_pages(channel_id, after_id=previous_source_id, start_timestamp=start_timestamp)
            if hasattr(client, "iter_log_pages")
            else [client.fetch_logs(channel_id, after_id=previous_source_id, start_timestamp=start_timestamp)]
        )
        for batch in pages:
            normalized_rows = []
            for row in batch:
                source_max_id = max(source_max_id, int(row.get("id") or 0))
                max_created_at = max(max_created_at, int(row.get("created_at") or 0))
                if not is_excluded_source_model(row, excluded_models):
                    normalized_rows.append(normalize_source_row(row))
            if normalized_rows:
                with self._connection() as connection:
                    new_rows += self._insert_rows(connection, normalized_rows)

        with self._connection() as connection:
            self._set_metadata(connection, f"last_source_id:{channel_name}", source_max_id)
            self._set_metadata(connection, f"last_source_created_at:{channel_name}", max_created_at)
            self._set_metadata(connection, "last_source_id", source_max_id)
            self._set_metadata(connection, "pricing_fingerprint", pricing_fingerprint())

            before = connection.total_changes
            connection.execute("DELETE FROM request_usage WHERE created_at < ?", (cutoff,))
            connection.execute("DELETE FROM quota_samples WHERE observed_at < ?", (cutoff,))
            connection.execute("DELETE FROM capacity_estimates WHERE observed_at < ?", (cutoff,))
            pruned_rows = connection.total_changes - before

        return SyncResult(
            generation=generation,
            previous_source_id=previous_source_id,
            source_max_id=source_max_id,
            new_rows=new_rows,
            pruned_rows=pruned_rows,
            source_scope_reset=source_scope_reset,
            repriced_rows=repriced_rows,
            elapsed_seconds=time.perf_counter() - started_at,
        )

    def finish_snapshot(self, generation: int) -> None:
        with self._connection() as connection:
            target_generation = int(self._metadata(connection, "target_generation", "0") or 0)
            if self._metadata(connection, "sync_in_progress") != "1" or target_generation != generation:
                raise RuntimeError("usage ledger snapshot generation is not active")
            self._set_metadata(connection, "completed_generation", generation)
            self._set_metadata(connection, "sync_complete", 1)
            self._set_metadata(connection, "sync_in_progress", 0)
