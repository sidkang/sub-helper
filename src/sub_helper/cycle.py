from __future__ import annotations

import fcntl
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sub_helper.alerts import AlertStore, process_alerts
from sub_helper.card import cost_card, usage_card
from sub_helper.codex import fetch_codex_usage
from sub_helper.ledger import UsageLedger
from sub_helper.newapi import NewApiClient
from sub_helper.render import render_cost, render_usage
from sub_helper.settings import Settings, load_settings, log_retention_cutoff
from sub_helper.summarize import compact_windows, summarize_ledger
from sub_helper.utils import json_dumps


@dataclass(frozen=True)
class CycleResult:
    status: dict[str, Any]
    messages: dict[str, str]
    cards: dict[str, Any] = field(default_factory=dict)
    skipped: bool = False


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json_dumps(payload, pretty=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def _current_window(summary: dict[str, Any], window_kind: str) -> dict[str, Any] | None:
    for window in summary.get("windows", []):
        if isinstance(window, dict) and window.get("window_kind") == window_kind:
            return window
    return None


def _cost_for_window(
    ledger: UsageLedger,
    generation: int,
    window: dict[str, Any] | None,
    min_start: int,
) -> list[dict[str, Any]] | None:
    if not window:
        return None
    return ledger.cost_periods(generation, window, min_start)


def _align_auth_indexes(ledger: UsageLedger, windows: list[dict[str, Any]]) -> None:
    for window in windows:
        if window.get("window_kind") not in ("5h", "7d"):
            continue
        account_id = str(window.get("account_id") or "").strip()
        if not account_id:
            continue
        preferred = ledger.preferred_auth_index(account_id)
        if preferred:
            window["auth_index"] = preferred


def run_cycle(settings: Settings) -> CycleResult:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = settings.data_dir / "collector.lock"
    with lock_path.open("a+") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return CycleResult(status={"skipped": "already running"}, messages={}, skipped=True)
        return _run_once_locked(settings)


def run_once(*, print_messages: bool = False) -> dict[str, Any]:
    settings = load_settings()
    result = run_cycle(settings)
    print(json_dumps(result.status), flush=True)
    if print_messages:
        for key in ("usage", "cost"):
            print(f"\n--- /{key} ---", flush=True)
            print(result.messages.get(key, ""), flush=True)
    return result.status


def _run_once_locked(settings: Settings) -> CycleResult:
    ledger = UsageLedger(settings.data_dir / "usage-meter.db")
    windows = fetch_codex_usage(settings)
    _align_auth_indexes(ledger, windows)

    min_start = log_retention_cutoff(settings)
    client = NewApiClient.from_settings(settings)
    sync_result = ledger.sync_from_new_api(
        client,
        settings.new_api_channel_name,
        min_start,
        excluded_models=settings.excluded_models,
    )
    summary = summarize_ledger(
        windows,
        ledger,
        settings.user_credit_shares,
        min_start,
    )
    ledger.persist_windows(summary.get("windows", []))
    summary["log_min_created_at"] = min_start
    summary["ledger_generation"] = sync_result.generation
    if settings.write_local_json:
        write_json(settings.data_dir / "summary.json", summary)
        write_json(settings.data_dir / "subscription_windows.json", windows)
    ledger.finish_snapshot(sync_result.generation)

    status: dict[str, Any] = {
        "generated_at": summary.get("generated_at"),
        "windows": len(summary.get("windows", [])),
        "ledger_rows": ledger.row_count(),
        "new_rows": sync_result.new_rows,
        "source_cursor": sync_result.source_max_id,
        "ledger_generation": sync_result.generation,
        "source_scope_reset": sync_result.source_scope_reset,
        "repriced_rows": sync_result.repriced_rows,
        "sync_seconds": round(sync_result.elapsed_seconds, 3),
    }
    if summary.get("error"):
        status["error"] = summary.get("error")
        return CycleResult(status=status, messages={})

    cost = _cost_for_window(ledger, sync_result.generation, _current_window(summary, "7d"), min_start)
    messages = {
        "usage": render_usage(summary),
        "cost": render_cost(summary, cost),
    }
    if summary.get("provider_errors"):
        status["provider_errors"] = [
            {"provider": item.get("provider"), "error": item.get("error")}
            for item in summary["provider_errors"]
            if isinstance(item, dict)
        ]
    cards: dict[str, Any] = {}
    try:
        for key, card in (("usage", usage_card(summary)), ("cost", cost_card(summary, cost))):
            if card is not None:
                cards[key] = card
    except Exception:
        traceback.print_exc()
        cards = {}
    process_alerts(
        AlertStore(settings.data_dir / "usage-meter.db"),
        compact_windows(summary),
        messages["usage"],
        bot_token=settings.telegram_bot_token,
        notify_chat_ids=settings.telegram_notify_chat_ids,
        timeout=settings.request_timeout_seconds,
        usage_card=cards.get("usage"),
    )
    status["messages"] = sorted(messages)
    return CycleResult(status=status, messages=messages, cards=cards)
