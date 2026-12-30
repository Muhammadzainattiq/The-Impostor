"""Jobs that wait in a table. Any number of servers can work on the same line.

A server takes a job by locking its id in Postgres. The lock lives as long as the server's connection does. So no job
is ever done twice, and if a server dies, the next free one takes over its jobs and carries on from their rows.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from psycopg import AsyncConnection, OperationalError
from psycopg.rows import dict_row

from .db import Database

log = logging.getLogger(__name__)
LOOK_AGAIN = 5  # seconds. A new job rings a bell. But one that a dead server has left behind doesn't


class Line:
    def __init__(self, db: Database, table: str, number: int, at_once: int, work: Callable[[dict], Awaitable], idle: Callable[[], Awaitable] | None = None):
        self.db = db
        self.table = table
        self.number = number
        """Tells the locks of one line from those of another."""
        self.at_once = at_once
        """How many jobs this server does side by side."""
        self.work = work
        self.idle = idle
        """Called when there is nothing to do."""
        self.news = f"line:{table}"
        """What the bell says when somebody puts a job in this line, on any server."""

    def wake(self) -> None:
        """There is a new job, and this server doesn't have to hear it from the database."""
        self.db.bell.ring(self.news)

    async def run(self) -> None:
        """Forever. If the database goes away, drop everything, connect again and carry on."""
        while True:
            try:
                async with await AsyncConnection.connect(self.db.url, autocommit=True, row_factory=dict_row) as conn:
                    await self._serve(conn)
            except OperationalError as error:
                log.warning("lost the database, trying again: %s", error)
                await asyncio.sleep(3)

    async def _serve(self, conn: AsyncConnection) -> None:
        busy: dict[str, asyncio.Task] = {}
        try:
            while True:
                for name in [name for name, task in busy.items() if task.done()]:
                    busy.pop(name).result()
                    await conn.execute("select pg_advisory_unlock(%s, hashtext(%s))", (self.number, name))
                bell = self.db.bell.ticket(self.news)  # before the look, so nothing that comes in between is missed
                while len(busy) < self.at_once and (job := await self._take(conn, list(busy))):
                    busy[str(job["id"])] = asyncio.create_task(self.work(job))
                if not busy and self.idle:
                    await self.idle()
                news = asyncio.create_task(bell.wait())
                await asyncio.wait({news, *busy.values()}, timeout=LOOK_AGAIN, return_when=asyncio.FIRST_COMPLETED)
                news.cancel()
        finally:
            for task in busy.values():
                task.cancel()
            await asyncio.gather(*busy.values(), return_exceptions=True)

    async def _take(self, conn: AsyncConnection, own: list[str]) -> dict | None:
        """The first job that nobody works on, or None."""
        while True:
            cursor = await conn.execute(
                f"with waiting as materialized (select id::text as id from impostor.{self.table} where status <> 'done' and id::text <> all(%s) order by made_at limit 50)"
                " select id from waiting where pg_try_advisory_lock(%s, hashtext(id)) limit 1",
                (own, self.number),
            )
            if (found := await cursor.fetchone()) is None:
                return None
            job = await self.db.row(f"update impostor.{self.table} set status = 'running' where id = %s and status <> 'done' returning *", found["id"])
            if job:
                return job
            # Another server finished it in this very moment.
            await conn.execute("select pg_advisory_unlock(%s, hashtext(%s))", (self.number, found["id"]))
