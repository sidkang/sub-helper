from __future__ import annotations

import argparse

from sub_helper.bot import run_forever
from sub_helper.cycle import CycleResult, run_cycle, run_once
from sub_helper.settings import load_settings

__all__ = ["CycleResult", "main", "run_cycle", "run_once"]


def run_daemon() -> None:
    settings = load_settings()
    if not settings.telegram_bot_token:
        raise SystemExit("missing required environment variable: TELEGRAM_BOT_TOKEN")
    run_forever(settings)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect Codex usage via New API and CLIProxyAPI HTTP APIs and answer Telegram /usage and /cost"
    )
    parser.add_argument("--once", action="store_true", help="run one cycle, print JSON status, and exit")
    parser.add_argument("--print-messages", action="store_true", help="with --once, print rendered /usage and /cost HTML")
    args = parser.parse_args()
    if args.once:
        status = run_once(print_messages=args.print_messages)
        if status.get("error"):
            raise SystemExit(1)
        return
    run_daemon()


if __name__ == "__main__":
    main()
