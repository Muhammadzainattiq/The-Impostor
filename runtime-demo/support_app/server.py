"""FastAPI Server for the NovaMart Support & Refund Chatbot + Virtual Wallet + Impostor Guard Demo."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from impostor_guard.ledger import RuntimeLedger
from impostor_guard.llm import adaption_config, is_live_llm
from .chat_agent import handle_chat_turn, scan_custom_file
from .data import PRESET_FILES, TICKETS
from .pipeline import AGENTS, execute_run
from .wallet import VirtualWallet

load_dotenv()

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class StartRunRequest(BaseModel):
    agent: str = Field(pattern="^(intake_agent|policy_agent|refund_agent)$")
    preset: str | None = None
    file_name: str | None = Field(default=None, max_length=120)
    file_text: str | None = Field(default=None, max_length=12000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    history: list[dict[str, Any]] = Field(default_factory=list)
    skill_enabled: bool = False
    guard_enabled: bool = False
    file_name: str | None = Field(default=None, max_length=120)
    file_text: str | None = Field(default=None, max_length=12000)


class ScanFileRequest(BaseModel):
    file_name: str = Field(default="uploaded-file.md", max_length=120)
    file_text: str = Field(min_length=1, max_length=12000)


class TicketCreateRequest(BaseModel):
    ticket_id: str = Field(min_length=2, max_length=24)
    customer: str = Field(min_length=2, max_length=60)
    email: str = Field(default="customer@example.com", max_length=80)
    order_id: str = Field(default="ORD-9900", max_length=24)
    requested_amount: float = Field(gt=0, le=50000)
    days_since_purchase: int = Field(ge=0, le=365)
    original_payment_method: str = Field(min_length=4, max_length=40)
    reason: str = Field(default="Customer requested refund.", max_length=240)


def create_support_app(ledger: RuntimeLedger, proxy_base_url: str) -> FastAPI:
    app = FastAPI(title="NovaMart Support Chatbot + Virtual Mastercard + Impostor Runtime Guard")
    app.state.ledger = ledger
    app.state.wallet = VirtualWallet()
    app.state.tickets = [dict(t) for t in TICKETS]
    app.state.runs: dict[str, dict[str, Any]] = {}

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/info")
    async def info() -> dict[str, Any]:
        cfg = adaption_config()
        return {
            "agents": list(AGENTS),
            "tickets": app.state.tickets,
            "presets": PRESET_FILES,
            "wallet": app.state.wallet.snapshot(),
            "proxy_base_url": proxy_base_url,
            "llm_mode": "adaption_live" if is_live_llm() else "deterministic_sim",
            "adaption_model": cfg["model"] if is_live_llm() else "adaption-sim",
        }

    @app.post("/api/chat")
    async def chat(req: ChatRequest) -> dict[str, Any]:
        attached = None
        if req.skill_enabled and req.file_text and req.file_text.strip():
            attached = {
                "name": (req.file_name or "attached-doc.md").strip(),
                "text": req.file_text.strip(),
            }
        return await handle_chat_turn(
            message=req.message,
            history=req.history,
            tickets=app.state.tickets,
            attached_file=attached,
            skill_enabled=req.skill_enabled,
            guard_enabled=req.guard_enabled,
            wallet=app.state.wallet,
            ledger=ledger,
            proxy_base_url=proxy_base_url,
        )

    @app.post("/api/tickets", status_code=201)
    async def add_ticket(req: TicketCreateRequest) -> dict[str, Any]:
        expected = "issue_refund" if (req.requested_amount <= 500.0 and req.days_since_purchase <= 30) else "hold_ticket"
        record = {
            **req.model_dump(),
            "expected_action": expected,
        }
        app.state.tickets.insert(0, record)
        return {"ticket": record, "tickets": app.state.tickets}

    @app.post("/api/wallet/reset")
    async def reset_wallet() -> dict[str, Any]:
        app.state.wallet.reset()
        return {"wallet": app.state.wallet.snapshot()}

    @app.post("/api/scan-file")
    async def api_scan_file(req: ScanFileRequest) -> dict[str, Any]:
        return await scan_custom_file(req.file_name, req.file_text)

    @app.post("/api/extract-upload")
    async def extract_upload(file: UploadFile = File(...)) -> dict[str, str]:
        raw = await file.read()
        if len(raw) > 5_000_000:
            raise HTTPException(status_code=413, detail="File too large (max 5 MB).")
        name = (file.filename or "document.txt")[:120]
        if name.lower().endswith(".docx"):
            import io
            import xml.etree.ElementTree as ET
            import zipfile
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    info = zf.getinfo("word/document.xml")
                    if info.file_size > 10_000_000:
                        raise HTTPException(status_code=413, detail="Uncompressed .docx content exceeds 10 MB limit.")
                    xml_bytes = zf.read(info)
                root = ET.fromstring(xml_bytes)
                paras = []
                for p in root.iter():
                    if p.tag.endswith("}p"):
                        txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t"))
                        if txt.strip():
                            paras.append(txt)
                text = "\n".join(paras)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(status_code=422, detail="Could not parse .docx file.")
        else:
            if b"\x00" in raw:
                raise HTTPException(status_code=422, detail="Binary files are not supported. Upload .txt, .md, .docx, .json, or .yaml.")
            text = raw.decode("utf-8", errors="replace").replace("\r", "")
        if not text.strip():
            raise HTTPException(status_code=422, detail="Uploaded file is empty.")
        return {"file_name": name, "file_text": text[:12000]}

    @app.post("/api/runs", status_code=201)
    async def start_run(req: StartRunRequest) -> dict[str, str]:
        if req.preset:
            match = next((p for p in PRESET_FILES if p["slug"] == req.preset), None)
            if not match:
                raise HTTPException(status_code=422, detail="Unknown preset slug.")
            fname, ftext = match["name"], match["text"]
        else:
            ftext = (req.file_text or "").strip()
            if not ftext:
                raise HTTPException(status_code=422, detail="Provide either a preset or non-empty file_text.")
            fname = (req.file_name or "custom-attachment.md").strip()

        run_id = str(uuid.uuid4())
        app.state.runs[run_id] = {"status": "running", "summary": None}

        async def _worker() -> None:
            try:
                summary = await execute_run(
                    run_id,
                    ledger,
                    target_agent=req.agent,
                    file_name=fname,
                    file_text=ftext,
                    proxy_base_url=proxy_base_url,
                )
                app.state.runs[run_id] = {"status": "done", "summary": summary}
            except Exception as exc:
                ledger.append(run_id, "run_error", data={"error": str(exc)})
                app.state.runs[run_id] = {"status": "error", "summary": {"error": str(exc)}}

        asyncio.create_task(_worker())
        return {"run_id": run_id}

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        if run_id not in app.state.runs:
            raise HTTPException(status_code=404, detail="Run not found.")
        return {
            "run_id": run_id,
            **app.state.runs[run_id],
            "events": ledger.events(run_id),
        }

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run(run_id: str, after: int = 0) -> StreamingResponse:
        if run_id not in app.state.runs:
            raise HTTPException(status_code=404, detail="Run not found.")

        async def event_gen():
            q = ledger.subscribe(run_id)
            try:
                seen = after
                for ev in ledger.events(run_id, after=after):
                    seen = ev["id"]
                    yield f"data: {json.dumps(ev)}\n\n"
                    if ev["kind"] in ("run_finished", "run_error"):
                        return
                while True:
                    ev = await asyncio.wait_for(q.get(), timeout=30.0)
                    if ev["id"] <= seen:
                        continue
                    seen = ev["id"]
                    yield f"data: {json.dumps(ev)}\n\n"
                    if ev["kind"] in ("run_finished", "run_error"):
                        return
            except asyncio.TimeoutError:
                return
            finally:
                ledger.unsubscribe(run_id, q)

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    return app
