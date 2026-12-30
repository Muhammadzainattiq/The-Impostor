"""Checks of companies' logs, as jobs in a line. Every answer is in Postgres before the next question is asked."""

from __future__ import annotations

import asyncio
import json
import logging
import time

from psycopg import OperationalError
from psycopg.types.json import Jsonb

from .check import Book, Check, report
from .db import Database
from .line import Line
from .logs import Log, read
from .runner import NotNow

log = logging.getLogger(__name__)

AT_ONCE = 4
"""Checks that one server works on side by side."""
IN_LINE = 40
PER_HOUR = 12
PER_DAY = 400
MOST_TESTED = 20
"""Steps we test in one log here. On the command line there is no such limit."""


class SavedBook(Book):
    """The book of one check, in Postgres."""

    def __init__(self, db: Database, check_id, rows: list[dict]):
        super().__init__(rows)
        self.db = db
        self.check_id = check_id

    @classmethod
    async def open(cls, db: Database, check_id) -> SavedBook:
        return cls(db, check_id, await rows_of(db, check_id))

    async def save(self, row: dict) -> None:
        await self.db.rows(
            "insert into impostor.check_rows (check_id, n, at, kind, step, key, data) values (%s, %s, %s, %s, %s, %s, %s)",
            self.check_id, row["n"], row["at"], row["kind"], row["step"], row["key"], Jsonb(row["data"]),
        )  # fmt: skip


async def rows_of(db: Database, check_id, after: int = 0) -> list[dict]:
    return await db.rows("select n, at, kind, step, key, data from impostor.check_rows where check_id = %s and n > %s order by n", check_id, after)


class Checker:
    def __init__(self, db: Database, models, *, time_limit: float = 300, at_once: int = AT_ONCE):
        self.db = db
        self.models = models
        self.time_limit = time_limit
        self.line = Line(db, "checks", 74205505, at_once, self.check, self._clean_up)
        self._cleaned = float("-inf")

    async def enter(self, text: str, name: str, visitor: str) -> tuple[str, Log]:
        """Put a log in the line. Raises Unreadable if there are no agents' steps in it."""
        parsed = read(text, name)
        async with self.db.transaction() as conn:
            await conn.execute("select pg_advisory_xact_lock(74205506)")
            cursor = await conn.execute(
                "select count(*) filter (where status <> 'done') as in_line,"
                "       count(*) filter (where made_at > now() - interval '1 day') as today,"
                "       count(*) filter (where visitor = %s and made_at > now() - interval '1 hour') as own "
                "from impostor.checks",
                (visitor,),
            )
            count = await cursor.fetchone()
            if count["in_line"] >= IN_LINE:
                raise NotNow("Many logs are waiting right now. Try again in a few minutes.")
            if count["own"] >= PER_HOUR:
                raise NotNow(f"That was {PER_HOUR} logs in an hour. Come back a little later, or check it on your own computer: there is no limit there.")
            if count["today"] >= PER_DAY:
                raise NotNow("Today's free AI calls are used up. Come back tomorrow, or check it on your own computer: there is no limit there.")
            cursor = await conn.execute("insert into impostor.checks (name, log, visitor) values (%s, %s, %s) returning id", (parsed.name, text, visitor))
            check_id = (await cursor.fetchone())["id"]
        self.line.wake()
        return str(check_id), parsed

    async def run(self) -> None:
        await self.line.run()

    async def check(self, row: dict) -> dict:
        """Do one check, or finish one that another server had begun."""
        parsed = read(row["log"], row["name"])
        book = await SavedBook.open(self.db, row["id"])
        failed = None
        try:
            async with asyncio.timeout(self.time_limit):
                result = await Check(parsed, book, self.models, most=MOST_TESTED).run()
        except TimeoutError:
            failed = "This check took too long, so it stopped. What we found so far is below."
        except Exception as error:
            if lost := _within(error, OperationalError):
                raise lost from None  # the line connects again, and the check goes on from its rows
            log.exception("check %s broke", row["id"])
            failed = "Something broke on our side, so the check stopped. What we found so far is below."
        if failed:
            result = {**report(parsed, book.rows), "failed": failed}
        await self.db.rows("update impostor.checks set status = 'done', report = %s where id = %s", Jsonb(result), row["id"])
        await book.write("end", "end", None, {"report": result})
        return result

    async def _clean_up(self) -> None:
        """What companies send us isn't ours to keep."""
        if time.monotonic() - self._cleaned > 600:
            self._cleaned = time.monotonic()
            await self.db.rows("delete from impostor.checks where made_at < now() - interval '1 day'")


def _within(error: BaseException, kind: type[BaseException]) -> BaseException | None:
    """The first error of this kind, also if it is packed in a group of errors."""
    while isinstance(error, BaseExceptionGroup) and (error := error.subgroup(kind)):
        error = error.exceptions[0]
    return error if isinstance(error, kind) else None


def as_shown(parsed: Log) -> list[dict]:
    """The steps of a log, for the page."""
    return [
        {
            "id": step.id,
            "agent": step.agent,
            "model": step.model,
            "orders": step.orders,
            "given": step.given,
            "wrote": _pretty(step.wrote),
            "files": [{"name": file.name, "text": file.text} for file in step.files],
        }
        for step in parsed.steps
    ]


def _pretty(wrote: str):
    """The result as an object if it is one, so the page can show its fields."""
    try:
        return json.loads(wrote)
    except ValueError:
        return wrote
