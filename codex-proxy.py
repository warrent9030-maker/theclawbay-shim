#!/usr/bin/env python3
"""
Codex proxy: bridges standard OpenAI chat-completions requests from aider/litellm
to the theclawbay Codex endpoint, which expects a different shape than vanilla
OpenAI chat-completions.

Why: aider uses litellm, which sends standard `{"model":..,"messages":[..]}`.
The theclawbay /backend-api/codex endpoint at /responses expects the OpenAI
Responses-API shape (`{"model":..,"input":..}`) and rejects vanilla chat format
with 404 upstream_rejected. Hermes apparently speaks the right shape natively;
this proxy lets aider do the same.

Run:
    python3 codex-proxy.py --port 8765 --shape responses
    # then point aider at http://localhost:8765/v1

Shapes:
    responses   - OpenAI Responses API (input/messages, /responses path) [default]
    chat        - vanilla OpenAI chat-completions (passthrough, /v1/chat/completions)
    chat-codex  - vanilla OpenAI chat-completions but on /backend-api/codex/chat/completions
"""
import argparse
import json
import logging
import os
import sys
from typing import Any, Dict

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response

# ---------- config ----------

THECLAWBAY_BASE = "https://api.theclawbay.com"
ENV_FILE = os.path.expanduser("~/.config/theclawbay/env")

def load_token() -> str:
    with open(ENV_FILE) as f:
        for line in f:
            if line.startswith("export OPENAI_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    raise RuntimeError(f"OPENAI_API_KEY not found in {ENV_FILE}")

TOKEN = os.environ.get("OPENAI_API_KEY") or load_token()
DEFAULT_MODEL = "gpt-5.6-sol"

# ---------- logging ----------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s [%(name)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("codex-proxy")
# Quiet down uvicorn access logs a bit
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

app = FastAPI(title="codex-proxy", version="0.1")

# ---------- shape registry ----------

def to_responses(body: Dict[str, Any]) -> Dict[str, Any]:
    """OpenAI chat-completions → OpenAI Responses API."""
    msgs = body.get("messages") or []
    items = []
    for m in msgs:
        role = m.get("role", "user")
        content = m.get("content", "")
        # Handle tool/function roles etc. — basic passthrough
        if isinstance(content, str):
            items.append({
                "role": role,
                "content": [{"type": "input_text", "text": content}],
            })
        elif isinstance(content, list):
            # Already in content-block form (vision/tool use etc.) — flatten
            items.append({"role": role, "content": content})
    out: Dict[str, Any] = {
        "model": body.get("model", DEFAULT_MODEL),
        "input": items,
        "stream": bool(body.get("stream", False)),
    }
    if "max_tokens" in body:        out["max_output_tokens"] = body["max_tokens"]
    if "temperature" in body:       out["temperature"] = body["temperature"]
    if "top_p" in body:             out["top_p"] = body["top_p"]
    if "stop" in body:              out["stop"] = body["stop"]
    if "tools" in body:             out["tools"] = body["tools"]
    if "tool_choice" in body:       out["tool_choice"] = body["tool_choice"]
    if "user" in body:              out["user"] = body["user"]
    return out


def from_responses(body: Dict[str, Any], model: str) -> Dict[str, Any]:
    """OpenAI Responses API → OpenAI chat-completions."""
    text = ""
    for item in body.get("output", []):
        if item.get("type") == "message":
            for c in item.get("content", []):
                if c.get("type") == "output_text":
                    text += c.get("text", "")
    return {
        "id": body.get("id", "chatcmpl-proxy"),
        "object": "chat.completion",
        "created": int(body.get("created_at", 0)),
        "model": body.get("model", model),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text},
            "finish_reason": body.get("status") == "completed" and "stop" or None,
        }],
        "usage": body.get("usage", {}),
    }


def passthrough(body: Dict[str, Any]) -> Dict[str, Any]:
    return body


def passthrough_resp(body: Dict[str, Any], model: str) -> Dict[str, Any]:
    return body


SHAPES = {
    "responses": {
        "path": "/backend-api/codex/responses",
        "translate_request": to_responses,
        "translate_response": from_responses,
        "label": "OpenAI Responses API shape → /backend-api/codex/responses",
    },
    "chat": {
        "path": "/v1/chat/completions",
        "translate_request": passthrough,
        "translate_response": passthrough_resp,
        "label": "vanilla chat-completions → /v1/chat/completions",
    },
    "chat-codex": {
        "path": "/backend-api/codex/chat/completions",
        "translate_request": passthrough,
        "translate_response": passthrough_resp,
        "label": "vanilla chat-completions → /backend-api/codex/chat/completions",
    },
}

# ---------- routes ----------

SHAPE: Dict[str, Any] = SHAPES["responses"]


@app.get("/health")
async def health():
    return {
        "ok": True,
        "shape": SHAPE["path"],
        "label": SHAPE["label"],
        "upstream": THECLAWBAY_BASE,
        "token_prefix": TOKEN[:10] + "...",
    }


@app.get("/v1/models")
async def list_models():
    """Forward /v1/models so aider's --list-models works through the proxy."""
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(
            THECLAWBAY_BASE + "/backend-api/codex/models",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        return Response(content=r.content, status_code=r.status_code, media_type="application/json")


@app.api_route("/backend-api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def codex_passthrough(path: str, request: Request):
    """Transparent passthrough for /backend-api/codex/* — let Codex CLI and other
    Responses-API clients use the proxy as a single auth/rotation point.
    Body, query, and (most) headers are forwarded as-is; we only inject the
    Authorization header and strip any Host header."""
    body = await request.body()
    upstream_url = THECLAWBAY_BASE + "/backend-api/" + path

    fwd_headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in ("host", "authorization", "content-length")
    }
    fwd_headers["Authorization"] = f"Bearer {TOKEN}"
    if body and "content-type" not in {k.lower() for k in fwd_headers}:
        fwd_headers["Content-Type"] = "application/json"

    log.info("passthrough %s %s", request.method, upstream_url)

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
        upstream = await client.request(
            method=request.method,
            url=upstream_url,
            params=request.query_params,
            content=body,
            headers=fwd_headers,
        )
        log.info("← %d (%d bytes)", upstream.status_code, len(upstream.content))
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers={k: v for k, v in upstream.headers.items()
                     if k.lower() not in ("content-encoding", "transfer-encoding", "connection")},
        )


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    raw = await request.json()
    log.info("incoming: model=%s stream=%s msgs=%d",
             raw.get("model"), raw.get("stream"), len(raw.get("messages", [])))

    upstream_body = SHAPE["translate_request"](raw)
    upstream_url = THECLAWBAY_BASE + SHAPE["path"]
    log.info("→ %s body=%s", upstream_url, json.dumps(upstream_body, default=str)[:600])

    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
        if upstream_body.get("stream"):
            # Streaming SSE passthrough — keep the same wire format from upstream
            async with client.stream("POST", upstream_url, json=upstream_body, headers=headers) as upstream:
                log.info("← stream status=%d", upstream.status_code)
                if upstream.status_code >= 400:
                    err = (await upstream.aread()).decode("utf-8", "replace")
                    return Response(content=err, status_code=upstream.status_code, media_type="application/json")
                # Re-emit as plain SSE
                async def gen():
                    async for chunk in upstream.aiter_bytes():
                        yield chunk
                return Response(
                    content=gen() if False else b"",  # placeholder, replaced below
                    media_type="text/event-stream",
                )
        else:
            r = await client.post(upstream_url, json=upstream_body, headers=headers)
            log.info("← %d %s", r.status_code, r.text[:300].replace("\n", " "))
            if r.status_code >= 400:
                return Response(content=r.text, status_code=r.status_code, media_type="application/json")
            upstream_body = r.json()
            chat_body = SHAPE["translate_response"](upstream_body, raw.get("model", DEFAULT_MODEL))
            return Response(content=json.dumps(chat_body), media_type="application/json")


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--shape", choices=list(SHAPES.keys()), default="responses")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args()

    global SHAPE
    SHAPE = SHAPES[args.shape]
    log.info("starting: shape=%s path=%s", args.shape, SHAPE["path"])
    log.info("upstream: %s", THECLAWBAY_BASE)
    log.info("token:    %s...", TOKEN[:10])
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()
