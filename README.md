# sub-helper

Lightweight Codex subscription usage meter and Telegram bot backed by **New API** and **CLIProxyAPI** HTTP management APIs.

Every 5 minutes, a single container:

1. Reads the active Codex OAuth token via **CLIProxyAPI**'s management HTTP API (`/v0/management/auth-files` and `/v0/management/auth-files/download`) and queries upstream Codex quota windows (`5h` / `7d`).
2. Incrementally syncs consumption logs (`type = 2`) for the configured channel via **New API**'s admin HTTP API (`/api/channel/` and `/api/log/`), storing normalized usage, quota samples, and capacity estimates in a local SQLite ledger (`$DATA_DIR/usage-meter.db`).
3. Long-polls Telegram (`getUpdates`) to answer `/usage` and `/cost` with deterministic Pillow-rendered PNG cards (falling back to HTML on render or `sendPhoto` failure), and sends low-quota threshold alerts (`25% / 50% / 75% / 90% / 100%`).

Because all upstream sources are read over HTTP, `sub-helper` can run on any host that can reach your New API and CLIProxyAPI instances (for example, over a private overlay network) with no shared filesystem mounts.

## Configuration

Copy `.env.example` and configure all required environment variables:

| Variable | Required | Description |
| :--- | :---: | :--- |
| `NEW_API_BASE_URL` | Yes | Base URL of your New API instance (e.g. `http://10.0.0.2:3000`). |
| `NEW_API_ACCESS_TOKEN` | Yes | New API admin System Access Token (`Authorization: Bearer ...`). |
| `NEW_API_USER_ID` | No | Admin user ID sent via `New-Api-User` header (default `1`). |
| `NEW_API_CHANNEL_NAME` | Yes | Exact name of the active (`status = 1`) Codex channel in New API. |
| `EXCLUDED_MODELS` | No | Comma-separated model prefixes to ignore during log ingestion. |
| `CLIPROXYAPI_BASE_URL` | Yes | Base URL of your CLIProxyAPI instance (e.g. `http://10.0.0.2:8317`). |
| `CLIPROXYAPI_MANAGEMENT_KEY` | Yes | CLIProxyAPI management Bearer key. |
| `CLIPROXYAPI_AUTH_NOTE` | No | Optional `note` filter when multiple active `codex` auth files exist. |
| `USER_CREDIT_SHARES_JSON` | No | Per-user share mapping JSON (values `> 1` are treated as percentages). |
| `DATA_DIR` | No | Directory for `usage-meter.db`, lockfile, offset, and heartbeat (default `/data`). |
| `LOG_RETENTION_DAYS` | No | Ledger retention window in days (default and minimum `35`). |
| `TZ` / `DISPLAY_TZ` | No | IANA timezone for window date labels (default `Asia/Shanghai`). |
| `COLLECTOR_INTERVAL_SECONDS` | No | Collection interval in seconds (default `300`). |
| `TELEGRAM_BOT_TOKEN` | Daemon | Telegram Bot API token. |
| `TELEGRAM_NOTIFY_CHAT_IDS` | No | Comma-separated chat IDs receiving low-quota alerts. |
| `TELEGRAM_ALLOWED_CHAT_IDS` | No | Comma-separated chat IDs allowed to invoke `/usage` and `/cost` (defaults to `TELEGRAM_NOTIFY_CHAT_IDS`). |

## Usage

### Docker (GHCR)

The container runs as non-root UID/GID `1000:1000`. Ensure the host data directory is writable by UID `1000`:

```bash
mkdir -p ./data && chown 1000:1000 ./data
docker run -d \
  --name sub-helper \
  --restart unless-stopped \
  --env-file .env \
  -v ./data:/data \
  ghcr.io/sidkang/sub-helper:latest
```

### Local Development

Managed with `mise` and `uv` (Python 3.13):

```bash
mise run check
uv run python -m sub_helper --once --print-messages
```

## Pricing

Model rates live in `src/sub_helper/model_prices.toml`. Standard, `:fast`, and long-context (`> 272k` input tokens, API USD only) cards are derived automatically from each `[[models]]` block. For New API `tiered_expr` rows, credits use `quota / 20000 / group_ratio` and API USD scales proportionally.
