from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


@dataclass
class AlertState:
    window_start: int
    window_end: int
    last_used_percent: float
    thresholds: list[int]


def _parse_thresholds(raw: Any) -> list[int]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    out: list[int] = []
    for item in parsed:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


class AlertStore:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS telegram_alerts (
                    window_key TEXT PRIMARY KEY,
                    window_start INTEGER NOT NULL,
                    window_end INTEGER NOT NULL,
                    last_used_percent REAL NOT NULL,
                    thresholds TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS telegram_messages (
                    kind TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    sent_at INTEGER NOT NULL,
                    PRIMARY KEY (kind, chat_id, message_id)
                );
                CREATE INDEX IF NOT EXISTS telegram_messages_chat
                    ON telegram_messages(kind, chat_id, sent_at);
                CREATE TABLE IF NOT EXISTS collector_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            connection.commit()

    def load_alert(self, key: str) -> AlertState | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT window_start, window_end, last_used_percent, thresholds FROM telegram_alerts WHERE window_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        return AlertState(
            window_start=int(row["window_start"] or 0),
            window_end=int(row["window_end"] or 0),
            last_used_percent=float(row["last_used_percent"] or 0),
            thresholds=_parse_thresholds(row["thresholds"]),
        )

    def save_alert(self, key: str, record: AlertState, now: int) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO telegram_alerts (window_key, window_start, window_end, last_used_percent, thresholds, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(window_key) DO UPDATE SET
                    window_start = excluded.window_start,
                    window_end = excluded.window_end,
                    last_used_percent = excluded.last_used_percent,
                    thresholds = excluded.thresholds,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    record.window_start,
                    record.window_end,
                    record.last_used_percent,
                    json.dumps(record.thresholds),
                    now,
                ),
            )
            connection.commit()

    def meta_get(self, key: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute("SELECT value FROM collector_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def meta_set(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO collector_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            connection.commit()

    def meta_delete(self, key: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM collector_meta WHERE key = ?", (key,))
            connection.commit()

    def record_message(self, kind: str, chat_id: int, message_id: int, sent_at: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO telegram_messages (kind, chat_id, message_id, sent_at) VALUES (?, ?, ?, ?)",
                (kind, chat_id, message_id, sent_at),
            )
            connection.commit()

    def list_messages(self, kind: str) -> list[tuple[int, int, int]]:
        with self._connect() as connection:
            return [
                (int(row["chat_id"]), int(row["message_id"]), int(row["sent_at"]))
                for row in connection.execute(
                    "SELECT chat_id, message_id, sent_at FROM telegram_messages WHERE kind = ? ORDER BY sent_at DESC",
                    (kind,),
                )
            ]

    def delete_message_row(self, kind: str, chat_id: int, message_id: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM telegram_messages WHERE kind = ? AND chat_id = ? AND message_id = ?",
                (kind, chat_id, message_id),
            )
            connection.commit()
