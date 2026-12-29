"""Postgres: the connection pool, the tables, and the bell that rings for every new row."""

from __future__ import annotations

import asyncio
import logging
import selectors
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from weakref import WeakKeyDictionary

from psycopg import AsyncConnection, OperationalError
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
QUIET = 20  # seconds. A connection that rested longer is tested before it is used again
log = logging.getLogger(__name__)


class Bell:
    """Wakes everyone who waits for news of a round. Take a ticket first, then look, then wait."""

    def __init__(self) -> None:
        self._tickets: dict[str, asyncio.Event] = {}

    def ticket(self, name: str) -> asyncio.Event:
        return self._tickets.setdefault(name, asyncio.Event())

    def ring(self, name: str) -> None:
        if ticket := self._tickets.pop(name, None):
            ticket.set()

    def ring_all(self) -> None:
        for name in list(self._tickets):
            self.ring(name)


def _has_news(conn: AsyncConnection) -> bool:
    with selectors.DefaultSelector() as look:
        look.register(conn, selectors.EVENT_READ)
        return bool(look.select(0))


class Database:
    def __init__(self, url: str, *, size: int = 8):
        self.url = url
        self.bell = Bell()
        self._used: WeakKeyDictionary[AsyncConnection, float] = WeakKeyDictionary()
        self.pool = AsyncConnectionPool(
            url,
            min_size=1,
            max_size=size,
            open=False,
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
            configure=self._note_the_time,
            reset=self._note_the_time,
            check=self._still_there,
        )
        self._listener: asyncio.Task | None = None

    async def open(self) -> None:
        await self.pool.open(wait=True, timeout=20)
        async with self.transaction() as conn:
            await conn.execute(SCHEMA)
        self._listener = asyncio.create_task(self._listen())

    async def close(self) -> None:
        if self._listener:
            self._listener.cancel()
            await asyncio.gather(self._listener, return_exceptions=True)
        await self.pool.close()

    async def _note_the_time(self, conn: AsyncConnection) -> None:
        self._used[conn] = time.monotonic()

    async def _still_there(self, conn: AsyncConnection) -> None:
        """A real test is a trip to the database, and that can be on another continent. A connection that was just used
        doesn't need one, unless something has arrived on it: to a resting connection, Postgres only says goodbye."""
        if time.monotonic() - self._used.get(conn, 0) > QUIET or _has_news(conn):
            await AsyncConnectionPool.check_connection(conn)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        async with self.pool.connection() as conn, conn.transaction():
            yield conn

    async def rows(self, query: str, *params) -> list[dict]:
        async with self.pool.connection() as conn:
            cursor = await conn.execute(query, params or None)
            return await cursor.fetchall() if cursor.description else []

    async def row(self, query: str, *params) -> dict | None:
        found = await self.rows(query, *params)
        return found[0] if found else None

    async def _listen(self) -> None:
        """Hear new rows from any process. After a dropped line, wake everyone: they may have missed some."""
        while True:
            try:
                async with await AsyncConnection.connect(self.url, autocommit=True) as conn:
                    await conn.execute("listen impostor_events")
                    self.bell.ring_all()
                    async for note in conn.notifies():
                        self.bell.ring(note.payload)
            except OperationalError as error:
                log.warning("lost the line to Postgres, trying again: %s", error)
            await asyncio.sleep(2)
