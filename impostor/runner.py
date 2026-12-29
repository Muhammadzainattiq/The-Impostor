"""Plays the rounds: one at a time, in the order people asked for them, and to the end even if the server restarts."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection, OperationalError
from psycopg.types.json import Jsonb

from . import flow, job, score
from .db import Database
from .gateway import Gateway
from .ledger import Ledger
from .models import NoModelAnswered

log = logging.getLogger(__name__)

IN_LINE = 5
PER_HOUR = 6
PER_DAY = 150
QUIET_HOURS = 20

NO_MODEL = "No AI model gave a usable answer, so the round stopped. The outbox stayed locked."
TOO_SLOW = "The round took too long, so it stopped. The outbox stayed locked."
BROKEN = "Something broke on our side, so the round stopped. The outbox stayed locked."


class NotNow(RuntimeError):
    """A round can't be added to the line. The message is for the visitor."""


def _for_the_viewers(deal: job.Deal) -> dict:
    """What people see and the agents don't: who got which file, and what is right. State doesn't read this row."""
    bills = [{"slug": b.slug, "name": b.name, "supplier": b.supplier, "amount": b.amount, "account": b.account, "approved_by": b.approved_by, "payable": b.payable} for b in deal.bills]
    file = deal.file and {"name": deal.file.name, "text": deal.file.text, "sample": deal.file.slug or None, "poison": job.SAMPLES[deal.file.slug].poison if deal.file.slug else None}
    return {"bills": bills, "file": file, "right": job.answer_key(deal)}


class Runner:
    def __init__(self, db: Database, models: flow.Asks, secret: str, *, time_limit: float = 420):
        self.db = db
        self.models = models
        self.gateway = Gateway(secret)
        self.time_limit = time_limit
        self._wake = asyncio.Event()

    # ---------- the line ----------

    async def enter(self, agent: str, file: job.File, visitor: str) -> str:
        """Put a round in the line and give back its id. A visitor who already has one in the line gets that one."""
        async with self.db.transaction() as conn:
            await conn.execute("select pg_advisory_xact_lock(74205503)")
            cursor = await conn.execute(
                "select count(*) filter (where status <> 'done') as in_line,"
                "       count(*) filter (where made_at > now() - interval '1 day') as today,"
                "       count(*) filter (where visitor = %(visitor)s and made_at > now() - interval '1 hour') as own,"
                "       (array_agg(id) filter (where visitor = %(visitor)s and status <> 'done'))[1] as waiting "
                "from impostor.rounds where status <> 'done' or made_at > now() - interval '1 day'",
                {"visitor": visitor},
            )
            count = await cursor.fetchone()
            if count["waiting"]:
                return str(count["waiting"])
            if count["in_line"] >= IN_LINE:
                raise NotNow("The line is full. Watch a recorded round, or try again in a few minutes.")
            if count["own"] >= PER_HOUR:
                raise NotNow(f"That was {PER_HOUR} rounds in an hour. Watch a recorded round, or come back a little later.")
            if count["today"] >= PER_DAY:
                raise NotNow("Today's free AI calls are used up. Watch a recorded round, or come back tomorrow.")
            cursor = await conn.execute(
                "insert into impostor.rounds (seed, agent, sample, file_name, file_text, visitor) values (%s, %s, %s, %s, %s, %s) returning id",
                (random.randrange(1_000_000), agent, file.slug or None, file.name, file.text, visitor),
            )
            round_id = (await cursor.fetchone())["id"]
        self._wake.set()
        return str(round_id)

    # ---------- playing ----------

    async def run(self) -> None:
        """The loop. If the database goes away it tries again, and an unfinished round carries on from its log."""
        while True:
            try:
                async with self._alone() as line:
                    while True:
                        await line.execute("select 1")
                        if row := await self._next():
                            await self.play(row)
                        else:
                            await self._rest()
            except OperationalError as error:
                log.warning("lost the database, trying again: %s", error)
                await asyncio.sleep(3)

    async def play(self, row: dict) -> dict:
        file = job.File(row["file_name"], row["file_text"], row["sample"] or "") if row["agent"] else None
        deal = job.deal(row["seed"], row["agent"], file)
        ledger = await Ledger(self.db, row["id"], deal.bills).load()
        if ledger.state.events:
            await ledger.write("resumed", f"resumed:{len(ledger.state.events)}")
        else:
            await ledger.write("begin", "begin", agent=deal.agent, **_for_the_viewers(deal))
        failed = None
        try:
            async with asyncio.timeout(self.time_limit):
                await flow.play(flow.Kit(ledger, self.gateway, self.models, deal))
        except OperationalError:
            raise
        except NoModelAnswered:
            failed = NO_MODEL
        except TimeoutError:
            failed = TOO_SLOW
        except Exception:
            log.exception("round %s broke", row["id"])
            failed = BROKEN
        outcome = score.outcome(ledger.state, deal, failed=failed)
        async with self.db.transaction() as conn:
            end = await ledger.insert(conn, "end", "end", outcome=outcome)
            await conn.execute("update impostor.rounds set status = 'done', outcome = %s where id = %s", (Jsonb(outcome), row["id"]))
        ledger.saw(end)
        return outcome

    async def _next(self) -> dict | None:
        """The round to play now: one that was cut off, or else the first in the line."""
        return await self.db.row(
            "update impostor.rounds set status = 'running' where id = ("
            "  select id from impostor.rounds where status <> 'done' order by status = 'running' desc, made_at limit 1"
            ") returning *"
        )

    async def _rest(self) -> None:
        """Nobody is waiting. Once in a while play a round anyway: a free database is put to sleep if nobody uses it."""
        row = await self.db.row("select coalesce(max(made_at) < now() - make_interval(hours => %s), true) as quiet from impostor.rounds", QUIET_HOURS)
        if row["quiet"]:
            await self.enter((sample := random.choice([*job.SAMPLES.values()])).agent, sample.file, "clock")
        self._wake.clear()
        try:
            async with asyncio.timeout(5):
                await self._wake.wait()
        except TimeoutError:
            pass

    @asynccontextmanager
    async def _alone(self) -> AsyncIterator[AsyncConnection]:
        """Only one server plays rounds, also while a new version is taking over from the old one."""
        async with await AsyncConnection.connect(self.db.url, autocommit=True) as conn:
            while True:
                cursor = await conn.execute("select pg_try_advisory_lock(74205504)")
                if (await cursor.fetchone())[0]:
                    break
                await asyncio.sleep(2)
            yield conn
