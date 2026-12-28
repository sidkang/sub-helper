"""Telegram long-poll for /usage and /cost."""

from __future__ import annotations

import html
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sub_helper.alerts import AlertStore, TelegramSender, record_and_prune
from sub_helper.alerts.telegram import MessageSender
from sub_helper.cycle import run_cycle
from sub_helper.http import request_json
from sub_helper.settings import Settings
from sub_helper.utils import json_dumps

COMMANDS = frozenset({"usage", "cost"})
TELEGRAM_API = "https://api.telegram.org/bot"


@dataclass
class ReplyState:
    ok: bool = False
    error: str = "cycle has not succeeded yet"
    messages: dict[str, str] = field(default_factory=dict)
    cards: dict[str, Any] = field(default_factory=dict)
    images: dict[str, bytes] = field(default_factory=dict)


def reply_image(state: ReplyState, command: str) -> bytes | None:
    if not state.ok:
        return None
    if command in state.images:
        return state.images[command]
    card = state.cards.get(command)
    if card is None:
        return None
    try:
        from sub_helper.image import render_png

        png = render_png(card)
    except Exception:
        traceback.print_exc()
        state.cards.pop(command, None)
        return None
    state.images[command] = png
    return png


def command_from_message(message: dict[str, Any]) -> str | None:
    text = str(message.get("text") or "")
    entities = message.get("entities") or []
    if isinstance(entities, list):
        for entity in entities:
            if not isinstance(entity, dict) or entity.get("type") != "bot_command":
                continue
            try:
                offset = int(entity.get("offset") or 0)
                length = int(entity.get("length") or 0)
            except (TypeError, ValueError):
                continue
            if offset != 0 or length <= 0:
                continue
            token = text[offset : offset + length]
            name = token.split("@", 1)[0].removeprefix("/").strip().lower()
            return name or None
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    head = stripped.split(None, 1)[0]
    name = head.split("@", 1)[0].removeprefix("/").strip().lower()
    return name or None


def reply_text(state: ReplyState, command: str) -> str:
    if not state.ok:
        detail = (state.error or "collector error").strip()
        return f"⚠️ {html.escape(detail)}"
    body = state.messages.get(command) or ""
    if not body.strip():
        return "⚠️ empty collector response"
    return body


def apply_cycle(settings: Settings, state: ReplyState) -> dict[str, Any]:
    result = run_cycle(settings)
    if result.skipped:
        print(json_dumps(result.status), flush=True)
        return result.status
    if result.status.get("error") or not result.messages:
        state.ok = False
        state.error = str(result.status.get("error") or "cycle produced no messages")
        state.messages = {}
        state.cards = {}
        state.images = {}
        print(json_dumps(result.status), flush=True)
        return result.status
    state.ok = True
    state.error = ""
    state.messages = dict(result.messages)
    state.cards = dict(result.cards)
    state.images = {}
    print(json_dumps(result.status), flush=True)
    return result.status


def dispatch_message(
    message: dict[str, Any],
    *,
    allowed: set[int],
    state: ReplyState,
    sender: MessageSender,
    store: AlertStore,
    token: str,
    timeout: float,
    now: int | None = None,
) -> None:
    command = command_from_message(message)
    if command is None:
        return
    chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
    try:
        chat_id = int(chat.get("id"))
        user_message_id = int(message.get("message_id"))
    except (TypeError, ValueError):
        return
    if chat_id not in allowed or command not in COMMANDS:
        sender.delete_message(token, chat_id, user_message_id, timeout)
        return
    sent_id = None
    png = reply_image(state, command)
    if png is not None:
        sent_id = sender.send_photo(token, chat_id, png, timeout)
    if sent_id is None:
        sent_id = sender.send_html(token, chat_id, reply_text(state, command), timeout)
    sender.delete_message(token, chat_id, user_message_id, timeout)
    if sent_id is None:
        return
    record_and_prune(store, sender, token, command, chat_id, sent_id, int(time.time()) if now is None else now, timeout)


def clear_webhook(token: str, timeout: float) -> None:
    status, body, _text = request_json(
        "POST",
        f"{TELEGRAM_API}{token}/deleteWebhook",
        json_body={"drop_pending_updates": True},
        timeout=timeout,
    )
    ok = 200 <= status < 300 and isinstance(body, dict) and bool(body.get("ok"))
    if not ok:
        raise SystemExit(f"deleteWebhook failed: HTTP {status}")
    info_status, info, _info_text = request_json(
        "POST",
        f"{TELEGRAM_API}{token}/getWebhookInfo",
        json_body={},
        timeout=timeout,
    )
    url = ""
    if isinstance(info, dict) and isinstance(info.get("result"), dict):
        url = str(info["result"].get("url") or "")
    print(json_dumps({"webhook_cleared": ok, "webhook_info_status": info_status, "webhook_url": url}), flush=True)


def _read_offset(path: Path) -> int:
    try:
        return max(0, int(path.read_text(encoding="utf-8").strip() or "0"))
    except (OSError, ValueError):
        return 0


def _write_offset(path: Path, offset: int) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(str(offset), encoding="utf-8")
    tmp.replace(path)


def _touch(path: Path) -> None:
    path.write_text(str(time.time()), encoding="utf-8")


def poll_updates(token: str, offset: int, wait_seconds: int, timeout: float) -> tuple[int, list[dict[str, Any]], int]:
    body: dict[str, Any] = {
        "timeout": wait_seconds,
        "allowed_updates": ["message"],
    }
    if offset > 0:
        body["offset"] = offset
    status, payload, _text = request_json(
        "POST",
        f"{TELEGRAM_API}{token}/getUpdates",
        json_body=body,
        timeout=timeout + wait_seconds + 5,
    )
    if status == 409:
        return offset, [], 409
    if status < 200 or status >= 300 or not isinstance(payload, dict) or not payload.get("ok"):
        return offset, [], status
    result = payload.get("result")
    updates = [item for item in result if isinstance(item, dict)] if isinstance(result, list) else []
    next_offset = offset
    for update in updates:
        try:
            update_id = int(update.get("update_id"))
        except (TypeError, ValueError):
            continue
        next_offset = max(next_offset, update_id + 1)
    return next_offset, updates, status


def run_forever(settings: Settings) -> None:
    if not settings.telegram_bot_token:
        raise SystemExit("missing required environment variable: TELEGRAM_BOT_TOKEN")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    clear_webhook(settings.telegram_bot_token, settings.request_timeout_seconds)
    state = ReplyState()
    store = AlertStore(settings.data_dir / "usage-meter.db")
    sender = TelegramSender()
    allowed = set(settings.telegram_allowed_chat_ids)
    offset_path = settings.data_dir / "telegram.offset"
    heartbeat = settings.data_dir / "heartbeat"
    offset = _read_offset(offset_path)
    next_cycle = 0.0
    print(
        json_dumps(
            {
                "mode": "long-poll",
                "interval_seconds": settings.collector_interval_seconds,
                "commands": sorted(COMMANDS),
            }
        ),
        flush=True,
    )
    while True:
        now = time.time()
        if now >= next_cycle:
            try:
                apply_cycle(settings, state)
            except Exception as exc:
                traceback.print_exc()
                state.ok = False
                state.error = f"{type(exc).__name__}: {exc}"
                state.messages = {}
                state.cards = {}
                state.images = {}
            next_cycle = time.time() + settings.collector_interval_seconds
            if state.ok:
                _touch(heartbeat)
        remaining = next_cycle - time.time()
        wait = max(1, min(settings.telegram_poll_timeout_seconds, int(remaining)))
        try:
            offset, updates, status = poll_updates(
                settings.telegram_bot_token,
                offset,
                wait,
                settings.request_timeout_seconds,
            )
        except Exception:
            traceback.print_exc()
            time.sleep(2)
            continue
        if status == 409:
            clear_webhook(settings.telegram_bot_token, settings.request_timeout_seconds)
            continue
        if status and status >= 300:
            print(json_dumps({"getUpdates": status}), flush=True)
            time.sleep(2)
            continue
        if updates:
            _write_offset(offset_path, offset)
        for update in updates:
            message = update.get("message")
            if not isinstance(message, dict):
                continue
            try:
                dispatch_message(
                    message,
                    allowed=allowed,
                    state=state,
                    sender=sender,
                    store=store,
                    token=settings.telegram_bot_token,
                    timeout=settings.request_timeout_seconds,
                )
            except Exception:
                traceback.print_exc()
        if state.ok:
            _touch(heartbeat)
