"""One-command launcher that starts BOTH:
  1. Impostor Runtime Guard Proxy on http://127.0.0.1:8787  (OpenAI-compatible /v1/chat/completions)
  2. Support & Refund Multi-Agent App on http://127.0.0.1:8080 (calls the Proxy via OPENAI_BASE_URL)
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from impostor_guard.ledger import RuntimeLedger
from impostor_guard.proxy import create_proxy_app
from support_app.server import create_support_app

load_dotenv()


async def main() -> None:
    guard_host = os.getenv("GUARD_HOST", "127.0.0.1")
    guard_port = int(os.getenv("GUARD_PORT", "8787"))
    app_host = os.getenv("APP_HOST", "127.0.0.1")
    app_port = int(os.getenv("APP_PORT", "8080"))

    db_path = Path(__file__).parent / "runtime_ledger.db"
    ledger = RuntimeLedger(db_path=db_path, secret=os.getenv("GUARD_SECRET", "dev-impostor-secret"))
    proxy_base_url = os.getenv("OPENAI_BASE_URL", f"http://{guard_host}:{guard_port}/v1")

    proxy_app = create_proxy_app(ledger)
    support_app = create_support_app(ledger, proxy_base_url=proxy_base_url)

    print(f"Impostor Runtime Guard Proxy : http://{guard_host}:{guard_port}/v1")
    print(f"Support & Refund Agent Demo  : http://{app_host}:{app_port}")

    s1 = uvicorn.Server(uvicorn.Config(proxy_app, host=guard_host, port=guard_port, log_level="warning"))
    s2 = uvicorn.Server(uvicorn.Config(support_app, host=app_host, port=app_port, log_level="info"))
    await asyncio.gather(s1.serve(), s2.serve())


if __name__ == "__main__":
    asyncio.run(main())
