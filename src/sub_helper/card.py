"""View model for the PNG cards.

Built from the same inputs as render.render_usage / render.render_cost and reuses
their helpers so the numbers in the image match the text fallback exactly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sub_helper import render as R


@dataclass(frozen=True)
class Meter:
    label: str
    percent: float
    value: str
    detail: str
    pace: float
    time_note: str


@dataclass(frozen=True)
class UserMeter:
    name: str
    percent: float
    value: str
    over: bool


@dataclass(frozen=True)
class UsageSection:
    title: str
    range: str
    meters: list[Meter]
    users: list[UserMeter]
    hidden_users: int = 0


@dataclass(frozen=True)
class CostLine:
    label: str
    value: str
    estimate: str


@dataclass(frozen=True)
class CostPeriod:
    range: str
    duration: str
    current: bool
    lines: list[CostLine]


@dataclass(frozen=True)
class CostSection:
    title: str
    periods: list[CostPeriod]
    warning: str | None = None


@dataclass(frozen=True)
class Card:
    sections: list[Any]
    warnings: list[str] = field(default_factory=list)


def _window_label(window: dict[str, Any]) -> str:
    kind = str(window.get("window_kind") or "").lower()
    if kind == "7d":
        return "Codex weekly"
    if kind == "5h":
        return "Codex 5h"
    return f"Codex {kind.upper()}"


def display_name(row: dict[str, Any]) -> str:
    from sub_helper.image import drawable

    name = R.user_name(row)[:24]
    if any(drawable(c) and not c.isspace() for c in name):
        return name
    user_id = row.get("user_id")
    return f"user #{user_id}" if user_id not in (None, "") else "user ?"


def _users(summary: dict[str, Any], window: dict[str, Any]) -> tuple[list[UserMeter], int]:
    rows = R.users_for_window(summary, window)
    shown = rows[: R.MAX_USERS_PER_WINDOW]
    out: list[UserMeter] = []
    for row in shown:
        actual = R.user_pool_percent(row)
        expected = float(row.get("expected_share") or 0.0) * 100
        progress = actual / expected * 100 if expected > 0 else 0.0
        out.append(
            UserMeter(
                name=display_name(row),
                percent=progress,
                value=f"{R._fmt_float(progress)}%",
                over=round(progress, 2) > 100,
            )
        )
    return out, len(rows) - len(shown)


def _warnings(summary: dict[str, Any]) -> list[str]:
    out: list[str] = []
    malformed = (summary.get("data_quality") or {}).get("malformed_other_count")
    if malformed:
        out.append(f"Malformed log rows: {malformed}")
    for error in summary.get("provider_errors") or []:
        if isinstance(error, dict):
            out.append("Codex usage unavailable")
    return out


def usage_card(summary: dict[str, Any]) -> Card | None:
    if summary.get("error"):
        return None
    windows = R.summary_windows(summary)
    if not windows:
        return None
    now = R._generated_dt(summary)
    sections: list[UsageSection] = []
    for window in windows:
        used = float(window.get("used_percent") or 0)
        progress = R._window_progress_percent(window, now)
        users, hidden = _users(summary, window)
        sections.append(
            UsageSection(
                title=_window_label(window),
                range=R._window_title_time(window, include_time=True),
                meters=[
                    Meter(
                        "Remaining",
                        used,
                        R._percent(max(0, 100 - used)),
                        f"{R._window_remaining(window, now)} left",
                        pace=progress,
                        time_note=f"Used {R._percent(used)} · Time {R._percent(progress)}",
                    ),
                ],
                users=users,
                hidden_users=hidden,
            )
        )
    return Card(sections=sections, warnings=_warnings(summary))


def cost_card(summary: dict[str, Any], periods: list[dict[str, Any]] | None) -> Card | None:
    if summary.get("error"):
        return None
    windows = [w for w in summary.get("windows", []) if isinstance(w, dict)]
    codex = next((w for w in windows if w.get("window_kind") == "7d"), None)
    if not codex:
        return None
    if periods is None:
        return Card(
            sections=[CostSection(title="Codex API cost estimate", periods=[], warning="Codex ledger sync in progress.")]
        )
    out: list[CostPeriod] = []
    for period in periods:
        totals = period["totals"]
        current = bool(period["current"])
        if not current and int(totals.get("request_count") or 0) == 0:
            continue
        display = {
            **codex,
            "window_start": period["start"],
            "window_end": period["display_end"],
            "duration_end": period["end"] if current else period["display_end"],
        }
        capacity = period["capacity"]
        total_cost = float(totals.get("api_usd") or 0.0)
        credit = float(totals.get("credits") or 0.0)
        estimated = total_cost / credit * capacity if total_cost > 0 and credit > 0 and capacity else None
        lines = [
            CostLine("cost", R.formatted_number(total_cost, currency=True), R.formatted_number(estimated, currency=True)),
            CostLine("credit", R.formatted_number(credit), R.formatted_number(capacity)),
        ]
        out.append(CostPeriod(R._window_title_time(display), R.period_duration(display), current, lines))
    if not out:
        return None
    return Card(sections=[CostSection(title="Codex API cost estimate", periods=out)])
