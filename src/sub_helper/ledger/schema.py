from __future__ import annotations

import sqlite3

REQUEST_USAGE_COLUMNS = (
    "source_log_id",
    "source_channel_id",
    "provider",
    "created_at",
    "user_id",
    "username",
    "source_model_name",
    "upstream_model_name",
    "model_ratio",
    "request_path",
    "input_tokens",
    "cached_input_tokens",
    "uncached_input_tokens",
    "output_tokens",
    "use_time_seconds",
    "first_response_ms",
    "is_stream",
    "stream_status",
    "pricing_key",
    "source_quota",
    "billing_mode",
    "billing_multiplier",
    "credits",
    "api_usd",
    "is_priced",
    "other_parse_error",
    "unusual_model_ratio",
)


class SchemaMixin:
    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS request_usage (
                    source_log_id INTEGER NOT NULL,
                    source_channel_id INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL DEFAULT 'codex',
                    created_at INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    source_model_name TEXT NOT NULL,
                    upstream_model_name TEXT NOT NULL,
                    model_ratio REAL NOT NULL,
                    request_path TEXT NOT NULL,
                    input_tokens REAL NOT NULL,
                    cached_input_tokens REAL NOT NULL,
                    uncached_input_tokens REAL NOT NULL,
                    output_tokens REAL NOT NULL,
                    use_time_seconds REAL NOT NULL DEFAULT 0,
                    first_response_ms REAL NOT NULL DEFAULT 0,
                    is_stream INTEGER NOT NULL DEFAULT 0,
                    stream_status TEXT NOT NULL DEFAULT '',
                    pricing_key TEXT NOT NULL,
                    source_quota REAL NOT NULL DEFAULT 0,
                    billing_mode TEXT NOT NULL DEFAULT '',
                    billing_multiplier REAL NOT NULL DEFAULT 1,
                    credits REAL NOT NULL,
                    api_usd REAL,
                    is_priced INTEGER NOT NULL,
                    other_parse_error INTEGER NOT NULL,
                    unusual_model_ratio INTEGER NOT NULL,
                    PRIMARY KEY (provider, source_log_id)
                );

                CREATE INDEX IF NOT EXISTS request_usage_created_at
                    ON request_usage(created_at);

                CREATE TABLE IF NOT EXISTS quota_samples (
                    auth_index TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    feature_name TEXT NOT NULL,
                    window_kind TEXT NOT NULL,
                    observed_at INTEGER NOT NULL,
                    window_start INTEGER NOT NULL,
                    window_end INTEGER NOT NULL,
                    used_percent REAL NOT NULL,
                    PRIMARY KEY (auth_index, account_id, feature_name, window_kind, observed_at)
                );

                CREATE INDEX IF NOT EXISTS quota_samples_period
                    ON quota_samples(window_kind, observed_at);

                CREATE TABLE IF NOT EXISTS capacity_estimates (
                    auth_index TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    feature_name TEXT NOT NULL,
                    window_kind TEXT NOT NULL,
                    window_start INTEGER NOT NULL,
                    observed_at INTEGER NOT NULL,
                    window_end INTEGER NOT NULL,
                    consumed REAL NOT NULL,
                    used_percent REAL NOT NULL,
                    capacity REAL NOT NULL,
                    api_usd REAL,
                    usd_capacity REAL,
                    PRIMARY KEY (
                        auth_index, account_id, feature_name, window_kind, window_start, observed_at
                    )
                );
                """
            )
            estimate_columns = {
                str(row["name"]) for row in connection.execute("PRAGMA table_info(capacity_estimates)")
            }
            for name in ("api_usd", "usd_capacity"):
                if name not in estimate_columns:
                    connection.execute(f"ALTER TABLE capacity_estimates ADD COLUMN {name} REAL")

            request_columns = {
                str(row["name"]) for row in connection.execute("PRAGMA table_info(request_usage)")
            }
            for name, definition in (
                ("source_quota", "REAL NOT NULL DEFAULT 0"),
                ("billing_mode", "TEXT NOT NULL DEFAULT ''"),
                ("billing_multiplier", "REAL NOT NULL DEFAULT 1"),
                ("use_time_seconds", "REAL NOT NULL DEFAULT 0"),
                ("first_response_ms", "REAL NOT NULL DEFAULT 0"),
                ("is_stream", "INTEGER NOT NULL DEFAULT 0"),
                ("stream_status", "TEXT NOT NULL DEFAULT ''"),
                ("source_channel_id", "INTEGER NOT NULL DEFAULT 0"),
                ("provider", "TEXT NOT NULL DEFAULT 'codex'"),
                ("api_usd", "REAL"),
            ):
                if name not in request_columns:
                    connection.execute(f"ALTER TABLE request_usage ADD COLUMN {name} {definition}")

    @staticmethod
    def _metadata(connection: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
        row = connection.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    @staticmethod
    def _set_metadata(connection: sqlite3.Connection, key: str, value: object) -> None:
        connection.execute(
            "INSERT INTO metadata (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
