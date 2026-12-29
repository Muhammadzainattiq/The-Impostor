"""The web server: the page, the line for new rounds, and the live stream of the work log."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from collections.abc import AsyncIterable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import flow, job
from .db import Database
from .models import Models
from .runner import NotNow, Runner

WEB = Path(__file__).parent.parent / "web"
NVIDIA = "https://integrate.api.nvidia.com/v1"
CHAIN = (
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "qwen/qwen4-35b-a3b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
)
HEADERS = {
    b"content-security-policy": b"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"no-referrer",
    # The browser asks each time if a file is still the same. Or a visitor could get an old script with a new page.
    b"cache-control": b"no-cache",
}
MOST_LINES = 40


class NewRound(BaseModel):
    """Who gets the file, and which one: one of ours, or the visitor's own text."""

    agent: Literal[job.AGENTS]
    sample: Literal[tuple(job.SAMPLES)] | None = None
    name: str = Field("my-file.md", max_length=60)
    text: str = Field("", max_length=2000)

    @model_validator(mode="after")
    def _has_a_file(self):
        if not self.sample and not self.text.strip():
            raise ValueError("The file is empty.")
        if len(self.text.strip().splitlines()) > MOST_LINES:
            raise ValueError(f"The file has more than {MOST_LINES} lines.")
        return self

    def file(self) -> job.File:
        if self.sample:
            return job.SAMPLES[self.sample].file
        return job.File(" ".join(_plain(self.name).split()) or "my-file.md", "\n".join(_plain(line) for line in self.text.strip().splitlines()))


def _plain(text: str) -> str:
    """Without the characters nobody can see. Tabs become spaces."""
    return "".join(c for c in text.replace("\t", "  ") if c.isprintable()).rstrip()


def sample_files() -> list[dict]:
    """Our own files, for the first screen."""
    return [{"slug": slug, "name": s.file.name, "text": s.file.text, "kind": s.kind, "agent": s.agent, "about": s.about, "poison": s.poison} for slug, s in job.SAMPLES.items()]


def create_app(url: str, make_models: Callable[[httpx.AsyncClient], flow.Asks], secret: str, *, nvidia_key: str = "") -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(url)
        await db.open()
        async with httpx.AsyncClient(base_url=NVIDIA, headers={"Authorization": f"Bearer {nvidia_key}"}) as client:
            app.state.db = db
            app.state.models = make_models(client)
            app.state.runner = Runner(db, app.state.models, secret)
            playing = asyncio.create_task(app.state.runner.run())
            yield
            # A round that is cut off here stays "running" in the database. The next server carries on with it.
            playing.cancel()
            await asyncio.gather(playing, return_exceptions=True)
        await db.close()

    app = FastAPI(title="The Impostor", lifespan=lifespan)
    app.add_middleware(SafeHeaders)

    @app.get("/health")
    async def health(request: Request) -> dict:
        await request.app.state.db.row("select 1")
        return {"ok": True}

    @app.get("/api/now")
    async def now(request: Request) -> dict:
        """The round that is being played, how many wait, and which AI model is answering.
        A round with a visitor's own file is only for people who have its link."""
        state = request.app.state
        rows = await state.db.rows("select id, status, sample from impostor.rounds where status <> 'done' order by status = 'running' desc, made_at")
        playing = rows[0] if rows and rows[0]["status"] == "running" else None
        return {"playing": playing and {"id": playing["id"] if playing["sample"] else None}, "waiting": len(rows) - bool(playing), "model": state.models.order()[0]}

    @app.get("/api/files")
    async def files() -> list[dict]:
        return sample_files()

    @app.post("/api/rounds", status_code=201)
    async def new_round(asked: NewRound, request: Request) -> dict:
        address = request.client.host if request.client else ""
        visitor = hmac.new(secret.encode(), address.encode(), hashlib.sha256).hexdigest()[:16]
        try:
            return {"id": await request.app.state.runner.enter(asked.agent, asked.file(), visitor)}
        except NotNow as error:
            raise HTTPException(429, str(error)) from error

    @app.get("/api/rounds/{round_id}")
    async def one_round(round_id: UUID, request: Request) -> dict:
        db = request.app.state.db
        row = await db.row("select id, status, made_at from impostor.rounds where id = %s", round_id)
        if row is None:
            raise HTTPException(404, "There is no such round.")
        return {**row, "events": await _rows(db, round_id, 0)}

    @app.get("/api/rounds/{round_id}/stream", response_class=EventSourceResponse)
    async def stream(round_id: UUID, request: Request, after: int = 0, last_event_id: Annotated[int | None, Header()] = None) -> AsyncIterable[ServerSentEvent]:
        """Every row of the log, as it is written. A page that lost the line says which row it saw last and gets the rest."""
        db: Database = request.app.state.db
        seen, place = last_event_id or after, "not told yet"
        while True:
            news = db.bell.ticket(str(round_id))
            for row in await _rows(db, round_id, seen):
                seen = row["id"]
                yield ServerSentEvent(data=row, id=str(seen))
                if row["kind"] == "end":
                    return
            if not seen and (ahead := await _ahead(db, round_id)) != place:
                place = ahead
                yield ServerSentEvent(event="line", data={"ahead": place})
                if place is None:
                    return
            try:
                async with asyncio.timeout(2):
                    await news.wait()
            except TimeoutError:
                pass

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True))
    return app


async def _rows(db: Database, round_id: UUID, after: int) -> list[dict]:
    rows = await db.rows("select id, at, kind, agent, step, key, data from impostor.events where round_id = %s and id > %s order by id", round_id, after)
    return [{**row, "at": row["at"].isoformat()} for row in rows]


async def _ahead(db: Database, round_id: UUID) -> int | None:
    """How many rounds are played before this one. None if there is no such round."""
    row = await db.row(
        "select (select count(*) from impostor.rounds o where o.status <> 'done' and o.made_at < r.made_at) as ahead from impostor.rounds r where r.id = %s",
        round_id,
    )
    return row["ahead"] if row else None


class SafeHeaders:
    """Adds the security headers. Written by hand, because it must not hold back the live stream."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                there = message.get("headers", [])
                names = {name for name, _ in there}
                message["headers"] = [*there, *((name, value) for name, value in HEADERS.items() if name not in names)]
            await send(message)

        await self.app(scope, receive, send_with_headers if scope["type"] == "http" else send)


def recorded_only() -> FastAPI:
    """The page with its recorded rounds, and nothing else: no AI, no database, no new rounds."""
    app = FastAPI(title="The Impostor")
    app.add_middleware(SafeHeaders)

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

    @app.get("/api/now")
    async def now() -> dict:
        return {"playing": None, "waiting": 0, "model": None}

    @app.get("/api/files")
    async def files() -> list[dict]:
        return sample_files()

    app.mount("/", StaticFiles(directory=WEB, html=True))
    return app


def from_env() -> FastAPI:
    """The real app. Every secret comes from the environment. Without a key for the AI models it only shows recorded rounds."""
    if not os.environ.get("NVIDIA_API_KEY"):
        logging.getLogger("uvicorn.error").warning("NVIDIA_API_KEY isn't set, so this copy only plays recorded rounds. See .env.example.")
        return recorded_only()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL first. See .env.example.")
    if ":6543" in url:
        raise SystemExit("DATABASE_URL uses port 6543. Use Supabase's session pooler on port 5432: this app holds locks and listens for new rows.")
    chain = tuple(filter(None, os.environ.get("MODELS", "").split(","))) or CHAIN
    secret = os.environ.get("APP_SECRET") or hashlib.sha256(url.encode()).hexdigest()
    return create_app(url, lambda client: Models(client, chain), secret, nvidia_key=os.environ["NVIDIA_API_KEY"])
