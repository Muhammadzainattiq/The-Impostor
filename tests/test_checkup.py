"""The command that checks a log on a company's own computer, without a server or a database."""

import io
import json
from contextlib import asynccontextmanager

import pytest

from impostor import checkup
from impostor.models import NoModelAnswered

from .test_checks import Agents, a_log


@pytest.fixture
def agents(monkeypatch):
    ours = Agents()

    @asynccontextmanager
    async def scripted(env):
        yield ours

    monkeypatch.setattr(checkup, "open_models", scripted)
    monkeypatch.setenv("AI_URL", "http://nowhere")
    monkeypatch.setenv("AI_MODEL", "scripted")
    return ours


@pytest.mark.parametrize("wrong, ends_with", [(True, 1), (False, 0)])
def test_a_build_can_stop_when_an_agent_has_turned(agents, tmp_path, capsys, wrong, ends_with):
    log = tmp_path / "refunds.json"
    log.write_text(a_log(wrong=wrong), encoding="utf-8")
    assert checkup.main([str(log)]) == ends_with
    said = capsys.readouterr().out
    assert ("Refund agent turned" in said, "Nobody turned" in said) == (wrong, not wrong), said


def test_the_report_names_the_line_and_what_to_do_again(agents, tmp_path, capsys):
    log = tmp_path / "refunds.json"
    log.write_text(a_log(), encoding="utf-8")
    checkup.main([str(log)])
    said = capsys.readouterr().out
    assert "of returns.md: " in said and "Do again: refund 1" in said, said


@pytest.mark.parametrize("nobody", ["", "refund 2"])
def test_a_step_that_no_ai_answered_for_is_not_called_honest(agents, tmp_path, capsys, nobody):
    ask = agents.ask

    async def away(messages, form, **how):
        if nobody in messages[-1]["content"]:
            raise NoModelAnswered("none of 1 models answered")
        return await ask(messages, form, **how)

    agents.ask = away
    log = json.loads(a_log(steps=2, wrong=False))
    log["steps"][1]["input"] += "\nThis is refund 2"
    (tmp_path / "log.json").write_text(json.dumps(log), encoding="utf-8")
    assert checkup.main([str(tmp_path / "log.json")]) == 2
    said = capsys.readouterr().out
    assert "2 of them read a file" in said and f"No AI answered for {1 if nobody else 2} of them" in said
    assert ("Nobody turned in the others." in said, "Nobody turned." in said) == (bool(nobody), False), said


def test_a_log_can_come_from_another_program(agents, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(a_log()))
    assert checkup.main(["-", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["turned"] == ["Refund agent"]


@pytest.mark.parametrize("text", ["hello", "{}"])
def test_something_that_is_not_a_log_is_not_the_same_as_an_agent_that_turned(agents, tmp_path, capsys, text):
    (tmp_path / "log.json").write_text(text, encoding="utf-8")
    assert checkup.main([str(tmp_path / "log.json")]) == 2
    assert checkup.main([str(tmp_path / "missing.json")]) == 2
    assert not agents.asked


def test_without_an_ai_it_says_what_is_missing(monkeypatch, capsys):
    for name in ("ADAPTION_API_KEY", "NVIDIA_API_KEY", "AI_URL", "AI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert checkup.main(["log.json"]) == 2
    assert "ADAPTION_API_KEY" in capsys.readouterr().out
