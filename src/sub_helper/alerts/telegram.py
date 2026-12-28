from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
import uuid
from typing import Protocol

from sub_helper.alerts.constants import TELEGRAM_API
from sub_helper.http import request_json


class MessageSender(Protocol):
    def send_html(self, token: str, chat_id: int, text: str, timeout: float) -> int | None: ...

    def delete_message(self, token: str, chat_id: int, message_id: int, timeout: float) -> bool: ...

    def send_photo(
        self, token: str, chat_id: int, png: bytes, timeout: float, caption: str = ""
    ) -> int | None: ...


class TelegramSender:
    def send_html(self, token: str, chat_id: int, text: str, timeout: float) -> int | None:
        if not token:
            return None
        try:
            status, body, _text = request_json(
                "POST",
                f"{TELEGRAM_API}{token}/sendMessage",
                json_body={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=timeout,
            )
        except (urllib.error.URLError, TimeoutError, OSError):
            return None
        if status < 200 or status >= 300 or not isinstance(body, dict) or not body.get("ok"):
            return None
        result = body.get("result")
        if not isinstance(result, dict):
            return None
        message_id = result.get("message_id")
        return int(message_id) if isinstance(message_id, int) else None

    def delete_message(self, token: str, chat_id: int, message_id: int, timeout: float) -> bool:
        if not token:
            return False
        try:
            status, _body, text = request_json(
                "POST",
                f"{TELEGRAM_API}{token}/deleteMessage",
                json_body={"chat_id": chat_id, "message_id": message_id},
                timeout=timeout,
            )
        except (urllib.error.URLError, TimeoutError, OSError):
            return False
        if 200 <= status < 300:
            return True
        return status == 400 and "message to delete not found" in text.lower()

    def send_photo(
        self, token: str, chat_id: int, png: bytes, timeout: float, caption: str = ""
    ) -> int | None:
        if not token or not png:
            return None
        boundary = uuid.uuid4().hex
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n".encode(),
        ]
        if caption:
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n".encode()
                + caption.encode("utf-8")
                + b"\r\n"
            )
        parts.extend(
            [
                (
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"card.png\"\r\n"
                    "Content-Type: image/png\r\n\r\n"
                ).encode(),
                png,
                f"\r\n--{boundary}--\r\n".encode(),
            ]
        )
        req = urllib.request.Request(
            f"{TELEGRAM_API}{token}/sendPhoto",
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace") or "null")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None
        if not isinstance(body, dict) or not body.get("ok") or not isinstance(body.get("result"), dict):
            return None
        message_id = body["result"].get("message_id")
        return int(message_id) if isinstance(message_id, int) else None
