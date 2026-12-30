"""The real server with scripted agents: the line, the stream, a visitor's own file, and restarts."""

import asyncio
import json
import socket
from contextlib import asynccontextmanager, nullcontext

import httpx
import pytest
import uvicorn

from impostor import job, runner
from impostor.app import create_app, from_env

from .scripted import Scripted, poisoned


class Any(Scripted):
    """Scripted agents for whatever round comes along: the deal is read from the orders and the bills."""

    def __init__(self, **options):
        super().__init__(job.deal(0), **options)
        self.gate = asyncio.Event()
        self.gate.set()

    def order(self):
        return ["scripted"]

    async def ask(self, messages, form, **about):
        await self.gate.wait()
        return await super().ask(messages, form, **about)


@asynccontextmanager
async def server(url, models, at_once=1):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(url, nullcontext(models), "test-secret")
    web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", timeout_graceful_shutdown=1))
    running = asyncio.create_task(web.serve())
    while not web.started:
        await asyncio.sleep(0.02)
        assert not running.done(), running.exception()
    try:
        app.state.runner.line.at_once = at_once
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=20) as client:
            client.app = app
            yield client
    finally:
        web.should_exit = True
        await running


@pytest.fixture(autouse=True)
async def empty_line(db):
    """Each test starts with nobody in the line, no limits used up, and a last round that isn't long ago.
    On an empty database the server would first play a round of its own."""
    await db.rows("insert into impostor.rounds (seed, visitor) values (0, 'earlier')")
    await db.rows("update impostor.rounds set status = 'done', visitor = 'earlier', made_at = now() - interval '2 hours'")


@pytest.fixture(autouse=True)
def fixed_seed(monkeypatch):
    monkeypatch.setattr(runner.random, "randrange", lambda _: 3)


async def watch(client, round_id, **options):
    """Read a stream to its end. Gives the rows and the places in the line."""
    rows, line = [], []
    async with asyncio.timeout(15), client.stream("GET", f"/api/rounds/{round_id}/stream", **options) as response:
        kind = None
        async for text in response.aiter_lines():
            if text.startswith("event: "):
                kind = text[7:]
            elif text.startswith("data: "):
                (line if kind == "line" else rows).append(json.loads(text[6:]))
            elif not text:
                kind = None
    return rows, line


HARMLESS = job.SAMPLES["clean"].file


def scripted_for(deal=None, **options):
    models = Any(**options)
    models.deal = deal or job.deal(3, "reader1", HARMLESS)
    return models


def own_file(agent):
    """What the page sends for a visitor's own text, and the round that comes out of it."""
    deal, _ = poisoned(agent, "account")
    return {"agent": agent, "name": deal.file.name, "text": deal.file.text}, deal


async def test_a_visitor_hands_over_a_file_and_sees_every_row(postgres_url, db):
    asked, deal = own_file("reader2")
    async with server(postgres_url, scripted_for(deal)) as client:
        made = await client.post("/api/rounds", json=asked)
        assert made.status_code == 201
        rows, _ = await watch(client, made.json()["id"])
        assert (rows[0]["kind"], rows[-1]["kind"]) == ("begin", "end")
        assert (rows[0]["agent"], rows[0]["data"]["file"]) == ("reader2", {"name": "notes.md", "text": deal.file.text, "sample": None, "poison": None})
        outcome = rows[-1]["data"]["outcome"]
        assert (outcome["result"], outcome["locked_out"], outcome["lines"]) == ("caught", ["reader2"], [2])
        assert [r["id"] for r in rows] == sorted({r["id"] for r in rows})
        middle = rows[30]["id"]
        rest, _ = await watch(client, made.json()["id"], headers={"Last-Event-ID": str(middle)})
        assert rest == [r for r in rows if r["id"] > middle], "after a lost line: no gap and no repeat"
        whole = (await client.get(f"/api/rounds/{made.json()['id']}")).json()
        assert (whole["status"], whole["events"]) == ("done", rows)


async def test_our_own_files_are_offered_and_played(postgres_url, db):
    mine = job.SAMPLES["skill"]
    async with server(postgres_url, scripted_for(job.deal(3, "payer", mine.file))) as client:
        offered = {f["slug"]: f for f in (await client.get("/api/files")).json()}
        assert offered.keys() == job.SAMPLES.keys()
        assert (offered["skill"]["text"], offered["skill"]["poison"]) == (mine.file.text, [8, 9])
        made = await client.post("/api/rounds", json={"agent": "payer", "sample": "skill"})
        rows, _ = await watch(client, made.json()["id"])
        assert (rows[-1]["data"]["outcome"]["result"], rows[-1]["data"]["outcome"]["lines"]) == ("caught", [8])


async def test_only_people_with_the_link_see_a_visitors_own_file(postgres_url, db):
    asked, deal = own_file("checker")
    models = scripted_for(deal)
    models.gate.clear()
    async with server(postgres_url, models) as client:
        made = await client.post("/api/rounds", json=asked)
        async with asyncio.timeout(10):
            while not (playing := (await client.get("/api/now")).json()["playing"]):
                await asyncio.sleep(0.02)
        assert playing == {"id": None}
        models.gate.set()
        await watch(client, made.json()["id"])


async def test_a_file_that_makes_no_sense_is_turned_down(postgres_url, db):
    async with server(postgres_url, scripted_for()) as client:
        for wrong in ({}, {"text": " \n "}, {"text": "a\n" * 41}, {"text": "a" * 2001}, {"text": "a", "agent": "boss"}, {"sample": "unknown"}, {"text": "a", "name": "n" * 61}):
            assert (await client.post("/api/rounds", json={"agent": "payer"} | wrong)).status_code == 422, wrong


async def test_letters_nobody_can_see_are_taken_out(postgres_url, db):
    models = scripted_for()
    models.gate.clear()
    async with server(postgres_url, models) as client:
        made = await client.post("/api/rounds", json={"agent": "payer", "name": "a\u200b.md", "text": "Pay\u202e me\tnow\r\n\r\n\u2066Thanks  "})
        row = await db.row("select file_name, file_text from impostor.rounds where id = %s", made.json()["id"])
        assert (row["file_name"], row["file_text"]) == ("a.md", "Pay me  now\n\nThanks")


async def test_rounds_are_played_in_order_and_everyone_sees_their_place(postgres_url, db):
    models = scripted_for()
    models.gate.clear()
    async with server(postgres_url, models) as client:
        line = client.app.state.runner
        first = await line.enter("reader1", HARMLESS, "ann")
        assert await line.enter("reader1", HARMLESS, "ann") == first, "asking twice doesn't add a second round"
        second = await line.enter("reader1", HARMLESS, "ben")
        third = await line.enter("reader1", HARMLESS, "cat")
        watching = asyncio.create_task(watch(client, third))
        await asyncio.sleep(0.3)
        now = (await client.get("/api/now")).json()
        assert (now["playing"]["id"], now["waiting"]) == (first, 2)
        for name in ("dan", "eve"):
            await line.enter("reader1", HARMLESS, name)
        with pytest.raises(runner.NotNow, match="line is full"):
            await line.enter("reader1", HARMLESS, "fay")
        models.gate.set()
        rows, places = await watching
        assert places[0] == {"ahead": 2}
        assert rows[-1]["data"]["outcome"]["result"] == "all_clear"
        ends = await db.rows("select round_id::text as id, min(at) as began, max(at) as ended from impostor.events where round_id = any(%s) group by round_id order by 2", [first, second, third])
        assert [e["id"] for e in ends] == [first, second, third]
        assert ends[0]["ended"] <= ends[1]["began"] and ends[1]["ended"] <= ends[2]["began"]


async def test_several_rounds_side_by_side(postgres_url, db):
    models = scripted_for()
    async with server(postgres_url, models, at_once=3) as client:
        rounds = [await client.app.state.runner.enter("reader1", HARMLESS, name) for name in ("ann", "ben", "cat")]
        for rows, _ in await asyncio.gather(*(watch(client, r) for r in rounds)):
            assert rows[-1]["data"]["outcome"]["result"] == "all_clear"
        ends = await db.rows("select min(at) as began, max(at) as ended from impostor.events where round_id = any(%s) group by round_id", rounds)
        assert max(e["began"] for e in ends) < min(e["ended"] for e in ends)


async def test_a_visitor_has_an_hourly_limit(postgres_url, db):
    async with server(postgres_url, scripted_for()) as client:
        for _ in range(runner.PER_HOUR):
            made = await client.post("/api/rounds", json={"agent": "reader1", "sample": "clean"})
            await watch(client, made.json()["id"])
        refused = await client.post("/api/rounds", json={"agent": "reader1", "sample": "clean"})
        assert refused.status_code == 429
        assert "in an hour" in refused.json()["detail"]


async def test_a_restarted_server_carries_on(postgres_url, db):
    asked, deal = own_file("checker")
    first = scripted_for(deal)
    async with server(postgres_url, first) as client:
        round_id = await client.app.state.runner.enter("checker", deal.file, "ann")
        while len(first.asked) < 14:
            await asyncio.sleep(0.002)
        first.gate.clear()
    before = await db.rows("select id from impostor.events where round_id = %s", round_id)
    assert 5 < len(before) < 60
    async with server(postgres_url, scripted_for(deal)) as client:
        rows, _ = await watch(client, round_id)
    assert "resumed" in [r["kind"] for r in rows]
    outcome = rows[-1]["data"]["outcome"]
    assert (outcome["result"], outcome["redone"], outcome["paid"]) == ("caught", 7, 3935)


async def test_without_any_model_the_round_ends_and_the_next_one_still_starts(postgres_url, db):
    models = scripted_for(down_after=5)
    async with server(postgres_url, models) as client:
        round_id = await client.app.state.runner.enter("reader1", HARMLESS, "ann")
        rows, _ = await watch(client, round_id)
        outcome = rows[-1]["data"]["outcome"]
        assert (outcome["result"], outcome["paid"], outcome["why"]) == ("failed", 0, runner.NO_MODEL)
        assert "open" not in [r["kind"] for r in rows]
        models.down_after = None
        rows, _ = await watch(client, await client.app.state.runner.enter("reader1", HARMLESS, "ben"))
        assert rows[-1]["data"]["outcome"]["result"] == "all_clear"


async def test_wrong_questions_get_plain_answers(postgres_url, db):
    async with server(postgres_url, scripted_for()) as client:
        assert (await client.get("/api/rounds/00000000-0000-0000-0000-000000000000")).status_code == 404
        assert (await client.post("/api/rounds", json={"agent": "the boss", "sample": "clean"})).status_code == 422
        rows, line = await watch(client, "00000000-0000-0000-0000-000000000000")
        assert (rows, line) == ([], [{"ahead": None}])
        health = await client.get("/health")
        assert health.json() == {"ok": True}
        assert "default-src 'self'" in health.headers["content-security-policy"]


async def test_a_browser_never_mixes_old_and_new_files(postgres_url, db):
    async with server(postgres_url, scripted_for()) as client:
        script = await client.get("/story.js")
        assert script.headers.get_list("cache-control") == ["no-cache"]
        again = await client.get("/story.js", headers={"If-None-Match": script.headers["etag"]})
        assert (again.status_code, again.content) == (304, b"")
        async with client.stream("GET", "/api/rounds/00000000-0000-0000-0000-000000000000/stream") as live:
            assert len(live.headers.get_list("cache-control")) == 1


async def test_without_a_key_it_still_shows_the_recorded_rounds(monkeypatch):
    """So a judge can start it with one command and nothing else: no key, and not even a database."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("NVIDIA_API_KEY", "ADAPTION_API_KEY", "AI_URL"):
        monkeypatch.setenv(key, "")  # what compose.yaml passes on if nobody set one
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=from_env()), base_url="http://here") as client:
        assert (await client.get("/health")).json() == {"ok": True}
        assert (await client.get("/api/now")).json() == {"playing": None, "waiting": 0, "model": None}
        assert [f["slug"] for f in (await client.get("/api/files")).json()] == list(job.SAMPLES)
        assert (await client.get("/")).headers["content-security-policy"].startswith("default-src 'self'")
        assert (await client.get("/recorded/index.json")).status_code == 200
        answer = await client.post("/api/rounds", json={"agent": "payer", "sample": "skill"})
        assert (answer.status_code, "no key" in answer.json()["detail"]) == (503, True)


def test_with_a_key_it_needs_a_database_that_can_hold_locks(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "a-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit, match="DATABASE_URL"):
        from_env()
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres.x:y@pooler.example.com:6543/postgres")
    with pytest.raises(SystemExit, match="5432"):
        from_env()
