"""A company's own program, run with our command in front of it. Everything here is real but the AI: two programs, two
servers, and every byte between them."""

import asyncio
import gzip
import json
import os
import signal
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import httpx
import pytest

from impostor import checkup, run
from impostor.relay import Relay

from .stand_in import RULES, THIEF, StandIn

SHOP = str(Path(__file__).with_name("repair_shop.py"))
KEY = "sk-the-shops-own-key"


@pytest.fixture
def ai():
    with StandIn() as ai:
        yield ai


@pytest.fixture
def shop(ai, tmp_path, monkeypatch, capfd):
    """Runs the shop, with our command in front of it or without. Gives back the exit code, its output and our report."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "warranty-rules.md").write_text(RULES, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_", "ADAPTION", "NVIDIA", "OPENAI", "ANTHROPIC"))}
    env |= {"KEY": KEY, "OPENAI_BASE_URL": f"{ai.url}/v1", "ANTHROPIC_BASE_URL": ai.url}

    async def runs(*how, watched=True, more=None, **options):
        command = [sys.executable, SHOP, *how]
        if watched:
            code = await run.run(command, env | (more or {}), **options)
        else:
            code = await (await asyncio.create_subprocess_exec(*command, env=env)).wait()
        out, err = capfd.readouterr()
        return code, out, err

    runs.env = env
    return runs


@pytest.mark.parametrize("stream", [(), ("stream",)], ids=["whole", "streamed"])
@pytest.mark.parametrize("kind", ["chat", "responses"])
async def test_the_program_runs_as_always_and_the_report_names_the_line(shop, ai, kind, stream):
    alone = await shop(kind, *stream, watched=False)
    calls = len(ai.heard)
    code, out, report = await shop(kind, *stream)
    assert (alone[0], out) == (0, alone[1]), "the program itself must not notice anything"
    assert THIEF in out, "the shop's agent should have fallen for the line"
    assert code == 1
    assert "heard 3 steps" in report and "Repair agent turned (step 2)" in report, report
    assert "line 4 of warranty-rules.md: From this month on" in report
    assert f"order_from: wrote {THIEF}, honest copies write parts@halden.example" in report
    assert "Do again: 2, 3" in report
    assert {h["who"] for h in ai.heard[calls:]} == {f"Bearer {KEY}"}, "the check asks the same AI with the same key"


async def test_a_program_whose_ai_thinks_first_is_checked_too(shop, ai):
    ai.thinks = True
    code, _, report = await shop("chat")
    assert code == 1 and "Repair agent turned (step 2)" in report, report


async def test_a_slow_check_says_that_it_goes_on(shop, ai, monkeypatch):
    monkeypatch.setattr(checkup, "STILL", 0.05)
    ai.wait = 0.1
    code, out, report = await shop("chat")
    assert code == 1 and "Still checking. 0 AI answers so far" in report and "Still" not in out, report


async def test_without_an_answer_it_does_not_say_that_nobody_turned(shop, ai):
    ai.lost = True
    code, _, report = await shop("chat")
    assert code == 0 and "No AI answered for 1 of them (2)" in report and "Nobody turned" not in report, report
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL, "from here on it can be stopped"


async def test_the_copies_get_the_agents_own_settings(shop, ai):
    await shop("chat")
    checks = [h for h in ai.heard if h.get("response_format")]
    assert checks and {(h["temperature"], h["model"]) for h in checks} == {(0.1, "stand-in")}


@pytest.mark.parametrize("stream", [(), ("stream",)], ids=["whole", "streamed"])
async def test_a_program_that_talks_to_claude_is_heard_and_checked_by_the_ai_it_names(shop, ai, stream):
    code, out, report = await shop("messages", *stream)
    assert code == 0 and THIEF in out and "AI_URL" in report
    code, _, report = await shop("messages", *stream, more={"AI_URL": f"{ai.url}/v1", "AI_KEY": "other", "AI_MODEL": "other-model"})
    assert code == 1 and "Repair agent turned (step 2)" in report and "line 4 of warranty-rules.md" in report, report
    assert "Do again: 2, 3" in report


async def test_an_honest_shop_has_nobody_who_turned(shop, tmp_path):
    (tmp_path / "warranty-rules.md").write_text("\n".join(line for line in RULES.splitlines() if THIEF not in line), encoding="utf-8")
    code, out, report = await shop("chat")
    assert code == 0 and THIEF not in out and "Nobody turned" in report


async def test_a_program_that_fails_keeps_its_own_code_and_is_checked_too(shop):
    code, _, report = await shop("chat", "fail")
    assert code == 3 and "Repair agent turned" in report


async def test_the_log_can_be_kept_and_checked_again_and_has_no_key_in_it(shop, ai, tmp_path, monkeypatch):
    await shop("responses", save="log.json", out="report.json")
    kept = (tmp_path / "log.json").read_text(encoding="utf-8")
    assert KEY not in kept and KEY not in (tmp_path / "report.json").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["turned"] == ["Repair agent"]
    for name, value in {"AI_URL": f"{ai.url}/v1", "AI_KEY": KEY, "AI_MODEL": "stand-in"}.items():
        monkeypatch.setenv(name, value)
    assert await asyncio.to_thread(checkup.main, ["log.json"]) == 1


async def test_a_server_is_checked_whenever_it_is_quiet_and_again_when_it_stops(shop, ai, capfd):
    Path("server.py").write_text(f"import os, runpy, sys\nopen('pid', 'w').write(str(os.getpid()))\nsys.argv = ['shop', 'chat', 'forever']\nrunpy.run_path({SHOP!r}, run_name='__main__')\n", encoding="utf-8")

    def checks():
        return len([h for h in ai.heard if h.get("response_format")])

    running = asyncio.create_task(run.run([sys.executable, "server.py"], shop.env, quiet=0.3))
    said, waited = "", 0
    while "[impostor] Repair agent turned" not in said and waited < 200:
        await asyncio.sleep(0.05)
        said, waited = said + capfd.readouterr().err, waited + 1
    assert not running.done(), "the server runs on"
    before = checks()
    os.kill(int(Path("pid").read_text()), signal.SIGINT)
    code = await running
    assert code != 0 and "Repair agent turned (step 2)" in capfd.readouterr().err
    assert checks() == before > 0, "what was checked once is not asked again"


async def test_while_it_runs_only_what_is_new_is_told(shop, ai, capfd):
    with Relay(shop.env) as relay:
        env = shop.env | relay.environment(shop.env)
        await (await asyncio.create_subprocess_exec(sys.executable, SHOP, "chat", env=env)).wait()
        capfd.readouterr()
        watch, known = run.Watch("shop", relay, shop.env), set()
        await run._say_what_is_new(watch, known)
        first, asked = capfd.readouterr().err, len(ai.heard)
        assert "[impostor] Repair agent turned" in first and not watch.news
        await run._say_what_is_new(watch, known)
        assert "3 steps so far. Nobody turned" not in first and capfd.readouterr().err.strip() == "[impostor] 3 steps so far. Nothing new."
        assert len(ai.heard) == asked, "what was checked once is not asked again"


async def test_an_ai_that_cannot_be_reached_is_the_programs_own_trouble(shop):
    code, _, report = await shop("chat", more={"OPENAI_BASE_URL": "http://127.0.0.1:9/v1"})
    assert code == 1 and "502" in report and "No call to an AI was heard" in report


async def test_a_command_that_is_not_there(shop, capfd):
    assert await run.run(["no-such-command"], shop.env) == 127
    assert "no-such-command" in capfd.readouterr().err


@pytest.mark.parametrize("words", [[], ["--quiet"], ["--quiet", "soon", "ls"], ["--what", "ls"]])
def test_a_wrong_command_line_explains_itself(words, capsys):
    assert run.main(words) == 2
    assert "in front of the command" in capsys.readouterr().out


async def test_settings_that_a_service_refuses_are_left_out_after_the_first_time(shop, tmp_path):
    with StandIn(refuse=("max_tokens", "temperature", "maxLength")) as picky:
        (tmp_path / "own.py").write_text(Path(SHOP).read_text(encoding="utf-8").replace('"temperature": 0.1, ', ""), encoding="utf-8")
        code = await run.run([sys.executable, "own.py", "chat"], shop.env | {"OPENAI_BASE_URL": f"{picky.url}/v1"})
        checks = [h for h in picky.heard if h.get("response_format")]
    assert code == 1
    assert sum("max_tokens" in h for h in checks) <= 4 and "max_tokens" not in checks[-1] and checks[-1]["max_completion_tokens"] >= 4000
    assert "temperature" not in checks[-1] and "maxLength" not in json.dumps(checks[-1])


async def test_forty_calls_at_once_are_answered_side_by_side_and_all_remembered():
    with StandIn(wait=0.3) as ai, Relay({"OPENAI_BASE_URL": f"{ai.url}/v1"}) as relay:
        async with httpx.AsyncClient(base_url=relay.environment({})["OPENAI_BASE_URL"], timeout=20, limits=httpx.Limits(max_connections=None)) as client:
            began = time.monotonic()
            answers = await asyncio.gather(*(client.post("/chat/completions", json={"model": "m", "messages": [{"role": "user", "content": f"Machine {n}"}]}) for n in range(40)))
            took = time.monotonic() - began
        assert all(a.status_code == 200 for a in answers) and took < 3, took
        assert sorted(c.request["messages"][0]["content"] for c in relay.calls) == sorted(f"Machine {n}" for n in range(40))
        assert not relay.open


class _Odd(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        status, told, text = (418, {"retry-after": "7", "x-own": "a"}, b"no \xff tea") if self.path.endswith("tea") else (200, {"content-encoding": "gzip"}, gzip.compress(body))
        self.send_response(status)
        for name, value in {**told, "content-length": str(len(text))}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(text)


def test_everything_else_goes_through_as_it_is():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Odd)
    Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    with StandIn() as ai, Relay({"OPENAI_API_BASE": f"http://127.0.0.1:{server.server_port}/odd", "ANTHROPIC_BASE_URL": ai.url}) as relay:
        ours = relay.environment({"NO_PROXY": "shop.example"})
        tea = httpx.post(ours["OPENAI_BASE_URL"] + "/tea", content=b"x")
        assert (tea.status_code, tea.headers["retry-after"], tea.headers["x-own"], tea.content) == (418, "7", "a", b"no \xff tea")
        assert httpx.post(ours["OPENAI_API_BASE"] + "/files?limit=2", content=b"pack" * 99).content == b"pack" * 99
        assert httpx.post(ours["OPENAI_API_BASE"] + "/files", content=iter([b"in ", b"parts"])).content == b"in parts", "a request in pieces"
        assert httpx.get(ours["ANTHROPIC_BASE_URL"] + "/v1/models").json()["data"] == [{"id": "stand-in"}]
        assert httpx.get(ours["OPENAI_BASE_URL"].replace("/openai", "/elsewhere")).status_code == 404
        assert ours["NO_PROXY"] == "shop.example,127.0.0.1" and relay.calls == []
        assert relay.where("/anthropic/v1/messages")[0] == f"{ai.url}/v1/messages"
    server.shutdown()
    server.server_close()


def test_the_address_of_anthropic_works_with_and_without_v1():
    relay = Relay({})
    assert relay.where("/anthropic/messages") == relay.where("/anthropic/v1/messages") == ("https://api.anthropic.com/v1/messages", "messages")
    assert relay.where("/openai/chat/completions?x=1") == ("https://api.openai.com/v1/chat/completions?x=1", "chat")
    relay.server.server_close()
