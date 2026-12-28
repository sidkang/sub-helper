from __future__ import annotations

THRESHOLDS = [25, 50, 75, 90, 100]
REARM_MARGIN = 5
MIN_INTERVAL_SECONDS = 60
CYCLE_START_TOLERANCE_SECONDS = 10 * 60
TELEGRAM_API = "https://api.telegram.org/bot"
KEEP_WINDOWS: tuple[tuple[int, int], ...] = (
    (4 * 3600, 1),
    (8 * 3600, 2),
    (12 * 3600, 3),
)
MAX_KEEP = KEEP_WINDOWS[-1][0]
DELETE_RETRY_SECONDS = 48 * 3600
PRUNE_DELETE_TIMEOUT_SECONDS = 5.0
ALERT_KIND = "alert"
COMMAND_MESSAGE_KINDS = frozenset({"usage", "cost"})
