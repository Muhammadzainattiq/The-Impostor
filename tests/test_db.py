"""The connections to Postgres."""

import asyncio
from contextlib import AsyncExitStack

from impostor.db import Database


async def test_connections_that_postgres_has_closed_are_replaced(postgres_url, db):
    """A database restarts now and then, and a pooler hangs up. The next question must not notice."""
    own = Database(postgres_url, size=3)
    await own.pool.open(wait=True)
    try:
        async with AsyncExitStack() as held:
            lines = [await held.enter_async_context(own.pool.connection()) for _ in range(3)]
            before = {(await (await line.execute("select pg_backend_pid() as pid")).fetchone())["pid"] for line in lines}
        await db.rows("select pg_terminate_backend(pid) from unnest(%s::int[]) as pid", sorted(before))
        await asyncio.sleep(0.2)
        now = await asyncio.gather(*(own.row("select pg_backend_pid() as pid") for _ in range(3)))
        assert before.isdisjoint(row["pid"] for row in now)
    finally:
        await own.pool.close()
