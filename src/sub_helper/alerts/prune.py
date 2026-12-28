from __future__ import annotations

from sub_helper.alerts.constants import (
    DELETE_RETRY_SECONDS,
    KEEP_WINDOWS,
    MAX_KEEP,
    PRUNE_DELETE_TIMEOUT_SECONDS,
)
from sub_helper.alerts.store import AlertStore
from sub_helper.alerts.telegram import MessageSender


def _should_keep(age: int, kept_ages: list[int]) -> bool:
    if age > MAX_KEEP:
        return False
    for window_seconds, max_count in KEEP_WINDOWS:
        if age <= window_seconds and len([kept for kept in kept_ages if kept <= window_seconds]) >= max_count:
            return False
    return True


def prune_kind(
    store: AlertStore,
    sender: MessageSender,
    token: str,
    kind: str,
    now: int,
    timeout: float,
) -> None:
    rows = store.list_messages(kind)
    kept_ages: dict[int, list[int]] = {}
    drop: list[tuple[int, int, int]] = []
    for chat_id, message_id, sent_at in rows:
        age = max(0, now - sent_at)
        ages = kept_ages.setdefault(chat_id, [])
        if _should_keep(age, ages):
            ages.append(age)
        else:
            drop.append((chat_id, message_id, sent_at))
    delete_timeout = min(timeout, PRUNE_DELETE_TIMEOUT_SECONDS)
    for chat_id, message_id, sent_at in drop:
        ok = sender.delete_message(token, chat_id, message_id, delete_timeout) if token else False
        age = max(0, now - sent_at)
        if ok or age > DELETE_RETRY_SECONDS:
            store.delete_message_row(kind, chat_id, message_id)


def record_and_prune(
    store: AlertStore,
    sender: MessageSender,
    token: str,
    kind: str,
    chat_id: int,
    message_id: int,
    now: int,
    timeout: float,
) -> None:
    store.record_message(kind, chat_id, message_id, now)
    prune_kind(store, sender, token, kind, now, timeout)
