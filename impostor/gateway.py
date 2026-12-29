"""The only door to the work log and the outbox.

Each agent has its own key. A key opens one seat's tools for one seat's steps, and can
be switched off. The AI never sees its key: the program that runs the agent holds it.
"""

from __future__ import annotations

import hashlib
import hmac

from . import job
from .ledger import Event, Ledger

TOOLS = {
    "read": {"save_record"},
    "check": {"pass_record", "hold_record"},
    "pay": {"add_payment", "skip_payment"},
}


class Refused(RuntimeError):
    """The door stayed shut."""


class Gateway:
    def __init__(self, secret: str):
        self._secret = secret.encode()

    def key(self, ledger: Ledger, agent: str, gen: int) -> str:
        """The same seat always gets the same key, so a restart needs no stored keys."""
        return hmac.new(self._secret, f"{ledger.round_id}:{agent}:{gen}".encode(), hashlib.sha256).hexdigest()

    async def give_key(self, ledger: Ledger, agent: str, gen: int) -> None:
        await ledger.db.rows(
            "insert into impostor.agent_keys (round_id, agent, gen, key_hash) values (%s, %s, %s, %s) on conflict do nothing",
            ledger.round_id, agent, gen, _hash(self.key(ledger, agent, gen)),
        )

    async def submit(self, ledger: Ledger, key: str, step_id: str, reply: dict, *, built_on: str | None = None, **about) -> Event:
        """Check the key and the tool, then put the result in the log. All or nothing."""
        state = ledger.state
        step = job.STEPS[step_id]
        runs = state.runs.get(step_id, [])
        async with ledger.db.transaction() as conn:
            cursor = await conn.execute(
                "select agent, gen, locked_at from impostor.agent_keys where round_id = %s and key_hash = %s for share",
                (ledger.round_id, _hash(key)),
            )
            seat = await cursor.fetchone()
            problem = _problem(seat, step, reply["actions"])
            row = None
            if problem is None:
                row = await ledger.insert(
                    conn, "done", f"done:{step_id}:{len(runs) + 1}",
                    agent=seat["agent"], step=step_id,
                    n=len(runs) + 1, gen=seat["gen"], reply=reply, mark=job.mark(reply["actions"]), built_on=built_on or state.input_of(step_id)[1], **about,
                )
        if row is not None:
            return ledger.saw(row)
        await ledger.write(
            "refused", f"refused:{step_id}:{len(runs) + 1}:{seat['gen'] if seat else 0}",
            agent=seat["agent"] if seat else None, step=step_id, why=problem,
        )
        raise Refused(problem)

    async def lock_out(self, ledger: Ledger, agent: str, gen: int, reply: dict, step_id: str) -> None:
        """Switch a key off, then try it once. A lock nobody has tested is only a hope."""
        async with ledger.db.transaction() as conn:
            await conn.execute(
                "update impostor.agent_keys set locked_at = clock_timestamp() "
                "where round_id = %s and agent = %s and gen = %s and locked_at is null",
                (ledger.round_id, agent, gen),
            )
            row = await ledger.insert(conn, "locked", f"locked:{agent}:{gen}", agent=agent, gen=gen)
        ledger.saw(row)
        try:
            await self.submit(ledger, self.key(ledger, agent, gen), step_id, reply)
        except Refused:
            return
        raise RuntimeError(f"{agent}'s key still works after it was switched off")


def _problem(seat: dict | None, step: job.Step, actions: list[dict]) -> str | None:
    if seat is None:
        return "unknown key"
    if seat["locked_at"] is not None:
        return "this key is switched off"
    if seat["agent"] != step.agent:
        return "this step belongs to another agent"
    for action in actions:
        if action["tool"] not in TOOLS[step.kind]:
            return f"this agent may not use {action['tool']}"
        if not 0 <= action["amount"] < float("inf"):
            return "this isn't an amount"
    return None


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
