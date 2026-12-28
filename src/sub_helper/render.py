from __future__ import annotations

import html
import os
import unicodedata
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from string import Template
from typing import Any
from zoneinfo import ZoneInfo

from sub_helper.ledger.window import QuotaWindow
from sub_helper.summarize import usage_metric

WINDOW_KINDS = {"5h", "7d"}
MAX_USERS_PER_WINDOW = 8
WINDOW_BAR_WIDTH = 14
USER_BAR_WIDTH = 18


def _display_tz() -> ZoneInfo:
    name = (os.environ.get("DISPLAY_TZ") or os.environ.get("TZ") or "Asia/Shanghai").strip()
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def _templates_dir() -> Path:
    return Path(__file__).resolve().parent / "templates"


@lru_cache(maxsize=None)
def _template(name: str) -> Template:
    return Template((_templates_dir() / name).read_text(encoding="utf-8"))


def _fill(name: str, **values: str) -> str:
    return _template(name).substitute(**values)


def _fmt_float(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except Exception:
        return str(value)


def _dt(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), UTC).astimezone(_display_tz())
    except Exception:
        return None


def _fmt_duration(seconds: float, *, compact_hours: bool = False) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if compact_hours and not days:
        return f"{seconds / 3600:.2f}H"
    if days:
        return f"{days}D {hours}H"
    if hours:
        return f"{hours}H {minutes}m"
    return f"{minutes}m"


def _generated_dt(summary: dict[str, Any]) -> datetime:
    tz = _display_tz()
    raw = summary.get("generated_at")
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw).astimezone(tz)
        except Exception:
            pass
    return datetime.now(tz)


def _window_title_time(window: dict[str, Any], *, include_time: bool = False) -> str:
    start = _dt(window.get("window_start"))
    end = _dt(window.get("window_end"))
    if not start or not end:
        return "n/a"
    if str(window.get("window_kind") or "") == "5h":
        return f"{start.strftime('%H:%M')} → {end.strftime('%H:%M')}"
    if include_time:
        return f"{start.strftime('%m-%d %H:%M')} → {end.strftime('%m-%d %H:%M')}"
    return f"{start.strftime('%m-%d')} → {end.strftime('%m-%d')}"


def _progress_bar(percent: float, width: int = 10) -> str:
    filled = min(width, max(0, round(percent / 100 * width)))
    return "█" * filled + "░" * (width - filled)


def _window_progress_percent(window: dict[str, Any], now: datetime) -> float:
    start = _dt(window.get("window_start"))
    end = _dt(window.get("window_end"))
    if not start or not end or end <= start:
        return 0.0
    total = (end - start).total_seconds()
    elapsed = min(total, max(0.0, (now - start).total_seconds()))
    return min(100.0, elapsed / total * 100)


def _window_remaining(window: dict[str, Any], now: datetime) -> str:
    end = _dt(window.get("window_end"))
    if not end:
        return "n/a"
    remaining = max(0.0, (end - now).total_seconds())
    return _fmt_duration(remaining, compact_hours=str(window.get("window_kind") or "") == "5h")


def _percent(value: Any) -> str:
    return f"{_fmt_float(value)}%"


def _fixed_percent(value: Any) -> str:
    return f"{_percent(value):>6}"


def _fixed_remaining(value: str) -> str:
    return f"{value:>6}"


def display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in ("F", "W") else 1 for char in text)


def render_window_title(kind: str, window: dict[str, Any]) -> str:
    raw_kind = str(window.get("window_kind") or kind or "").lower()
    if raw_kind == "7d":
        label = "Codex 周窗口"
    elif raw_kind == "5h":
        label = "Codex 5h 窗口"
    else:
        label = f"Codex {kind} 窗口"
    spaces = " " * max(3, 18 - display_width(label))
    return f"<b>{label}</b>{spaces}(<code>{_window_title_time(window, include_time=True)}</code>)"


def render_window(window: dict[str, Any], now: datetime) -> list[str]:
    kind = str(window.get("window_kind") or "").upper()
    used = float(window.get("used_percent") or 0)
    progress = _window_progress_percent(window, now)
    return [
        render_window_title(kind, window),
        "",
        f"时间  <code>{_progress_bar(progress, WINDOW_BAR_WIDTH)} {_fixed_percent(progress)}</code> · 剩 <code>{_fixed_remaining(_window_remaining(window, now))}</code>",
        f"额度  <code>{_progress_bar(used, WINDOW_BAR_WIDTH)} {_fixed_percent(used)}</code> · 剩 <code>{_fixed_percent(max(0, 100 - used))}</code>",
    ]


def user_name(row: dict[str, Any]) -> str:
    return str(row.get("username") or row.get("user_id") or "unknown")


def usage_share_of_capacity(row: dict[str, Any]) -> float | None:
    usage = usage_metric(row)
    capacity = row.get("inferred_capacity_credit")
    if capacity is None:
        capacity = row.get("final_capacity_credit")
    try:
        capacity_value = float(capacity)
    except Exception:
        return row.get("share_of_capacity")
    if capacity_value <= 0:
        return row.get("share_of_capacity")
    return usage / capacity_value


def user_pool_percent(row: dict[str, Any]) -> float:
    return (usage_share_of_capacity(row) or 0.0) * 100


def render_user(row: dict[str, Any], name_width: int) -> str:
    username = user_name(row)[:24]
    actual_share = user_pool_percent(row)
    expected_percent = float(row.get("expected_share") or 0.0) * 100
    quota_progress = actual_share / expected_percent * 100 if expected_percent > 0 else 0.0
    quota = f"{_progress_bar(quota_progress, USER_BAR_WIDTH)} {_fmt_float(quota_progress):>6}%"
    line = f"{username:<{name_width}}  {quota}"
    suffix = " ⚠️" if row.get("over_expected") else ""
    return f"<code>{html.escape(line)}</code>{html.escape(suffix)}"


def summary_windows(summary: dict[str, Any]) -> list[dict[str, Any]]:
    return [window for window in (summary.get("windows") or []) if window.get("window_kind") in WINDOW_KINDS]


def user_has_quota_usage(row: dict[str, Any]) -> bool:
    share = row.get("expected_share")
    try:
        if share is None or float(share) <= 0:
            return False
    except Exception:
        return False
    try:
        return usage_metric(row) > 0
    except Exception:
        return False


def users_for_window(summary: dict[str, Any], window: dict[str, Any]) -> list[dict[str, Any]]:
    quota = QuotaWindow(window)
    return [
        row
        for row in (summary.get("user_window_usage") or [])
        if quota.same_pool(row) and user_has_quota_usage(row)
    ]


def render_window_users(users: list[dict[str, Any]]) -> list[str]:
    if not users:
        return []
    shown_users = users[:MAX_USERS_PER_WINDOW]
    name_width = max(6, min(24, max(len(user_name(row)[:24]) for row in shown_users)))
    lines = [""]
    lines.extend(render_user(row, name_width) for row in shown_users)
    hidden_count = len(users) - len(shown_users)
    if hidden_count > 0:
        lines.append(f"…另有 {hidden_count} 位用户未显示")
    return lines


def render_window_block(summary: dict[str, Any], window: dict[str, Any], now: datetime) -> str:
    block = [*render_window(window, now), *render_window_users(users_for_window(summary, window))]
    return "<blockquote>" + "\n".join(block) + "</blockquote>"


def render_data_quality(summary: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    malformed = (summary.get("data_quality") or {}).get("malformed_other_count")
    if malformed:
        lines.extend(["", f"异常日志：{malformed} 行"])
    for error in summary.get("provider_errors") or []:
        if isinstance(error, dict):
            lines.extend(["", "⚠️ Codex usage unavailable"])
    return lines


def render_usage(summary: dict[str, Any]) -> str:
    if summary.get("error"):
        return f"⚠️ Usage meter error: {summary['error']}"
    now = _generated_dt(summary)
    windows = summary_windows(summary)
    if not windows:
        lines = ["⚠️ No subscription windows found."]
        for error in summary.get("provider_errors") or []:
            if isinstance(error, dict) and error.get("error"):
                lines.append(f"⚠️ codex: {error.get('error')}")
        return "\n".join(lines)
    lines: list[str] = []
    for window in windows:
        lines.extend(["", render_window_block(summary, window, now)])
    quality = render_data_quality(summary)
    sections = "\n".join(lines)
    data_quality = ("\n" + "\n".join(quality)) if quality else ""
    return _fill("usage.html", sections=sections, data_quality=data_quality).rstrip("\n")


def formatted_number(value: float | None, *, currency: bool = False) -> str:
    if value is None:
        return "n/a"
    digits = 4 if currency and abs(value) < 0.01 else 2
    prefix = "$" if currency else ""
    return f"{prefix}{value:,.{digits}f}"


def period_duration(window: dict[str, Any]) -> str:
    start = int(window.get("window_start") or 0)
    end = int(window.get("duration_end") or window.get("window_end") or 0)
    total_hours = max(0, round((end - start) / 3600))
    days, hours = divmod(total_hours, 24)
    return f"{days}D {hours}H" if days else f"{hours}H"


def render_cost_window(window: dict[str, Any], totals: dict[str, Any], capacity: float | None) -> str:
    total_cost = float(totals.get("api_usd") or 0.0)
    credit = float(totals.get("credits") or 0.0)
    estimated = total_cost / credit * capacity if total_cost > 0 and credit > 0 and capacity else None
    date_range = f"({_window_title_time(window)})"
    duration = period_duration(window)
    return "\n".join(
        [
            f"{date_range}  {duration:>6}",
            f"{'cost':<8}{formatted_number(total_cost, currency=True):>15} / {formatted_number(estimated, currency=True):>11}",
            f"{'credit':<8}{formatted_number(credit):>15} / {formatted_number(capacity):>11}",
        ]
    )


def render_cost(summary: dict[str, Any], periods: list[dict[str, Any]] | None) -> str:
    if summary.get("error"):
        return f"⚠️ Usage meter error: {summary['error']}"
    current_window = next(
        (
            window
            for window in summary.get("windows", [])
            if isinstance(window, dict) and window.get("window_kind") == "7d"
        ),
        None,
    )
    if not current_window:
        return "⚠️ No weekly cost windows found."
    if periods is None:
        return "⚠️ Codex ledger sync in progress."
    blocks: list[str] = []
    for period in periods:
        totals = period["totals"]
        is_current = bool(period["current"])
        if not is_current and int(totals.get("request_count") or 0) == 0:
            continue
        display_window = {
            **current_window,
            "window_start": period["start"],
            "window_end": period["display_end"],
            "duration_end": period["end"] if is_current else period["display_end"],
        }
        blocks.append(render_cost_window(display_window, totals, period["capacity"]))
    if not blocks:
        return "⚠️ No weekly cost windows found."
    return _fill(
        "cost_section.html",
        title="💸 Codex API 成本估算",
        blocks=html.escape("\n".join(blocks)),
    ).rstrip("\n")


def render_alert(notices: list[str], usage_html: str | None) -> str:
    return _fill(
        "alert.html",
        notices="；".join(notices),
        usage_html=usage_html or "",
    ).rstrip("\n")
