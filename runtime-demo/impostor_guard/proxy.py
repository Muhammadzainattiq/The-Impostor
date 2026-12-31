"""Standalone OpenAI-Compatible Runtime Guard Proxy (port 8787).

Any external agent in any language/framework points OPENAI_BASE_URL=http://127.0.0.1:8787/v1
and passes X-Run-Id, X-Agent-Id, X-Agent-Key, X-Step-Id headers. The proxy verifies the
Gateway key, logs every request/response to the append-only ledger, and forwards to
Adaption Labs (or the deterministic simulator when ADAPTION_API_KEY is unset).
"""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request

from .ledger import KeyRefused, RuntimeLedger
from .llm import adaption_config, call_upstream, is_live_llm

load_dotenv()


def create_proxy_app(ledger: RuntimeLedger | None = None) -> FastAPI:
    store = ledger or RuntimeLedger(
        db_path=os.getenv("GUARD_DB_PATH", ":memory:"),
        secret=os.getenv("GUARD_SECRET", "dev-impostor-secret"),
    )
    app = FastAPI(title="Impostor Runtime Guard Proxy")
    app.state.ledger = store

    @app.get("/guard/health")
    async def health() -> dict[str, Any]:
        cfg = adaption_config()
        return {
            "status": "ok",
            "mode": "adaption_live" if is_live_llm() else "deterministic_sim",
            "adaption_base_url": cfg["base_url"],
            "model": cfg["model"] if is_live_llm() else "adaption-sim",
        }

    @app.post("/v1/chat/completions")
    async def chat_completions(
        request: Request,
        x_run_id: str | None = Header(default=None),
        x_agent_id: str | None = Header(default=None),
        x_agent_key: str | None = Header(default=None),
        x_step_id: str | None = Header(default=None),
        x_internal_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        payload = await request.json()
        gen = 0

        # Strictly enforce Gateway seat key (or internal Detective replay token) — never allow unauthenticated bypass
        if store.verify_internal_token(x_internal_token):
            gen = 0
        else:
            if not (x_run_id and x_agent_id and x_agent_key):
                if x_run_id:
                    store.append(
                        x_run_id,
                        "proxy_refused",
                        agent=x_agent_id,
                        step=x_step_id,
                        data={"why": "missing required X-Run-Id, X-Agent-Id, or X-Agent-Key header"},
                    )
                raise HTTPException(
                    status_code=403,
                    detail="missing required X-Run-Id, X-Agent-Id, or X-Agent-Key header",
                )
            try:
                gen = store.verify_key(x_run_id, x_agent_id, x_agent_key)
            except KeyRefused as exc:
                store.append(x_run_id, "proxy_refused", agent=x_agent_id, step=x_step_id, data={"why": str(exc)})
                raise HTTPException(status_code=403, detail=str(exc))

        if x_run_id:
            store.append(
                x_run_id,
                "proxy_request",
                agent=x_agent_id,
                step=x_step_id,
                data={"gen": gen, "model": payload.get("model", "adaption-default")},
            )

        response = await call_upstream(payload)

        if x_run_id:
            msg = response.get("choices", [{}])[0].get("message", {})
            content = msg.get("content") or ""
            tool_calls = msg.get("tool_calls") or []
            preview = content[:240] if content else f"tool_calls: {[t.get('function', {}).get('name') for t in tool_calls]}"
            store.append(
                x_run_id,
                "proxy_response",
                agent=x_agent_id,
                step=x_step_id,
                data={
                    "gen": gen,
                    "model": response.get("model"),
                    "tokens": response.get("usage", {}).get("total_tokens", 0),
                    "preview": preview,
                },
            )
        return response

    return app


proxy_app = create_proxy_app()
