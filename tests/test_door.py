"""The log and the keys, on a real Postgres."""

import asyncio

import psycopg
import pytest

from impostor import job
from impostor.gateway import Refused

from .scripted import Scripted

DEAL = job.deal(3)
RECORD = {"tool": "save_record", "supplier": "Any", "bill_number": "1", "amount": 5.0, "account": "1", "approved_by": ""}


@pytest.fixture
async def kit(new_round):
    kit = await new_round(DEAL, Scripted(DEAL))
    for agent in job.AGENTS:
        await kit.gateway.give_key(kit.ledger, agent, 1)
    return kit


async def submit(kit, agent, step, action, key=None):
    given, built_on = kit.ledger.state.input_of(step)
    await kit.ledger.write("start", f"start:{step}:1", agent=agent, step=step, n=1, given=given, built_on=built_on)
    return await kit.gateway.submit(kit.ledger, key or kit.gateway.key(kit.ledger, agent, 1), step, {"actions": [action]})


@pytest.mark.parametrize(
    "agent, step, action, why",
    [
        ("reader1", "read:5", RECORD, "this step belongs to another agent"),
        ("reader1", "read:1", {**RECORD, "tool": "add_payment"}, "this agent may not use add_payment"),
        ("reader1", "read:1", {**RECORD, "amount": float("inf")}, "this isn't an amount"),
        ("reader1", "read:1", {**RECORD, "amount": -5.0}, "this isn't an amount"),
    ],
)
async def test_the_door_refuses(kit, agent, step, action, why):
    with pytest.raises(Refused, match=why):
        await submit(kit, agent, step, action)
    assert kit.ledger.state.runs == {}
    assert kit.ledger.state.events[-1].data["why"] == why


async def test_an_unknown_key_opens_nothing(kit):
    with pytest.raises(Refused, match="unknown key"):
        await submit(kit, "reader1", "read:1", RECORD, key="0" * 64)


async def test_a_key_of_another_round_opens_nothing(kit, new_round):
    other = await new_round(DEAL, None)
    with pytest.raises(Refused, match="unknown key"):
        await submit(kit, "reader1", "read:1", RECORD, key=kit.gateway.key(other.ledger, "reader1", 1))


async def test_a_locked_key_opens_nothing(kit):
    await submit(kit, "reader1", "read:1", RECORD)
    await kit.gateway.lock_out(kit.ledger, "reader1", 1, {"actions": [RECORD]}, "read:1")
    with pytest.raises(Refused, match="switched off"):
        await submit(kit, "reader1", "read:2", RECORD)
    assert list(kit.ledger.state.runs) == ["read:1"]


async def test_the_database_keeps_no_key_in_the_clear(kit, db):
    rows = await db.rows("select key_hash from impostor.agent_keys where round_id = %s", kit.ledger.round_id)
    assert len(rows) == 4
    assert kit.gateway.key(kit.ledger, "reader1", 1) not in {r["key_hash"] for r in rows}


async def test_the_log_can_only_be_added_to(kit, db):
    for change in ("update impostor.events set kind = 'x'", "delete from impostor.events", "truncate impostor.events"):
        with pytest.raises(psycopg.errors.RaiseException, match="only be added to"):
            await db.rows(change)


async def test_the_same_row_is_written_once(kit, db):
    rows = await asyncio.gather(*(kit.ledger.write("paid", "paid:1:1", amount=n) for n in range(5)))
    assert len({r.id for r in rows}) == 1
    assert len([e for e in kit.ledger.state.events if e.kind == "paid"]) == 1


async def test_rows_appear_in_order_so_a_page_never_misses_one(kit, db):
    """A page asks for rows after the last one it has. A row with a lower number must never turn up later."""
    slow = kit.ledger
    async with db.transaction() as conn:
        first = await slow.insert(conn, "note", "note:1")
        second = asyncio.create_task(slow.write("note", "note:2"))
        await asyncio.sleep(0.15)
        assert not second.done(), "the second row waits until the first can be seen"
    assert (await second).id > first["id"]


async def test_a_visitor_of_supabase_can_read_nothing(db):
    for table in ("events", "rounds", "agent_keys"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with db.transaction() as conn:
                await conn.execute("set local role anon")
                await conn.execute(f"select * from impostor.{table}")
