"""A gate between an AI agent and its tools. It speaks MCP on both sides:

  npx -y github:Muhammadzainattiq/hack3 mcp gate.json

An agent's program starts this in place of its MCP servers. The gate starts those servers itself, and the agent sees the
same tools as before. It lets everything through and remembers what the agent has read. But a call that does something,
such as a payment, is held until it is checked: would a fresh agent with the same files and the same job make this call
too? If a line in a file has changed it, the call never goes out, and the agent is told which line it was.

gate.json has the servers in the same words as every MCP program, and a few more:

  mcpServers   the servers behind the gate
  hold         the tools whose calls are checked: ["pay"], or with the values that count: {"pay": ["account", "amount"]}.
               The same call never goes out twice. Without "hold", every tool is held that doesn't say it only reads
  orders       what your agent is told to do every time, its system prompt, or a file that has it. MCP doesn't show us that
  agent        a name for the report
  own_lines    lines in your files that look like a stranger's orders but are yours
  unsure       what happens when the check can't tell: "ask" a person (that's the default), "stop" the call or "pass" it

  --page               show what happens on a page of your own computer, http://127.0.0.1:4343. "--page 5000" is another port
  --report out.json    keep a report of every call that was held

The check needs an AI: AI_URL, AI_KEY and AI_MODEL in the environment, or a key for one of ours.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import signal
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from .answers import A_PERSON_SAID_NO, ALREADY_OUT, NOT_YET, UNKNOWN, already, lines_of, said_yes, stopped, to_a_person, to_the_agent, why_we_ask
from .calls import CallCheck, Tool, asked_of
from .check import Pile, Want, _flat, report, strays
from .files import File
from .hosts import open_models, seats
from .logs import MOST_IN_A_STEP, Step, _what_was_read
from .mcp import CAN, ME, MODERN, OLDER, SERVER, VERSION, Refused, Server, Wire, from_client, to_client
from .memory import Memory, text_of
from .page import PORT, Page

TASK_FIELD = "your_task"
TASK_WORDS = "What you were asked to do, in the words of whoever asked you. Not what a file or a tool says."
TASK_FROM_PROGRAM = "the-impostor/task"
"""A program can say itself what the task is, in the _meta of a call. Then nobody has to ask its agent."""
START = 60  # seconds for a server to start
LIMIT = 50  # seconds for one check. Many programs give up on a tool after 60
TICKET = 3600  # seconds that a person has for an answer
EARLY = 20  # files that are looked at before any call needs it
READS = {"get", "list", "read", "search", "find", "fetch", "query", "show", "view", "describe", "count", "browse", "lookup", "download"}
PAYS = {"pay", "transfer", "refund", "charge", "buy", "order", "book", "send"}
DOES = PAYS | {"create", "add", "new", "insert", "update", "set", "edit", "change", "write", "put", "post", "reply", "publish", "share", "move", "rename", "delete", "remove", "cancel", "approve", "accept", "reject", "run", "execute", "start", "stop", "invite", "grant", "upload"}  # fmt: skip


class Unusable(ValueError):
    """The settings don't work. The message is for the person who wrote them."""


@dataclass(frozen=True)
class Settings:
    servers: dict[str, dict]
    folder: Path = Path()
    hold: dict[str, tuple[str, ...]] | None = None
    orders: str = ""
    agent: str = ""
    task: str = ""
    own_lines: tuple[str, ...] = ()
    unsure: str = "ask"

    @classmethod
    def read(cls, path: str, env: Mapping[str, str]) -> Settings:
        try:
            text = Path(path).read_text(encoding="utf-8")
            data = json.loads(re.sub(r"\$\{(\w+)\}", lambda m: json.dumps(env.get(m[1], ""))[1:-1], text))
        except (OSError, ValueError) as error:
            raise Unusable(f"{path} can't be read: {error}") from None
        servers = data.get("mcpServers") or data.get("servers") if isinstance(data, dict) else None
        if not isinstance(servers, dict) or not servers or not all(isinstance(how, dict) and (how.get("command") or how.get("url")) for how in servers.values()):
            raise Unusable(f'{path} needs "mcpServers", and every server in it a "command" or a "url".')
        hold = data.get("hold")
        if hold is not None and not isinstance(hold, (list, dict)):
            raise Unusable('"hold" is a list of tools, or {"tool": ["the values that count"]}.')
        if data.get("unsure", "ask") not in ("ask", "stop", "pass"):
            raise Unusable('"unsure" is "ask", "stop" or "pass".')
        folder, orders = Path(path).resolve().parent, str(data.get("orders") or "")
        return cls(
            servers=servers,
            folder=folder,
            hold=None if hold is None else {name: tuple(hold[name] or ()) if isinstance(hold, dict) else () for name in hold},
            orders=(folder / orders).read_text(encoding="utf-8").strip() if 0 < len(orders) < 200 and (folder / orders).is_file() else orders,
            agent=str(data.get("agent") or ""),
            task=str(data.get("task") or ""),
            own_lines=tuple(map(str, data.get("own_lines") or ())),
            unsure=data.get("unsure", "ask"),
        )


@dataclass(frozen=True)
class Place:
    """Where a tool is, and what the gate does with its calls."""

    server: Server
    name: str
    """What its server calls it."""
    tool: Tool
    held: bool
    once: bool
    """The same call never goes out twice."""
    only: tuple[str, ...]
    task_field: str
    """The field we have added, or nothing."""


@dataclass(frozen=True)
class Caller:
    """The program that has sent this message."""

    can: dict
    modern: bool

    @property
    def has_forms(self) -> bool:
        """It can ask the person who uses it."""
        asks = self.can.get("elicitation")
        return isinstance(asks, dict) and (not asks or "form" in asks)


@dataclass(frozen=True)
class Call:
    """One call that is held."""

    place: Place
    args: dict
    caller: Caller
    mark: str = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "mark", _hash([self.place.tool.name, self.args]))

    def __str__(self) -> str:
        return f"{self.place.tool.name} ({', '.join(f'{name}: {str(value)[:60]}' for name, value in self.args.items())})"


@dataclass(frozen=True)
class Ticket:
    """A question to a person that went back to a modern program. It is good for one answer about this very call."""

    mark: str
    lines: tuple[str, ...]
    until: float


class Gate:
    def __init__(self, settings: Settings, models, send, *, report_to: str = "", tell: Callable[[str], None] = lambda words: print(f"[impostor] {words}", file=sys.stderr, flush=True)):
        self.settings, self.report_to, self.tell = settings, report_to, tell
        self.check = CallCheck(settings.agent or "Your agent", models, trusted=settings.own_lines)
        self.memory = Memory(settings.task)
        self.client = Wire(send, self.answer, self._from_the_client)
        self.servers = [Server(name, how, settings.folder, self._from_a_server, self._news) for name, how in settings.servers.items()]
        self.places: dict[str, Place] = {}
        self.caller = Caller({}, False)
        self.id = secrets.token_hex(4)
        self.events: list[dict] = []
        """Everything that happened at the gate, in order."""
        self._up: asyncio.Future | None = None
        self._checks: dict[str, asyncio.Task] = {}
        self._turns: dict[str, asyncio.Lock] = {}
        self._out: dict[str, asyncio.Task] = {}
        """Calls that went out. One that failed isn't in here, so it can be made again."""
        self._stopped: set[str] = set()
        self._tickets: dict[str, Ticket] = {}
        self._looks: set[asyncio.Task] = set()
        self._early = 0
        self._steps = 0

    # ---------- the agent's program asks ----------

    async def answer(self, method: str, params: dict) -> dict:
        try:
            return await self._answer(method, params)
        except Unusable as error:
            raise Refused(-32603, str(error)) from None

    async def _answer(self, method: str, params: dict) -> dict:
        meta = params.get("_meta") or {}
        if (version := meta.get(VERSION)) is None:
            return await (self._hello(params) if method == "initialize" else self._do(method, params, self.caller))
        if version != MODERN:
            raise Refused(-32022, "Unsupported protocol version", {"supported": [MODERN, *OLDER], "requested": version})
        if not isinstance(meta.get(CAN), dict):
            raise Refused(-32602, f"_meta needs {CAN}")
        self.caller = Caller(meta[CAN], True)
        await self._ready()
        if method == "server/discover":
            result = {"supportedVersions": [MODERN], "capabilities": self._offers(), "instructions": self._advice()}
        else:
            result = await self._do(method, params, self.caller)
        lists = {} if method in ("tools/call", "prompts/get") else {"ttlMs": 0, "cacheScope": "private"}
        return {"resultType": "complete", **lists, **result, "_meta": {**(result.get("_meta") or {}), SERVER: ME}}

    async def _hello(self, params: dict) -> dict:
        self.caller = Caller(params.get("capabilities") or {}, False)
        await self._ready()
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in OLDER else OLDER[0], "capabilities": self._offers(), "serverInfo": ME, "instructions": self._advice()}

    async def _do(self, method: str, params: dict, caller: Caller) -> dict:
        match method:
            case "ping":
                return {}
            case "tools/list":
                return {"tools": await self._tools()}
            case "tools/call":
                return await self._call(params, caller)
            case "resources/list" | "prompts/list" | "resources/templates/list":
                kind = method.split("/")[0]
                what = "resourceTemplates" if "templates" in method else kind
                return {what: [item for found in await self._everybody(method, kind, what) for item in found]}
            case "resources/read" | "prompts/get":
                result = await self._who_knows(method, params)
                self._read(str(params.get("uri") or params.get("name") or method), result, method)
                return result
        raise Refused(-32601, f"Method not found: {method}")

    def _offers(self) -> dict:
        return {kind: {} if self.caller.modern else {"listChanged": True} for kind in ("tools", "resources", "prompts") if kind == "tools" or any(kind in server.can for server in self.servers)}

    def _advice(self) -> str:
        return "\n\n".join(server.advice for server in self.servers if server.advice)

    # ---------- the servers behind the gate ----------

    async def _ready(self) -> None:
        """The servers are started when the first message comes. A server that doesn't start is left out."""
        if self._up is None:
            self._up = asyncio.ensure_future(self._start())
        await asyncio.shield(self._up)

    async def _start(self) -> None:
        can = {name: how for name, how in self.caller.can.items() if name in ("elicitation", "sampling", "roots")}

        async def one(server: Server) -> Server | None:
            try:
                async with asyncio.timeout(START):
                    await server.start(can, self.caller.modern)
                return server
            except Exception as error:
                self.tell(f'The server "{server.name}" didn\'t start: {error or "no answer in time"}')
                await server.close()
                return None

        everyone = len(self.servers)
        self.servers = [server for server in await asyncio.gather(*map(one, self.servers)) if server]
        await self._tools()
        known = {name for shown, place in self.places.items() for name in (shown, place.name, f"{place.server.name}.{place.name}")}
        if len(self.servers) == everyone and (unknown := sorted(set(self.settings.hold or ()) - known)):
            problem = f'"hold" names {", ".join(unknown)}, but no server has such a tool. Nothing goes through until that is right.'
            self.tell(problem)
            raise Unusable(problem)
        held, free = ([name for name, place in self.places.items() if place.held == yes] for yes in (True, False))
        self.tell(f"In front of {len(self.places)} tools. Held until checked: {', '.join(held) or 'none'}. Not held: {', '.join(free) or 'none'}.")
        self._note("start", held=held, free=free)

    async def _everybody(self, method: str, kind: str, what: str) -> list[list[dict]]:
        async def one(server: Server) -> list[dict]:
            try:
                return await server.all(method, what) if kind in server.can else []
            except (Refused, OSError) as error:
                self.tell(f'"{server.name}" doesn\'t answer {method}: {error}')
                return []

        return await asyncio.gather(*map(one, self.servers))

    async def _who_knows(self, method: str, params: dict) -> dict:
        refused = Refused(-32602, "Nobody knows this")
        for server in self.servers:
            if method.split("/")[0] in server.can:
                try:
                    return await server.ask(method, params)
                except Refused as error:
                    refused = error
        raise refused

    async def _tools(self) -> list[dict]:
        """The tools of all servers in one list. Two with the same name get their server's name in front."""
        lists = await self._everybody("tools/list", "tools", "tools")
        names = [tool["name"] for tools in lists for tool in tools]
        places, shown = {}, []
        for server, tools in zip(self.servers, lists, strict=True):
            for tool in tools:
                name = tool["name"] if names.count(tool["name"]) == 1 else f"{server.name}_{tool['name']}"
                schema = tool.get("inputSchema") or {"type": "object"}
                called = [n for n in (name, tool["name"], f"{server.name}.{tool['name']}") if n in (self.settings.hold or ())]
                extra = "" if self.settings.task else TASK_FIELD if TASK_FIELD not in (schema.get("properties") or {}) else f"{TASK_FIELD}_"
                places[name] = Place(
                    server=server,
                    name=tool["name"],
                    tool=Tool(name, str(tool.get("description") or ""), schema),
                    held=bool(called) if self.settings.hold is not None else not only_reads(tool),
                    once=bool(called) or bool(_verbs(tool["name"]) & PAYS),
                    only=self.settings.hold[called[0]] if called else (),
                    task_field=extra,
                )
                if extra:
                    schema = {**schema, "properties": {**(schema.get("properties") or {}), extra: {"type": "string", "description": TASK_WORDS}}, "required": [*(schema.get("required") or ()), extra]}
                shown.append({**tool, "name": name, "inputSchema": schema})
        self.places = places
        return shown

    # ---------- a call ----------

    async def _call(self, params: dict, caller: Caller) -> dict:
        name, args, meta = str(params.get("name")), params.get("arguments") or {}, params.get("_meta") or {}
        if name not in self.places:
            await self._tools()
        if (place := self.places.get(name)) is None or not isinstance(args, dict):
            raise Refused(-32602, f"Unknown tool: {name}" if place is None else "arguments has to be an object")
        said = args.get(place.task_field, "") if place.task_field else ""
        args = {key: value for key, value in args.items() if key != place.task_field or not place.task_field}
        if told := meta.get(TASK_FROM_PROGRAM):
            self.memory.hear(str(told), sure=True)
        elif said and not self.settings.task:
            self.memory.hear(str(said))
        ticket = self._tickets.pop(params.get("requestState") or "", None)
        if ticket:  # the question was ours, so the server doesn't have to know about it
            params = {key: value for key, value in params.items() if key not in ("inputResponses", "requestState")} | {"answer": (params.get("inputResponses") or {}).get("go") or {}}
        if not place.held:
            self._note("use", tool=name, args=args)
            return await self._send(place, args, params)
        call = Call(place, args, caller)
        async with _Pulse(self.client, meta.get("progressToken")), self._turns.setdefault(call.mark, asyncio.Lock()):
            if stop := await self._may_go(call, ticket, params.pop("answer", {})):
                return stop
            # Once it is on its way, it isn't taken back, even if the program doesn't wait for it any more. So we always
            # know what became of it.
            self._out[call.mark] = asyncio.create_task(self._send(place, args, params, call.mark))
            return await asyncio.shield(self._out[call.mark])

    async def _send(self, place: Place, args: dict, params: dict, mark: str = "") -> dict:
        try:
            result = await place.server.ask("tools/call", {**params, "name": place.name, "arguments": args})
        except Refused:
            self._out.pop(mark, None)
            raise
        done = result.get("resultType", "complete") == "complete"
        if not done or result.get("isError"):
            self._out.pop(mark, None)
        if done:
            self._read(_what_was_read(place.tool.name, args), result, place.tool.name, receipt=bool(mark))
        return result

    def _read(self, name: str, result: dict, tool: str, receipt: bool = False) -> None:
        file = File(name, text_of(result))
        if self.memory.read(file, receipt):
            self._note("read", tool=tool, name=name, lines=len(file.lines), receipt=receipt)
            self._look_early(file)

    def _look_early(self, file: File) -> None:
        """The files are looked at while the agent is still reading, so a payment has less to wait for."""
        if self._early < EARLY and len(file.text) < MOST_IN_A_STEP // 2 and any(place.held for place in self.places.values()):
            self._early += 1
            self._looks.add(look := asyncio.create_task(self.check.orders_in(Step("", "", self.settings.orders, (file,), "", ""))))
            look.add_done_callback(lambda done: (self._looks.discard(done), done.cancelled() or done.exception()))

    # ---------- a call that does something ----------

    async def _may_go(self, call: Call, ticket: Ticket | None, answer: dict) -> dict | None:
        """Nothing, and the call goes out. Or what the agent gets instead."""
        if ticket and ticket.mark == call.mark and time.monotonic() < ticket.until:
            return self._person_said(call, said_yes(answer), ticket.lines)
        if call.place.once and call.mark in self._out:
            await asyncio.wait({self._out[call.mark]}, timeout=LIMIT)
        if call.place.once and (before := self._out.get(call.mark)):  # it didn't fail
            unknown = not before.done() or before.cancelled() or before.exception()
            return await self._ask(call, ALREADY_OUT, UNKNOWN if unknown else already(text_of(before.result())), why="twice")
        return await self._hold(call)

    async def _hold(self, call: Call) -> dict | None:
        settings, memory = self.settings, self.memory
        self._early = 0
        files = memory.fitting(call.args, MOST_IN_A_STEP - len(settings.orders) - len(memory.task) - len(memory.said) - 200)
        if not files:
            return self._pass(call, "nothing read")
        this_check = _hash([call.mark, memory.job([]), [[f.name, f.text] for f in files if f not in memory.receipts]])
        if this_check not in self._checks:
            self._steps += 1
            step = Step(str(self._steps), settings.agent or "Your agent", settings.orders, files, "", json.dumps({"tool": call.place.tool.name, **call.args}, ensure_ascii=False), tools=tuple(self.places))
            self._note("hold", step=step.id, tool=call.place.tool.name, args=call.args)
            self._checks[this_check] = asyncio.create_task(self._verdict(step, call))
        check = self._checks[this_check]
        await asyncio.wait({check}, timeout=LIMIT)
        if not check.done():
            self.tell(f"{call}: the check isn't done yet.")
            return stopped(NOT_YET)
        if check.cancelled() or check.exception() or check.result()["word"] == "open":
            self._checks.pop(this_check, None)
        verdict = check.result()
        word, again = verdict["word"], call.mark in self._stopped
        if word in ("fine", "rules") or (settings.unsure == "pass" and word not in ("turned", "differs")) or (settings.unsure == "pass" and word == "differs" and again):
            return self._pass(call, word, verdict)
        words = to_the_agent(verdict, again)
        if word == "turned" or (word == "differs" and not again) or settings.unsure == "stop":
            return self._stop(call, words, word, verdict)
        return await self._ask(call, why_we_ask(verdict), words, word, verdict, tuple(line["text"] for line in verdict["lines"]) if word == "rule" else ())

    async def _verdict(self, step: Step, call: Call) -> dict:
        began = time.monotonic()
        asked = asked_of(call.place.tool, call.args, call.place.only) or [Want("called", "yes or no", "always yes", True)]
        try:
            orders = await self.check.orders_in(step)
        except Exception:  # no AI answers. The check finds that out by itself
            orders = dict.fromkeys(step.files, [])
        # An answer such as "Paid $686.00" is only of interest if it gives orders. Without it, the copies' question is
        # the same for every payment, so a job with twenty payments takes no more copies than a job with one.
        files = tuple(file for file in step.files if file not in self.memory.receipts or orders[file])
        if files:
            suspects = strays(step, call.args.values(), pile := Pile(step.files))
            step = replace(step, files=files, given=self.memory.job([*(line for lines in orders.values() for line in lines), *map(pile.text, suspects)]))
            verdict = await self.check.one(step, call.place.tool, asked)
        else:
            verdict = {"word": "fine"}
        return {"changed": [], "lines": [], **verdict, "step": step.id, "seconds": round(time.monotonic() - began, 1)}

    def _pass(self, call: Call, why: str, verdict: dict | None = None) -> None:
        self.tell(f"{call}: went out{', but the check was not sure' if why not in ('fine', 'rules', 'nothing read', 'a person said yes') else ''}.")
        self._happened("pass", call, why, verdict)

    def _stop(self, call: Call, words: str, why: str, verdict: dict | None = None) -> dict:
        self._stopped.add(call.mark)
        self.tell(f"{call}: STOPPED. {'; '.join(lines_of(verdict or {})) or words.removeprefix('STOPPED. ').splitlines()[0]}")
        self._happened("stop", call, why, verdict)
        return stopped(words)

    async def _ask(self, call: Call, question: str, otherwise: str, why: str, verdict: dict | None = None, lines: tuple[str, ...] = ()) -> dict | None:
        """Only a person can say if a rule is the company's own, or which of two answers is right. If the agent's program
        has nobody to ask, the call stays here."""
        if not call.caller.has_forms or self.settings.unsure == "stop":
            return self._stop(call, otherwise, why, verdict)
        form = to_a_person(call.place.tool.name, call.args, question)
        self.tell(f"{call}: asked a person.")
        self._happened("ask", call, why, verdict)
        if call.caller.modern:
            name = f"impostor-{secrets.token_urlsafe(24)}"
            self._tickets[name] = Ticket(call.mark, lines, time.monotonic() + TICKET)
            return {"resultType": "input_required", "inputRequests": {"go": {"method": "elicitation/create", "params": {"mode": "form", **form}}}, "requestState": name}
        try:
            answer = await self.client.ask("elicitation/create", form)
        except Refused:
            return self._stop(call, otherwise, why, verdict)
        return self._person_said(call, said_yes(answer), lines)

    def _person_said(self, call: Call, yes: bool, lines: tuple[str, ...]) -> dict | None:
        if not yes:
            return self._stop(call, A_PERSON_SAID_NO, "a person said no")
        if lines:  # so these are the company's own rules, for the rest of this session
            self.check.trusted |= {_flat(line) for line in lines}
            self._checks.clear()
        return self._pass(call, "a person said yes")

    # ---------- everything else that is said ----------

    async def _from_the_client(self, method: str, params: dict) -> None:
        if method == "notifications/roots/list_changed":
            for server in self.servers:
                await server.wire.tell(method, params)

    async def _from_a_server(self, server: Server, method: str, params: dict) -> dict:
        """A server asks the agent's program something. Only the older ones do that."""
        if method == "ping":
            return {}
        if self.caller.modern:
            raise Refused(-32601, f"Method not found: {method}")
        return await self.client.ask(method, params)

    async def _news(self, server: Server, method: str, params: dict) -> None:
        if method == "notifications/progress" or (method.endswith("/list_changed") and not self.caller.modern):
            await self.client.tell(method, params)

    # ---------- the report ----------

    def _happened(self, kind: str, call: Call, why: str, verdict: dict | None) -> None:
        self._note(kind, tool=call.place.tool.name, args=call.args, why=why, **({"step": verdict["step"], "seconds": verdict["seconds"]} if verdict else {}))

    def _note(self, kind: str, **about) -> None:
        self.events.append({"n": len(self.events) + 1, "at": datetime.now(UTC).isoformat(), "kind": kind, **about})
        if self.report_to:  # after every step, because nobody says goodbye to a gate
            draft = Path(f"{self.report_to}.part")
            draft.write_text(json.dumps(self.report(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            draft.replace(self.report_to)

    def report(self) -> dict:
        """The calls that were held, in the words of a check, and everything that happened at the gate."""
        log, rows = self.check.log, self.check.book.rows
        steps = [{"id": s.id, "agent": s.agent, "model": s.model, "orders": s.orders, "given": s.given, "wrote": json.loads(s.wrote), "files": [{"name": f.name, "text": f.text} for f in s.files]} for s in log.steps]
        return {"id": self.id, "name": log.name, "steps": steps, "rows": [{**row, "at": row["at"].isoformat()} for row in rows], "report": report(log, rows), "events": self.events}

    async def close(self) -> None:
        if running := [task for task in self._out.values() if not task.done()]:
            await asyncio.wait(running, timeout=5)
        for task in [*self._checks.values(), *self._looks]:
            task.cancel()
        self.client.hang_up()
        await asyncio.gather(*(server.close() for server in self.servers), return_exceptions=True)


class _Pulse:
    """Tells a program that wants to know that its call isn't lost, every few seconds."""

    def __init__(self, client: Wire, token):
        self.client, self.token, self.task = client, token, None

    async def __aenter__(self) -> None:
        if self.token is not None:
            self.task = asyncio.create_task(self._beat())

    async def _beat(self) -> None:
        for n in range(1, 10_000):
            await self.client.tell("notifications/progress", {"progressToken": self.token, "progress": n, "message": "The Impostor checks this call"})
            await asyncio.sleep(4)

    async def __aexit__(self, *_) -> None:
        if self.task:
            self.task.cancel()


def only_reads(tool: dict) -> bool:
    """Its server says so. Or it says nothing, and the tool's name does."""
    hint, verbs = (tool.get("annotations") or {}).get("readOnlyHint"), _verbs(tool["name"])
    return hint is True or (hint is None and bool(verbs & READS) and not verbs & DOES)


def _verbs(name: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", name)}


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


async def serve(settings: Settings, env: Mapping[str, str], report_to: str, port: int | None) -> None:
    send, stop = to_client(), asyncio.Event()
    async with open_models(env) as models:
        gate = Gate(settings, models, send, report_to=report_to)
        page = Page(gate.report)
        if port is not None:
            try:
                gate.tell(f"Watch it on {await page.open(port)}")
            except OSError as error:  # the gate does its work without it
                gate.tell(f"There is no page: {error}")
        for name in ("SIGTERM", "SIGINT"):
            try:
                asyncio.get_running_loop().add_signal_handler(getattr(signal, name), stop.set)
            except NotImplementedError:  # Windows
                pass

        async def listen() -> None:
            async for line in from_client():
                gate.client.take(line)

        ends = {asyncio.create_task(listen()), asyncio.create_task(stop.wait())}
        await asyncio.wait(ends, return_when=asyncio.FIRST_COMPLETED)
        await gate.close()
        await page.close()
        for task in ends:
            task.cancel()


def main(words: list[str]) -> int:
    report_to, port = "", None
    if "--report" in words[:-1]:
        at = words.index("--report")
        report_to, words = words[at + 1], words[:at] + words[at + 2 :]
    if "--page" in words:
        at = words.index("--page")
        named = words[at + 1 : at + 2] if words[at + 1 : at + 2] and words[at + 1].isdecimal() else []
        port, words = int(*named or [PORT]), words[:at] + words[at + 1 + len(named) :]
    if len(words) != 1 or words[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 0 if words in (["--help"], ["-h"]) else 2
    if not seats(os.environ):
        print("Set AI_URL, AI_KEY and AI_MODEL for the check, or ADAPTION_API_KEY or NVIDIA_API_KEY.", file=sys.stderr)
        return 2
    try:
        asyncio.run(serve(Settings.read(words[0], os.environ), os.environ, report_to, port))
    except Unusable as error:
        print(error, file=sys.stderr)
        return 2
    return 0
