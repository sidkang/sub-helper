# sub-helper Agent Notes

Public repository (`https://github.com/sidkang/sub-helper`).

## Rules

- **Public visibility**: Never commit personal usernames, real chat IDs, private domains, internal IPs, host paths, `.env` files, tokens, or credentials. Keep all personal/deployment configuration externalized via environment variables.
- **VCS**: Colocated `jj` repository; use `jj` rather than `git`. Do not push without explicit approval.
- **Toolchain**: Use `mise` and `uv` (`mise run check`, `mise run test`). Do not create project-local `.venv/` directories.
- **Scope**: Single-provider Codex usage meter & Telegram long-poll bot (`/usage` and `/cost` only). All upstream data comes from New API and CLIProxyAPI HTTP APIs; do not reintroduce local SQLite file mounts, Cloudflare Workers, D1, or `/speed`.
- **Verification**: Run `mise run check` after changes.
