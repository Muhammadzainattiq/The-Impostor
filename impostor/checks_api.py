"""The web addresses for checking a log. Sending a copy of a log to the first one is all a company has to do:

    curl --data-binary @log.json https://…/api/checks

The answer has a link for people and a link for programs. `?wait=60` holds the second one until the report is there.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from .checker import MOST_TESTED, as_shown, rows_of
from .db import Database
from .logs import Unreadable, read
from .runner import NotNow

MOST_BYTES = 400_000


def routes(visitor: Callable[[Request], str]) -> APIRouter:
    api = APIRouter(prefix="/api/checks")

    @api.post("", status_code=201)
    async def new_check(request: Request, name: Annotated[str, Query(max_length=80)] = "Your agents") -> dict:
        try:
            check_id, log = await request.app.state.checker.enter(await _body(request), name, visitor(request))
        except Unreadable as error:
            raise HTTPException(422, str(error)) from error
        except NotNow as error:
            raise HTTPException(429, str(error)) from error
        here = _address(request)
        with_file = sum(bool(step.files) for step in log.steps)
        return {
            "id": check_id,
            "name": log.name,
            "steps": as_shown(log),
            "will_test": min(with_file, MOST_TESTED),
            "page": f"{here}/check.html?id={check_id}",
            "report": f"{here}/api/checks/{check_id}?wait=60",
        }

    @api.get("/{check_id}")
    async def one_check(check_id: UUID, request: Request, wait: Annotated[int, Query(ge=0, le=90)] = 0) -> dict:
        db: Database = request.app.state.db
        try:
            async with asyncio.timeout(wait):
                async for row in _news(db, check_id, 0):
                    if row["kind"] == "end":
                        break
        except TimeoutError:
            pass
        row = await _the_check(db, check_id)
        return {"id": str(check_id), "status": row["status"], "name": row["name"], "made_at": row["made_at"], "report": row["report"]}

    @api.get("/{check_id}/all")
    async def everything(check_id: UUID, request: Request) -> dict:
        """What the page shows: the steps we were sent and every row so far."""
        db: Database = request.app.state.db
        row = await _the_check(db, check_id)
        log = read(row["log"], row["name"])
        return {"id": str(check_id), "status": row["status"], "name": row["name"], "steps": as_shown(log), "rows": [_plain(r) for r in await rows_of(db, check_id)]}

    @api.get("/{check_id}/stream", response_class=EventSourceResponse)
    async def stream(check_id: UUID, request: Request, after: int = 0, last_event_id: Annotated[int | None, Header()] = None) -> AsyncIterable[ServerSentEvent]:
        """Every row as it is written. A page that lost the line says which row it saw last and gets the rest."""
        async for row in _news(request.app.state.db, check_id, last_event_id or after):
            yield ServerSentEvent(data=_plain(row), id=str(row["n"]))

    return api


def _address(request: Request) -> str:
    """Where this app is for the people who use it. A proxy in front says which name they called."""
    called = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    return f"{request.url.scheme}://{called or request.url.netloc}{request.scope.get('root_path', '')}"


async def _the_check(db: Database, check_id: UUID) -> dict:
    row = await db.row("select status, name, log, made_at, report from impostor.checks where id = %s", check_id)
    if row is None:
        raise HTTPException(404, "There is no such check. We delete them after a day.")
    return row


async def _news(db: Database, check_id: UUID, seen: int) -> AsyncIterable[dict]:
    """The rows after `seen`, and then each new one, to the end of the check."""
    while True:
        news = db.bell.ticket(str(check_id))
        for row in await rows_of(db, check_id, seen):
            seen = row["n"]
            yield row
            if row["kind"] == "end":
                return
        if not await db.row("select 1 from impostor.checks where id = %s", check_id):
            return
        try:
            async with asyncio.timeout(5):
                await news.wait()
        except TimeoutError:
            pass


async def _body(request: Request) -> str:
    """The log as text. It stops reading at the limit, however long the sender goes on."""
    raw = bytearray()
    async for part in request.stream():
        raw += part
        if len(raw) > MOST_BYTES:
            raise HTTPException(413, f"This log is larger than {MOST_BYTES // 1000} KB. Send a part of it, or check it on your own computer: there is no limit there.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HTTPException(422, "This isn't a text file.") from error


def _plain(row: dict) -> dict:
    return {**row, "at": row["at"].isoformat()}
