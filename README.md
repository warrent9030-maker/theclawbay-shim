# theclawbay-shim

Use **aider** and the **Codex CLI** against theclawbay's `/backend-api/codex/responses` endpoint
without the `/chat/completions` failures everyone else hits.

## What this is

Cloudflare started blocking `/backend-api/codex/chat/completions` for headless clients on
**2026-04-14**, and the Codex CLI removed `wire_api=chat` entirely in 2026. Every modern client
(Codex CLI, Hermes, OpenClaw, …) now routes through the **OpenAI Responses API**
(`POST /backend-api/codex/responses`). This repo gives you a tiny local proxy that exposes both
the OpenAI chat-completions shape (for aider) and a transparent passthrough (for the Codex CLI),
so you can use the tools you already know against theclawbay without writing your own adapter.

```
┌────────┐         ┌──────────────────┐         ┌────────────────────────────┐
│ aider  │─────▶   │  codex-proxy     │─────▶   │ api.theclawbay.com         │
│        │ /v1/... │  :8765           │         │ /backend-api/codex/        │
│        │ (chat)  │                  │         │   responses (Responses API)│
├────────┤         │  • /v1/*  → chat │         │                            │
│ codex  │─────▶   │    → responses   │         │  auth: Bearer ca_v1.*      │
│ CLI    │ /backend│  • /backend/*  → │         │  model: gpt-5.6-sol        │
│        │ -api/…  │    passthrough   │         │                            │
└────────┘         └──────────────────┘         └────────────────────────────┘
                          │
                          └─ token from ~/.config/theclawbay/env
```

## Quick start

```bash
git clone https://github.com/<you>/theclawbay-shim.git
cd theclawbay-shim
./setup.sh
# …paste your own ca_v1.* token when prompted…
source ~/.config/theclawbay/env

aider-with-proxy myfile.py          # starts proxy + runs aider
codex-with-proxy exec "refactor x" # starts proxy + runs codex (one-shot)
codex-with-proxy                   # interactive codex REPL
```

That's it. The proxy stays up while a wrapper is running; subsequent `*-with-proxy` calls
re-use it. You can also run `codex` (no wrapper) after the proxy is already up — it just
won't auto-start the proxy for you.

## Requirements

| Tool | Min version | Used for |
|------|-------------|----------|
| Python | 3.10+ | aider, proxy |
| pip   | any | install `aider-chat`, `uvicorn`, `fastapi`, `httpx`, `websockets>=12` |
| Node.js + npm | 18+ | Codex CLI (`npm i -g @openai/codex`) — optional, can be skipped with `--no-codex` |
| theclawbay account | — | to get your own `ca_v1.*` token from the dashboard |

## Each person needs their own token

**Do not share your `ca_v1.*` key.** It's tied to your theclawbay account, your quota, and your
rate limits. Each user gets theirs from the theclawbay dashboard. The setup script writes it to
`~/.config/theclawbay/env` with `chmod 600` — don't commit that file anywhere.

## Files

```
theclawbay-shim/
├── README.md                  ← you are here
├── LICENSE                    ← MIT
├── setup.sh                   ← one-command installer
├── codex-proxy.py             ← the local proxy (FastAPI + uvicorn)
├── aider-with-proxy           ← bash wrapper: starts proxy + execs aider
├── codex-with-proxy           ← bash wrapper: starts proxy + execs codex
├── examples/
│   ├── aider.conf.yml         ← copied to ~/.aider.conf.yml
│   └── codex.config.toml      ← copied to ~/.codex/config.toml
└── docs/
    └── why.md                 ← the long story (Cloudflare block, Responses API migration)
```

## How it works

### `codex-proxy.py` — listens on `127.0.0.1:8765`

| Route | Purpose |
|---|---|
| `GET  /health` | liveness check (returns shape, upstream, token prefix) |
| `GET  /v1/models` | proxies to upstream `/backend-api/codex/models` |
| `POST /v1/chat/completions` | OpenAI chat format → translated to Responses API → upstream |
| `*    /backend-api/{path:path}` | transparent passthrough to upstream `/backend-api/{path}` (for Codex CLI) |

The proxy reads its token from `~/.config/theclawbay/env` and injects `Authorization: Bearer …`
on every forwarded request. Body, query string, and most headers are passed through unchanged.

### `aider-with-proxy` / `codex-with-proxy` — bash wrappers

If the proxy isn't running on `:8765`, the wrapper starts it in the background (logs to
`/tmp/codex-proxy.log`). Then `exec <tool> "$@"`. Use them as drop-ins for `aider` and `codex`:

```bash
aider-with-proxy myfile.py            # aider
codex-with-proxy                      # interactive codex REPL
codex-with-proxy exec "refactor x"    # codex one-shot
codex-with-proxy review               # codex subcommand review
```

Both wrappers are symlinked into `~/.local/bin/` by `setup.sh` and resolve their own
location through symlinks, so they work whether called by absolute path or via PATH.

### Configs

- `~/.aider.conf.yml` — `openai-api-base: http://127.0.0.1:8765/v1`, model `gpt-5.6-sol`
- `~/.codex/config.toml` — `base_url = "http://127.0.0.1:8765/backend-api/codex"`,
  `env_key = "THECLAWBAY_API_KEY"`, `wire_api = "responses"`

Run `aider --list-models openai` or `codex debug models` to confirm the proxy is reachable.

## Available models

The proxy inherits the upstream's Codex catalog. Current as of writing:

| Model | Priority | Notes |
|---|---|---|
| `gpt-5.6-sol` | 1 | latest frontier agentic coding — **default** |
| `gpt-5.6-terra` | 2 | balanced agentic coding |
| `gpt-5.5` | 7 | frontier, complex work |
| `gpt-5.4` | 16 | strong everyday coding |
| `gpt-5.4-mini` | 23 | small/fast — used for `weak-model` in aider |
| `gpt-5.3-codex-spark` | 26 | ultra-fast |

Switch with `aider --model gpt-5.6-terra myfile.py` or by editing the `model` line in
`~/.aider.conf.yml` / `~/.codex/config.toml`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `curl: (7) Failed to connect to 127.0.0.1 port 8765` | proxy not running | run `aider-with-proxy` or `codex-with-proxy` (they auto-start it), or `python3 codex-proxy.py` manually |
| `HTTP 502 Bad Gateway` from theclawbay | theclawbay gateway outage (intermittent) | wait, or check https://theclawbay.com/status |
| `HTTP 401 missing_bearer_token` | theclawbay didn't get the auth header | confirm `THECLAWBAY_API_KEY` is set: `source ~/.config/theclawbay/env && echo $THECLAWBAY_API_KEY` |
| `HTTP 404 upstream_rejected` on `/v1/chat/completions` | upstream is OK but rejecting request shape | the proxy is supposed to translate; make sure you hit `:8765/v1/...`, not the raw host |
| `codex` ignores `base_url` in config | you wrote `api_key` instead of `env_key` | see `examples/codex.config.toml` — `env_key = "THECLAWBAY_API_KEY"` is the right key |
| `codex` errors with `codex-proxy.py not found` when run via `~/.local/bin/codex-with-proxy` | older wrapper version didn't resolve its own symlink | re-run `setup.sh` (≥ v0.1.1) or `cp codex-with-proxy ~/.local/share/theclawbay-shim/` |
| aider doesn't pick up the env | `env-file: ~/.config/theclawbay/env` missing in config | re-run `setup.sh` |

## Manual install (no `setup.sh`)

```bash
# 1. install deps
pip install --user --break-system-packages aider-chat uvicorn fastapi httpx 'websockets>=12'
npm install -g @openai/codex            # optional

# 2. drop the proxy + wrapper anywhere on $PATH
mkdir -p ~/.local/share/theclawbay-shim
cp codex-proxy.py aider-with-proxy ~/.local/share/theclawbay-shim/
chmod +x ~/.local/share/theclawbay-shim/aider-with-proxy
ln -sf ~/.local/share/theclawbay-shim/aider-with-proxy ~/.local/bin/aider-with-proxy

# 3. token + configs (replace TOKEN with your own ca_v1.*)
mkdir -p ~/.config/theclawbay ~/.codex
cat > ~/.config/theclawbay/env <<EOF
export THECLAWBAY_API_KEY='TOKEN'
export OPENAI_API_KEY='TOKEN'
export OPENAI_API_BASE='http://127.0.0.1:8765/v1'
EOF
chmod 600 ~/.config/theclawbay/env
cp examples/aider.conf.yml   ~/.aider.conf.yml
cp examples/codex.config.toml ~/.codex/config.toml
chmod 600 ~/.aider.conf.yml ~/.codex/config.toml

# 4. run
source ~/.config/theclawbay/env
aider-with-proxy
```

## Why does this exist? (Short version)

In 2026, the OpenAI Codex CLI removed `wire_api=chat` entirely. Around the same time,
Cloudflare started blocking `/backend-api/codex/chat/completions` for headless clients
on 2026-04-14. Both happened because OpenAI was migrating the entire Codex protocol to
the **OpenAI Responses API** (their new `POST /responses` endpoint, which supports
reasoning, tools, and SSE streaming natively). `/chat/completions` is now legacy.

theclawbay, which mirrors the OpenAI Codex backend at `/backend-api/codex/*`, follows
the same protocol. So any client that still sends the old chat-completions shape gets
blocked at Cloudflare. Hermes, the Codex CLI, and the official OpenAI agents all
already speak Responses API natively. **Aider does not** — it sends chat-completions
through litellm. This proxy bridges the two.

See [`docs/why.md`](docs/why.md) for the longer story with links.
