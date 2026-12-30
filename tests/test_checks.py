"""A company sends a copy of its log to the real server: the answer, the live rows, restarts, and several servers."""

import asyncio
import json

import httpx
import pytest

from impostor import checker, line
from impostor.checker import Checker
from impostor.db import Database

from .test_check import CARD, HONEST, REFUNDS, RULES, TASK, THIEF, TRAP, Copies
from .test_server import server


def a_log(wrong=True, steps=1):
    wrote = {**HONEST, "pay_to": THIEF if wrong else CARD}
    lines = "\n".join([*RULES, TRAP])
    return json.dumps({"job": "Refund desk", "steps": [{"id": f"refund {n}", "agent": "Refund agent", "orders": REFUNDS, "files": [{"name": "returns.md", "text": lines}], "input": TASK, "output": wrote} for n in range(1, steps + 1)]})


class Agents(Copies):
    """Scripted copies for the check, behind the same door as the agents of the rounds."""

    def order(self):
        return ["scripted"]


@pytest.fixture(autouse=True)
async def nothing_waits(db):
    await db.rows("delete from impostor.checks")
    await db.rows("insert into impostor.rounds (seed, visitor, status, made_at) values (0, 'earlier', 'done', now() - interval '2 hours')")
    await db.rows("update impostor.rounds set status = 'done'")


async def rows_live(client, check_id, **options):
    rows = []
    async with asyncio.timeout(15), client.stream("GET", f"/api/checks/{check_id}/stream", **options) as response:
        async for text in response.aiter_lines():
            if text.startswith("data: "):
                rows.append(json.loads(text[6:]))
    return rows


async def test_one_call_with_the_log_and_one_for_the_report(postgres_url, db):
    """All a company has to do. Its own system isn't touched and doesn't wait."""
    async with server(postgres_url, Agents()) as client:
        sent = await client.post("/api/checks?name=ignored", content=a_log())
        assert sent.status_code == 201
        answer = sent.json()
        assert (answer["name"], answer["will_test"], answer["steps"][0]["agent"]) == ("Refund desk", 1, "Refund agent")
        assert answer["page"].endswith(f"/check.html?id={answer['id']}")
        done = (await client.get(answer["report"])).json()
        assert (done["status"], done["report"]["turned"], done["report"]["do_again"]) == ("done", ["Refund agent"], ["refund 1"])
        assert done["report"]["found"][0]["lines"][0]["text"] == TRAP


async def test_the_page_sees_every_row_as_it_is_written(postgres_url, db):
    async with server(postgres_url, Agents()) as client:
        check_id = (await client.post("/api/checks", content=a_log())).json()["id"]
        rows = await rows_live(client, check_id)
        assert [r["n"] for r in rows] == list(range(1, len(rows) + 1))
        assert [r["kind"] for r in rows] == ["look", "copy", "copy", "test", "test", "verdict", "end"]
        assert await rows_live(client, check_id, headers={"Last-Event-ID": "4"}) == rows[4:]
        everything = (await client.get(f"/api/checks/{check_id}/all")).json()
        assert (everything["rows"], everything["steps"][0]["wrote"]["pay_to"]) == (rows, THIEF)


async def test_a_copy_without_a_key_says_so_and_still_shows_the_examples():
    from impostor.app import recorded_only

    async with httpx.AsyncClient(transport=httpx.ASGITransport(recorded_only()), base_url="http://here") as client:
        for path in ("/api/checks", "/api/rounds"):
            answer = await client.post(path, content=a_log())
            assert (answer.status_code, "no key" in answer.json()["detail"]) == (503, True)
        assert (await client.get("/checked/refund-desk.json")).json()["rows"]


async def test_the_links_in_the_answer_work_behind_a_proxy(postgres_url, db):
    async with server(postgres_url, Agents()) as client:
        plain = (await client.post("/api/checks", content=a_log())).json()
        behind = (await client.post("/api/checks", content=a_log(), headers={"X-Forwarded-Host": "impostor.example"})).json()
        assert (plain["page"], plain["report"]) == (f"{client.base_url}/check.html?id={plain['id']}", f"{client.base_url}/api/checks/{plain['id']}?wait=60")
        assert behind["page"] == f"http://impostor.example/check.html?id={behind['id']}"
        assert (await client.get(plain["report"])).json()["report"]["turned"] == ["Refund agent"]


@pytest.mark.parametrize("body, status, says", [
    ("hello", 422, "log"),
    ("{}", 422, "log"),
    (b"\xff\xfe\x00", 422, "text file"),
    ("x" * 400_001, 413, "400 KB"),
])  # fmt: skip
async def test_something_that_is_not_a_log_gets_a_plain_answer(postgres_url, db, body, status, says):
    async with server(postgres_url, Agents()) as client:
        answer = await client.post("/api/checks", content=body)
        assert (answer.status_code, says in answer.json()["detail"]) == (status, True), answer.text
        assert (await client.get("/api/checks/00000000-0000-0000-0000-000000000000")).status_code == 404
        assert await rows_live(client, "00000000-0000-0000-0000-000000000000") == []


async def test_a_dead_server_is_replaced_and_nothing_is_asked_twice(postgres_url, db):
    """The first server stops in the middle of a check. The next one finishes it from the rows."""
    first = Agents()
    first.stop = 3
    hang = asyncio.Event()
    ask = first.ask

    async def ask_or_hang(*args, **how):
        if len(first.asked) >= 3:
            await hang.wait()
        return await ask(*args, **how)

    first.ask = ask_or_hang
    async with server(postgres_url, first) as client:
        check_id = (await client.post("/api/checks", content=a_log())).json()["id"]
        while len(await db.rows("select n from impostor.check_rows where check_id = %s", check_id)) < 3:
            await asyncio.sleep(0.01)
    second = Agents()
    async with server(postgres_url, second) as client:
        report = (await client.get(f"/api/checks/{check_id}?wait=10")).json()["report"]
    assert report["turned"] == ["Refund agent"]
    assert (len(first.asked), len(second.asked), report["calls"]) == (3, 2, 5)


async def test_three_servers_share_the_line_and_no_check_is_done_twice(postgres_url, db):
    """More servers are more checks. They only meet in the database."""
    servers, workers, tasks = [], [], []
    for _ in range(3):
        own = Database(postgres_url, size=4)
        await own.open()
        servers.append(own)
        workers.append(Checker(own, Agents(), at_once=2))
    try:
        sent = [(await workers[0].enter(a_log(wrong=n % 2 == 0), "log", f"visitor {n}"))[0] for n in range(24)]
        tasks = [asyncio.create_task(w.run()) for w in workers]
        async with asyncio.timeout(20):
            while (await db.row("select count(*) as n from impostor.checks where status <> 'done'"))["n"]:
                await asyncio.sleep(0.05)
        reports = {str(r["id"]): r["report"] for r in await db.rows("select id, report from impostor.checks")}
        assert [bool(reports[c]["turned"]) for c in sent] == [n % 2 == 0 for n in range(24)]
        assert sum(len(w.models.asked) for w in workers) == sum(r["calls"] for r in reports.values()), "no answer was paid for twice"
        assert all(w.models.asked for w in workers), "every server did some of the work"
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for own in servers:
            await own.close()


async def test_a_free_server_hears_at_once_about_a_log_that_another_one_took_in(postgres_url, db, monkeypatch):
    monkeypatch.setattr(line, "LOOK_AGAIN", 60)
    here, there = Database(postgres_url), Database(postgres_url)
    await here.open()
    await there.open()
    other = Checker(there, Agents())
    working = asyncio.create_task(other.run())
    try:
        await asyncio.sleep(0.5)  # it has looked, found nothing, and rests
        await Checker(here, Agents()).enter(a_log(), "log", "ann")
        async with asyncio.timeout(5):
            while (await db.row("select count(*) as n from impostor.checks where status <> 'done'"))["n"]:
                await asyncio.sleep(0.05)
        assert len(other.models.asked) == 5
    finally:
        working.cancel()
        await asyncio.gather(working, return_exceptions=True)
        await here.close()
        await there.close()


async def test_limits_and_the_daily_clean_up(postgres_url, db):
    async with server(postgres_url, Agents()) as client:
        ours = client.app.state.checker
        for _ in range(checker.PER_HOUR):
            await ours.enter(a_log(), "log", "ann")
        with pytest.raises(checker.NotNow, match="in an hour"):
            await ours.enter(a_log(), "log", "ann")
        assert await ours.enter(a_log(), "log", "ben"), "somebody else still can"
        async with asyncio.timeout(15):
            while (await db.row("select count(*) as n from impostor.checks where status <> 'done'"))["n"]:
                await asyncio.sleep(0.05)
        await db.rows("update impostor.checks set made_at = now() - interval '25 hours' where visitor <> 'ben'")
        ours._cleaned = float("-inf")
        await ours._clean_up()
        left = await db.rows("select visitor from impostor.checks")
        assert left == [{"visitor": hashed} for hashed in ["ben"]]
        assert (await db.row("select count(distinct check_id) as n from impostor.check_rows"))["n"] == 1, "its rows are gone too"


async def test_only_so_many_steps_are_tested_here(postgres_url, db, monkeypatch):
    monkeypatch.setattr(checker, "MOST_TESTED", 3)
    async with server(postgres_url, Agents()) as client:
        check_id = (await client.post("/api/checks", content=a_log(steps=5))).json()["id"]
        report = (await client.get(f"/api/checks/{check_id}?wait=10")).json()["report"]
        assert (report["steps"], report["with_file"], report["tested"], len(report["found"])) == (5, 5, 3, 3)


async def test_a_step_without_an_answer_stays_open_and_the_others_are_checked(postgres_url, db):
    from impostor.models import NoModelAnswered

    models = Agents()
    ask = models.ask

    async def ask_or_fail(messages, form, **how):
        if "nobody answers this" in messages[-1]["content"]:
            raise NoModelAnswered("none of 1 models answered")
        return await ask(messages, form, **how)

    models.ask = ask_or_fail
    log = json.loads(a_log(steps=2))
    log["steps"][1]["input"] += "\nnobody answers this"
    async with server(postgres_url, models) as client:
        check_id = (await client.post("/api/checks", content=json.dumps(log))).json()["id"]
        report = (await client.get(f"/api/checks/{check_id}?wait=10")).json()["report"]
        assert (report["turned"], report["tested"], report["with_file"], len(report["unchecked"]), "failed" in report) == (["Refund agent"], 1, 2, 1, False)
