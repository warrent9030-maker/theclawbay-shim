# Why this shim exists

Long story. TL;DR: Cloudflare + OpenAI's protocol migration broke headless access to
`/backend-api/codex/chat/completions` for everyone except clients that already speak the
OpenAI Responses API. Aider doesn't. This shim makes it speak Responses API on the user's
behalf.

## The two events

### 1. OpenAI removed `wire_api=chat` from the Codex CLI in 2026

The official [OpenAI Codex CLI](https://github.com/openai/codex) (a coding agent, not
the API) historically sent requests in OpenAI's standard chat-completions shape
(`{"messages":[…]}`). In early 2026 the maintainers removed that path entirely and
moved everything to the new OpenAI **Responses API** (`{"input":[…]}`), exposed at
`POST /v1/responses`. The error users see when they have an old `wire_api=chat` config
is exactly that:

```
Error: wire_api = "chat" is no longer supported.
       Please update your config.toml to use wire_api = "responses".
```

The Responses API exists because the chat-completions schema doesn't carry enough
information for the new world: reasoning summaries, multi-turn tool-call threading,
server-side truncation, parallel tool calls, image inputs, etc. OpenAI wants clients
to migrate.

### 2. Cloudflare started blocking `/backend-api/codex/chat/completions` on 2026-04-14

[Multiple sources](https://operator.io/blog/debugging-openclaw-codex-backend) confirm
that Cloudflare's edge began returning 403 / DNS errors for the legacy
`/backend-api/codex/chat/completions` path for headless clients (no browser session,
no WebSocket upgrade) around 2026-04-14. The new supported path is
`/backend-api/codex/responses` (Responses API), which still streams SSE normally.

So the Codex protocol migration and the Cloudflare block happened at roughly the
same time, and both push everyone toward the same endpoint: `/responses`.

## What this means for theclawbay

theclawbay mirrors the OpenAI Codex backend at `https://api.theclawbay.com/backend-api/codex/*`,
and follows the same protocol conventions. So:

- ✅ `POST /backend-api/codex/responses` with the Responses API body shape → works
- ❌ `POST /backend-api/codex/chat/completions` with the chat-completions body shape → blocked
- ✅ `POST /v1/chat/completions` → works (this is the *OpenAI-compatible* mirror, not Codex)
- ⚠️ `POST /v1/chat/completions` with GPT-5.6 models on theclawbay → intermittent (gateway outages)

The Codex models (`gpt-5.6-sol`, `gpt-5.6-terra`, etc.) live on the Codex endpoint,
not the OpenAI-compatible one. So if you want those models, you have to use the
Codex protocol — which is Responses API only.

## What this means for aider

Aider uses litellm under the hood, which sends standard OpenAI chat-completions
(`{"model":..., "messages":[...]}`) to whatever `openai-api-base` you set. If you
point it at theclawbay's Codex endpoint with that body shape, Cloudflare blocks it.

The fix is to translate the body to the Responses API shape
(`{"model":..., "input":[...]}`) before forwarding. That's all the proxy does.

## What this means for the Codex CLI

The Codex CLI (v0.130+, currently 0.144.1 as of writing) speaks Responses API
natively. You can point it at theclawbay directly with:

```toml
model = "gpt-5.6-sol"
model_provider = "theclawbay"
wire_api = "responses"

[model_providers.theclawbay]
base_url = "https://api.theclawbay.com/backend-api/codex"
env_key = "THECLAWBAY_API_KEY"
wire_api = "responses"
requires_openai_auth = false
```

No proxy needed. The proxy is only useful if you want a single auth/rotation
point that both aider AND codex share — which is nice but not required.

## References

- theclawbay docs: <https://theclawbay.com/docs>
- OpenAI Responses API spec: <https://platform.openai.com/docs/api-reference/responses>
- OpenClaw debug notes: <https://operator.io/blog/debugging-openclaw-codex-backend>
- Codex CLI wire_api migration: many sources, e.g.
  <https://blog.csdn.net/aurorac/article/details/161915637>
- Hermes "extra_headers" rejection issue: <https://github.com/NousResearch/hermes-agent/issues/26599>
- `codex-as-api` (similar shim, Python): <https://pypi.org/project/codex-as-api/>
- `codex-openai-proxy` (similar shim, Node): <https://libraries.io/npm/@thkdog%2Fcodex-openai-proxy>
