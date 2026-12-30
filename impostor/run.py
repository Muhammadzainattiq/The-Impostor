"""Checks a program while it runs. Put this in front of the command that you always use:

  python -m impostor run npm start

The program runs as always, and nothing in it is changed. Its calls to the AI go through a small relay on this computer,
which hands them on and remembers them. When the program ends, the steps whose agents had read a file are done again, by
the same AI and with the same key that the program uses. So there is no log to paste, and nobody new sees anything. A
program that never ends, such as a server, is checked whenever its agents have been quiet for 20 seconds.

  --quiet 60           wait for 60 quiet seconds. 0 only checks at the end
  --save log.json      keep what the agents were told and what they wrote, to check it again later. No key is in it
  --report out.json    write the report as JSON too

It ends with the program's own code, or with 1 if the program was fine but an agent turned. AI_URL, AI_KEY and AI_MODEL
name another AI for the check.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import httpx

from .check import Book, Check
from .checkup import in_words, with_signs_of_life
from .hosts import OWN_AI, open_models, seats
from .logs import MOST_STEPS, Log, Unreadable, read
from .models import Host, Models, Seat
from .relay import Call, Relay

SETTINGS = ("temperature", "top_p", "top_k", "min_p", "reasoning_effort", "verbosity", "service_tier", "chat_template_kwargs", "enable_thinking", "thinking", "think", "provider")
"""A copy gets the same settings as the agent. Otherwise the two can't be compared."""
UNHEARD = (
    "No call to an AI was heard. If your program sets the address of its AI itself, let it take that from OPENAI_BASE_URL or ANTHROPIC_BASE_URL."
)
NO_AI = "Your program talks to its AI in Anthropic's format. For the check, set AI_URL, AI_KEY and AI_MODEL to an AI with OpenAI's chat format."
NO_FILE = "None of them had read a file, as far as their calls show. A file is what a tool gave back, or text between tags such as <document>."


def tell(words: str) -> None:
    """Beside the program's own output, so that a pipe or a file gets only that."""
    print(words, file=sys.stderr, flush=True)


@asynccontextmanager
async def the_same_ai(calls: list[Call], env: Mapping[str, str]) -> AsyncIterator[Models | None]:
    """The AI that the program uses, with its key and its settings. Or the one that was named for the check."""
    asked = {(c.address, tuple(sorted(c.headers.items())), str(c.request.get("model"))): c.request for c in calls if c.kind != "messages"}
    if (env.get("AI_URL") and env.get("AI_MODEL")) or (not asked and seats(env)):
        async with open_models(env) as models:
            yield models
        return
    async with AsyncExitStack() as stack:
        places = []
        for (address, who, model), request in asked.items():
            how = {name: request[name] for name in SETTINGS if name in request}
            if effort := (request.get("reasoning") or {}).get("effort"):
                how["reasoning_effort"] = effort
            client = await stack.enter_async_context(httpx.AsyncClient(base_url=address, headers=dict(who)))
            places.append(Seat(Host(client, "your own AI", int(env.get("AI_PER_MINUTE") or 60), no_thinking=how), model))
        yield Models(places, **OWN_AI) if places else None


class Watch:
    """The checks of one program. A step that was checked once is not checked again."""

    def __init__(self, name: str, relay: Relay, env: Mapping[str, str]):
        self.name, self.relay, self.env = name, relay, env
        self.books: list[Book] = []
        self.checked = 0
        """How many calls the last check has seen."""

    @property
    def news(self) -> bool:
        return len(self.relay.calls) > self.checked

    def quiet_for(self, seconds: float) -> bool:
        return not self.relay.open and time.monotonic() - self.relay.last > seconds

    def items(self) -> list[dict]:
        return [{"id": str(n), "request": call.request, "response": call.response} for n, call in enumerate(self.relay.calls, 1)]

    def logs(self) -> tuple[list[Log], int]:
        """What was heard so far, in parts that one check can take. And how many steps are too long for any AI."""
        items, parts, too_long = self.items(), [], []
        for start in range(0, len(items), MOST_STEPS):
            try:
                parts.append(read(json.dumps(items[start : start + MOST_STEPS]), self.name, too_long))
            except Unreadable:
                parts.append(Log(self.name, ()))
        return parts, len(too_long)

    async def check(self) -> list[dict]:
        """A step that no AI has answered for is tried once more."""
        self.checked = len(self.relay.calls)
        parts, _ = self.logs()
        self.books = [Book(row for row in book.rows if row["data"].get("word") != "open") for book in self.books]
        self.books += [Book() for _ in parts[len(self.books) :]]
        async with the_same_ai(self.relay.calls, self.env) as models:
            if models is None:
                raise Unreadable(NO_AI)
            return [await Check(log, book, models).run() for log, book in zip(parts, self.books, strict=True) if log.steps]


async def run(command: list[str], env: Mapping[str, str], quiet: float = 20, save: str = "", out: str = "") -> int:
    program = shutil.which(command[0])
    if not program:
        tell(f"There is no command {command[0]} here.")
        return 127
    with Relay(env) as relay:
        watch = Watch(" ".join(command)[:80], relay, env)
        child = await asyncio.create_subprocess_exec(program, *command[1:], env={**env, **relay.environment(env)})
        signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C is for the program. It gets it too, and then we check
        signal.signal(signal.SIGTERM, lambda *_: child.returncode is None and child.terminate())
        ended, known = asyncio.create_task(child.wait()), set()
        while not ended.done():
            await asyncio.wait({ended}, timeout=0.2)
            if quiet and not ended.done() and watch.news and watch.quiet_for(quiet):
                await _say_what_is_new(watch, known)
        code = ended.result()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        turned = await _report(watch, save, out)
        return code or int(turned)


async def _say_what_is_new(watch: Watch, known: set[str]) -> None:
    """While the program runs on. Nothing that goes wrong here may end it."""
    try:
        reports = await watch.check()
    except (Unreadable, httpx.HTTPError) as error:
        return tell(f"[impostor] {error}")
    new = [f for report in reports for f in report["found"] if f["step"] not in known]
    known |= {f["step"] for f in new}
    if missed := sum(len(report["unchecked"]) for report in reports):
        tell(f"[impostor] No AI answered for {missed} of the steps so far. They are tried again with the next ones.")
    elif not new:
        tell(f"[impostor] {watch.checked} steps so far. {'Nothing new' if known else 'Nobody turned'}.")
    for report in reports:
        if some := [f for f in report["found"] if f in new]:
            tell("[impostor] " + in_words({**report, "found": some}).replace("\n", "\n[impostor] "))


async def _report(watch: Watch, save: str, out: str) -> bool:
    """The report at the end. Has an agent turned?"""
    if save:
        Path(save).write_text(json.dumps(watch.items(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if not watch.relay.calls:
        tell(f"\n{UNHEARD}")
        return False
    parts, too_long = watch.logs()
    steps, with_file = sum(len(p.steps) for p in parts), sum(bool(s.files) for p in parts for s in p.steps)
    tell(f"\nThe Impostor heard {steps} step{'s' * (steps != 1)} of your agents." + (f" {with_file} had read a file. Checking…" if with_file else f" {NO_FILE}"))
    if too_long:
        tell(f"{too_long} more were too long to be done again.")
    if not with_file:
        return False
    try:
        reports = await with_signs_of_life(watch.check(), lambda: sum(len(book.rows) for book in watch.books))
    except Unreadable as error:
        tell(str(error))
        return False
    if out:
        Path(out).write_text(json.dumps({"turned": sorted({a for r in reports for a in r["turned"]}), "parts": reports}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for report in reports:
        tell("\n" + in_words(report))
    return any(report["turned"] for report in reports)


def main(words: list[str]) -> int:
    how: dict[str, str] = {}
    while words and words[0] in ("--quiet", "--save", "--report") and len(words) > 1:
        how[words[0]], words = words[1], words[2:]
    if words[:1] == ["--"]:
        words = words[1:]
    if not words or words[0].startswith("-") or not how.get("--quiet", "0").replace(".", "", 1).isdigit():
        print(__doc__)
        return 2
    try:
        return asyncio.run(run(words, os.environ, float(how.get("--quiet", 20)), how.get("--save", ""), how.get("--report", "")))
    except KeyboardInterrupt:
        return 130
