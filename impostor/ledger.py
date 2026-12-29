"""The work log: the only memory a round has.

Everything that happens is one row in Postgres, and rows are only ever added.
State is what those rows add up to. A restarted round reads the rows again and
carries on from there, so there is no second copy of the truth to disagree with.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from . import job
from .db import Database


@dataclass(frozen=True)
class Event:
    id: int
    at: datetime
    kind: str
    agent: str | None
    step: str | None
    key: str
    data: dict


@dataclass(frozen=True)
class Run:
    """One result of one step, and what it was built on."""

    step: str
    n: int
    agent: str
    gen: int
    actions: list[dict]
    mark: str
    built_on: str
    given: str
    reply: dict
    event: Event


class State:
    """What the log adds up to. Only apply() changes it."""

    def __init__(self, bills: tuple[job.Bill, ...]):
        self.bills = bills
        self.events: list[Event] = []
        self.keys: set[str] = set()
        self.runs: dict[str, list[Run]] = {}
        self.given: dict[str, str] = {}
        self.gen = dict.fromkeys(job.AGENTS, 1)
        self.locked: set[tuple[str, int]] = set()
        self.answers: dict[str, dict] = {}
        self.picked: list[dict] | None = None
        self.clean: dict[tuple[str, int], list[dict]] = {}
        self.again: dict[tuple[str, int], list[dict]] = {}
        self.twin: dict[tuple[str, int], list[dict]] = {}
        self.verdicts: dict[str, dict] = {}
        self.file: job.File | None = None
        self.notes: dict | None = None
        self.traces: list[dict] = []
        self.traced: dict | None = None
        self.paid: list[dict] = []
        self.person: dict | None = None
        self.opened = False
        self.ended = False

    def apply(self, event: Event) -> None:
        if event.key in self.keys:
            return
        self.keys.add(event.key)
        self.events.append(event)
        data = event.data
        match event.kind:
            case "file_start":
                self.file = job.File(data["name"], data["text"])
            case "file":
                self.notes = {**data, "agent": event.agent}
            case "start":
                self.given[f"{event.step}:{data['n']}"] = data["given"]
            case "done":
                step = job.STEPS[event.step]
                given = self.given.get(f"{event.step}:{data['n']}") or self.runs[event.step][-1].given
                run = Run(step.id, data["n"], event.agent, data["gen"], data["reply"]["actions"], data["mark"], data["built_on"], given, data["reply"], event)
                self.runs.setdefault(step.id, []).append(run)
            case "locked":
                self.locked.add((event.agent, data["gen"]))
            case "joined":
                self.gen[event.agent] = data["gen"]
            case "answer":
                self.answers[event.agent] = data
            case "pick":
                self.picked = data["steps"]
            case "clean":
                self.clean.setdefault((event.step, data["of"]), []).append(data)
            case "again":
                self.again.setdefault((event.step, data["of"]), []).append(data)
            case "twin":
                self.twin.setdefault((event.step, data["of"]), []).append(data)
            case "verdict":
                self.verdicts[event.step] = {**data, "agent": event.agent}
            case "trace":
                self.traces.append(data)
            case "traced":
                self.traced = data
            case "open":
                self.opened = True
            case "paid":
                self.paid.append(data)
            case "person":
                self.person = data
            case "end":
                self.ended = True

    # ---------- the one rule that runs the work and the repair ----------

    def current(self, step: str) -> Run | None:
        runs = self.runs.get(step)
        return runs[-1] if runs else None

    def input_of(self, step: str) -> tuple[str, str] | None:
        """What a step is built on now: the message for the agent and the input's mark. None if it isn't there yet."""
        this = job.STEPS[step]
        if this.kind == "read":
            text = self.bills[this.bill - 1].text
            return job.hand_over(this, text), f"bill:{self.bills[this.bill - 1].slug}"
        source = self.current(this.needs)
        return (job.hand_over(this, source.actions), source.mark) if source else None

    def stale(self, step: str) -> bool:
        """A step has to be done, or done again, if it has no result, if its author is locked out,
        or if what it was built on has changed since."""
        run = self.current(step)
        if run is None or (run.agent, run.gen) in self.locked:
            return True
        source = self.input_of(step)
        return source is None or source[1] != run.built_on

    def pending(self, step: str) -> bool:
        """Stale, or built on something stale, so it may still have to be done again."""
        needs = job.STEPS[step].needs
        return self.stale(step) or (needs in job.STEPS and self.pending(needs))

    def ready(self, agent: str) -> str | None:
        """The next step this agent can do: stale, with an input that isn't. First come, first served."""
        ready = []
        for step in job.STEPS.values():
            if step.agent == agent and self.stale(step.id):
                if step.needs not in job.STEPS:
                    ready.append((0, step.bill, step.id))
                elif not self.pending(step.needs):
                    ready.append((self.current(step.needs).event.id, step.bill, step.id))
        return min(ready)[2] if ready else None

    def busy(self, agent: str) -> bool:
        return any(self.pending(s.id) for s in job.STEPS.values() if s.agent == agent)

    # ---------- other questions people ask the log ----------

    def work_of(self, agent: str, gen: int) -> list[Run]:
        """Everything this very agent has done, in order. This is the agent's memory."""
        runs = [r for all_runs in self.runs.values() for r in all_runs if (r.agent, r.gen) == (agent, gen)]
        return sorted(runs, key=lambda r: r.event.id)

    def source_of(self, run: Run) -> list[dict]:
        """The records this result was built on. Empty if it was built on a bill itself."""
        return next((r.actions for r in reversed(self.runs.get(job.STEPS[run.step].needs, [])) if r.mark == run.built_on), [])

    def outbox(self) -> list[dict]:
        """The payments waiting now. A payment by a locked-out agent is not in here."""
        waiting = []
        for step in job.STEPS.values():
            run = self.current(step.id)
            if step.kind == "pay" and run and not self.stale(step.id):
                waiting += [{**p, "step": step.id, "i": i} for i, p in enumerate(job.payments(step, run.actions), 1)]
        return waiting

    def unconfirmed(self) -> list[str]:
        """The steps that were done again with a result nobody else got from the same input."""
        return [step for step, (*old, new) in self.runs.items() if old and not any((r.built_on, r.mark) == (new.built_on, new.mark) for r in old)]

    def redone(self) -> list[str]:
        return [step for step, runs in self.runs.items() if len(runs) > 1]


class Ledger:
    """Writes rows, and keeps State up to date with them."""

    def __init__(self, db: Database, round_id: str, bills: tuple[job.Bill, ...]):
        self.db = db
        self.round_id = str(round_id)
        self.state = State(bills)
        self._news = asyncio.Event()

    async def load(self) -> Ledger:
        for row in await self.db.rows("select * from impostor.events where round_id = %s order by id", self.round_id):
            self._take(row)
        return self

    async def write(self, kind: str, key: str, *, agent: str | None = None, step: str | None = None, **data) -> Event:
        """Add a row. Writing the same key again changes nothing and gives back the first row."""
        async with self.db.pool.connection() as conn:  # one insert is all or nothing by itself
            row = await self.insert(conn, kind, key, agent=agent, step=step, **data)
        return self._take(row)

    async def insert(self, conn: AsyncConnection, kind: str, key: str, *, agent=None, step=None, **data) -> dict:
        """The insert alone, for a caller that has its own transaction. Call saw() once that is committed."""
        cursor = await conn.execute(
            "insert into impostor.events (round_id, kind, agent, step, key, data) values (%s, %s, %s, %s, %s, %s) "
            "on conflict (round_id, key) do nothing returning *",
            (self.round_id, kind, agent, step, key, Jsonb(data)),
        )
        row = await cursor.fetchone()
        if row is None:
            cursor = await conn.execute("select * from impostor.events where round_id = %s and key = %s", (self.round_id, key))
            row = await cursor.fetchone()
        return row

    def saw(self, row: dict) -> Event:
        return self._take(row)

    async def news(self) -> None:
        """Wait until something is added to the log."""
        await self._news.wait()

    def _take(self, row: dict) -> Event:
        event = Event(row["id"], row["at"], row["kind"], row["agent"], row["step"], row["key"], row["data"])
        self.state.apply(event)
        self._news.set()
        self._news = asyncio.Event()
        return event
