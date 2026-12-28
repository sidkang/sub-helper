from __future__ import annotations

import json
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sub_helper.alerts.constants import (
    ALERT_KIND,
    CYCLE_START_TOLERANCE_SECONDS,
    MIN_INTERVAL_SECONDS,
    REARM_MARGIN,
    THRESHOLDS,
)
from sub_helper.alerts.prune import record_and_prune
from sub_helper.alerts.store import AlertState, AlertStore
from sub_helper.alerts.telegram import MessageSender, TelegramSender
from sub_helper.render import render_alert


@dataclass
class PendingAlert:
    text: str
    notices: list[str]
    updates: dict[str, list[int]]
    chat_ids: list[int] | None = None
    phrases: dict[str, str] = field(default_factory=dict)


def window_key(window: dict[str, Any]) -> str:
    return ":".join(
        [
            "codex",
            str(window.get("auth_index") or ""),
            str(window.get("account_id") or ""),
            str(window.get("feature_name") or "default"),
            str(window.get("window_kind") or ""),
        ]
    )


def within_cycle(left: int, right: int) -> bool:
    return abs(left - right) <= CYCLE_START_TOLERANCE_SECONDS


def same_alert(left: AlertState, right: AlertState) -> bool:
    return (
        within_cycle(left.window_start, right.window_start)
        and within_cycle(left.window_end, right.window_end)
        and left.thresholds == right.thresholds
    )


def notice_line(kind: str, max_hit: int) -> str:
    return f"Codex {kind.upper()} 到达 {max_hit}%"


def alert_item_name(window: dict[str, Any]) -> str:
    kind = str(window.get("window_kind") or "").lower()
    if kind == "5h":
        return "Codex 5h"
    return "Codex"


def format_percent(value: float) -> str:
    rounded = round(float(value), 2)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


def quota_phrase(window: dict[str, Any]) -> str:
    used = float(window.get("used_percent") or 0)
    remaining = max(0.0, 100.0 - used)
    return f"{alert_item_name(window)} {format_percent(remaining)}% left"


def caption_line(phrases: dict[str, str]) -> str:
    body = ", ".join(phrases.values())
    return f"Low quota: {body}" if body else ""


def merge_phrases(left: dict[str, str], right: dict[str, str]) -> dict[str, str]:
    merged = {key: right.get(key, phrase) for key, phrase in left.items()}
    for key, phrase in right.items():
        if key not in merged:
            merged[key] = phrase
    return merged


def render_alert_png(card: Any) -> bytes | None:
    if card is None:
        print("alert png skipped; no usage card; sending text fallback", file=sys.stderr, flush=True)
        return None
    try:
        from sub_helper.image import render_png

        png = render_png(card)
    except Exception:
        traceback.print_exc()
        print("alert png render failed; sending text fallback", file=sys.stderr, flush=True)
        return None
    if not png:
        print("alert png render returned empty image; sending text fallback", file=sys.stderr, flush=True)
        return None
    return png


def merge_notices(left: list[str], right: list[str]) -> list[str]:
    seen = set(left)
    merged = list(left)
    for notice in right:
        if notice not in seen:
            seen.add(notice)
            merged.append(notice)
    return merged


def merge_updates(left: dict[str, list[int]], right: dict[str, list[int]]) -> dict[str, list[int]]:
    merged = {key: list(value) for key, value in left.items()}
    for key, hit in right.items():
        merged[key] = sorted(set([*(left.get(key) or []), *hit]))
    return merged


def has_new_thresholds(pending: PendingAlert | None, updates: dict[str, list[int]]) -> bool:
    if not pending:
        return bool(updates)
    for key, hit in updates.items():
        known = set(pending.updates.get(key) or [])
        if any(threshold not in known for threshold in hit):
            return True
    return False


def pending_hits(pending: PendingAlert | None, key: str) -> list[int]:
    return pending.updates.get(key) or [] if pending else []


def parse_pending(raw: str | None) -> PendingAlert | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    notices_raw = parsed.get("notices")
    notices = [item for item in notices_raw if isinstance(item, str) and item] if isinstance(notices_raw, list) else []
    chat_raw = parsed.get("chatIds", parsed.get("chat_ids"))
    chat_ids: list[int] | None = None
    if isinstance(chat_raw, list):
        parsed_ids = []
        for item in chat_raw:
            try:
                parsed_ids.append(int(item))
            except (TypeError, ValueError):
                continue
        chat_ids = parsed_ids or None
    updates_raw = parsed.get("updates") or {}
    updates: dict[str, list[int]] = {}
    if isinstance(updates_raw, dict):
        for key, hit in updates_raw.items():
            if not isinstance(hit, list):
                continue
            parsed_hit: list[int] = []
            for item in hit:
                try:
                    parsed_hit.append(int(item))
                except (TypeError, ValueError):
                    continue
            updates[str(key)] = parsed_hit
    text = str(parsed.get("text") or "")
    phrases_raw = parsed.get("phrases") or {}
    phrases: dict[str, str] = {}
    if isinstance(phrases_raw, dict):
        for key, phrase in phrases_raw.items():
            if isinstance(phrase, str) and phrase:
                phrases[str(key)] = phrase
    if not text and not notices and not phrases:
        return None
    return PendingAlert(text=text, notices=notices, updates=updates, chat_ids=chat_ids, phrases=phrases)


def _pending_payload(pending: PendingAlert) -> str:
    payload: dict[str, Any] = {
        "text": pending.text,
        "notices": pending.notices,
        "updates": pending.updates,
        "phrases": pending.phrases,
    }
    if pending.chat_ids:
        payload["chatIds"] = pending.chat_ids
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def notify_targets(notify: list[int], pending: PendingAlert | None = None) -> list[int]:
    allowed = set(notify)
    requested = pending.chat_ids if pending and pending.chat_ids else notify
    out: list[int] = []
    seen: set[int] = set()
    for chat_id in requested:
        if chat_id in allowed and chat_id not in seen:
            seen.add(chat_id)
            out.append(chat_id)
    return out


def save_pending(store: AlertStore, pending: PendingAlert) -> None:
    serialized = _pending_payload(pending)
    if store.meta_get("alert_pending") == serialized:
        return
    store.meta_set("alert_pending", serialized)


def arm_pending(store: AlertStore, pending: PendingAlert, now: int) -> None:
    for key, hit in pending.updates.items():
        current = store.load_alert(key) or AlertState(
            window_start=0, window_end=0, last_used_percent=0, thresholds=[]
        )
        current.thresholds = sorted(set([*current.thresholds, *hit]))
        store.save_alert(key, current, now)
    store.meta_set("alert_last_sent_at", str(now))
    store.meta_delete("alert_pending")


def flush_alert(
    store: AlertStore,
    sender: MessageSender,
    token: str,
    notify: list[int],
    pending: PendingAlert,
    now: int,
    timeout: float,
    load_png: Callable[[], bytes | None] | None = None,
) -> bool:
    targets = notify_targets(notify, pending)
    if not targets:
        if not notify:
            return False
        arm_pending(store, pending, now)
        return True
    if not token:
        save_pending(store, pending)
        return False
    caption = caption_line(pending.phrases)
    png = load_png() if load_png and caption else None
    if caption and png is None:
        caption = ""
    failed: list[int] = []
    sent = 0
    for chat_id in targets:
        if png and caption:
            message_id = sender.send_photo(token, chat_id, png, timeout, caption=caption)
        else:
            message_id = sender.send_html(token, chat_id, pending.text, timeout)
        if message_id is not None:
            sent += 1
            record_and_prune(store, sender, token, ALERT_KIND, chat_id, message_id, now, timeout)
        else:
            failed.append(chat_id)
    if failed:
        save_pending(
            store,
            PendingAlert(
                text=pending.text,
                notices=pending.notices,
                updates=pending.updates,
                chat_ids=failed,
                phrases=pending.phrases,
            ),
        )
        if sent > 0:
            store.meta_set("alert_last_sent_at", str(now))
        return False
    arm_pending(store, pending, now)
    return True


def process_alerts(
    store: AlertStore,
    windows: list[dict[str, Any]],
    usage_html: str | None,
    *,
    bot_token: str,
    notify_chat_ids: list[int] | tuple[int, ...],
    timeout: float = 60,
    now: int | None = None,
    sender: MessageSender | None = None,
    usage_card: Any = None,
) -> None:
    notify = list(notify_chat_ids)
    token = bot_token or ""
    clock = int(time.time()) if now is None else now
    mail = sender or TelegramSender()
    rendered: dict[str, bytes | None] = {}

    def load_png() -> bytes | None:
        if "png" not in rendered:
            rendered["png"] = render_alert_png(usage_card)
        return rendered["png"]

    last_sent = int(store.meta_get("alert_last_sent_at") or 0)
    pending = parse_pending(store.meta_get("alert_pending"))
    if pending and clock - last_sent >= MIN_INTERVAL_SECONDS:
        if flush_alert(store, mail, token, notify, pending, clock, timeout, load_png):
            last_sent = clock
            pending = None
        else:
            pending = parse_pending(store.meta_get("alert_pending"))

    notices: list[str] = []
    updates: dict[str, list[int]] = {}
    phrases: dict[str, str] = {}
    for window in windows:
        kind = str(window.get("window_kind") or "")
        if kind not in {"5h", "7d"}:
            continue
        used = float(window.get("used_percent") or 0)
        key = window_key(window)
        loaded = store.load_alert(key)
        window_start = int(window.get("window_start") or 0)
        window_end = int(window.get("window_end") or 0)
        record = AlertState(
            window_start=window_start,
            window_end=window_end,
            last_used_percent=used,
            thresholds=list(loaded.thresholds) if loaded else [],
        )
        if loaded and abs(window_start - loaded.window_start) > CYCLE_START_TOLERANCE_SECONDS:
            record.thresholds = []
        record.thresholds = [threshold for threshold in record.thresholds if used >= threshold - REARM_MARGIN]
        if not loaded or not same_alert(loaded, record):
            store.save_alert(key, record, clock)
        hit = [
            threshold
            for threshold in THRESHOLDS
            if used >= threshold
            and threshold not in record.thresholds
            and threshold not in pending_hits(pending, key)
        ]
        if not hit:
            continue
        updates[key] = hit
        notices.append(notice_line(kind, max(hit)))
        phrases[key] = quota_phrase(window)
    if not notices:
        return

    new_threshold = has_new_thresholds(pending, updates)
    next_pending = PendingAlert(
        notices=merge_notices(pending.notices if pending else [], notices),
        updates=merge_updates(pending.updates if pending else {}, updates),
        text="",
        chat_ids=notify if new_threshold or not (pending and pending.chat_ids) else pending.chat_ids,
        phrases=merge_phrases(pending.phrases if pending else {}, phrases),
    )
    next_pending.text = (
        render_alert(next_pending.notices, usage_html)
        if next_pending.notices
        else (pending.text if pending else render_alert(notices, usage_html))
    )
    if pending or clock - last_sent < MIN_INTERVAL_SECONDS:
        save_pending(store, next_pending)
        return
    flush_alert(store, mail, token, notify, next_pending, clock, timeout, load_png)
