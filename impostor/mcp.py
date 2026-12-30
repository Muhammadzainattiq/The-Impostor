"""The Model Context Protocol (MCP), as far as a gate between an agent and its tools needs it.

There are two kinds of programs. The older ones say hello with "initialize" and remember each other from then on. Since
the version 2026-07-28, every request says for itself which version it is in. The gate takes both, on both of its sides.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import shutil
import sys
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

MODERN = "2026-07-28"
OLDER = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
ME = {"name": "the-impostor", "title": "The Impostor", "version": "1.0.0"}
VERSION, WHO, CAN, SERVER = (f"io.modelcontextprotocol/{name}" for name in ("protocolVersion", "clientInfo", "clientCapabilities", "serverInfo"))
LONGEST = 1 << 26  # bytes in one message


class Refused(Exception):
    """The other side answered with an error, or we do."""

    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.error = {"code": code, "message": message, **({} if data is None else {"data": data})}


class Gone(ConnectionError):
    """The other side isn't there any more."""


class Wire:
    """A line between two programs. Both can ask, both can answer, and any number of questions can be open."""

    def __init__(self, send: Callable[[dict], Awaitable[None]], answer: Callable[[str, dict], Awaitable[dict]], notice: Callable[[str, dict], Awaitable[None]]):
        self._send, self._answer, self._notice = send, answer, notice
        self._numbers = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}
        self._doing: dict[str | int, asyncio.Task] = {}
        self._notices: set[asyncio.Task] = set()

    async def ask(self, method: str, params: dict | None = None) -> dict:
        number, answer = next(self._numbers), asyncio.get_running_loop().create_future()
        self._waiting[number] = answer
        try:
            await self._send({"jsonrpc": "2.0", "id": number, "method": method, **({} if params is None else {"params": params})})
            return await answer
        except asyncio.CancelledError:
            if method != "initialize":
                await self.tell("notifications/cancelled", {"requestId": number})
            raise
        finally:
            self._waiting.pop(number, None)

    async def tell(self, method: str, params: dict | None = None) -> None:
        try:
            await self._send({"jsonrpc": "2.0", "method": method, **({} if params is None else {"params": params})})
        except (OSError, httpx.HTTPError, Refused):
            log.debug("nobody heard %s", method)

    def take(self, line: bytes | str) -> None:
        """One message from the other side. A question is worked on in the background, so the next message isn't held up."""
        try:
            said = json.loads(line)
        except ValueError:
            return log.warning("not a message: %r", line[:120])
        for message in said if isinstance(said, list) else [said]:
            if not isinstance(message, dict):
                continue
            number, method, params = message.get("id"), message.get("method"), message.get("params") or {}
            if method and number is not None:
                self._doing[number] = task = asyncio.create_task(self._work(number, method, params))
                task.add_done_callback(lambda _, number=number: self._doing.pop(number, None))
            elif method == "notifications/cancelled":
                if task := self._doing.get(params.get("requestId")):
                    task.cancel()
            elif method:
                task = asyncio.create_task(self._notice(method, params))
                self._notices.add(task)
                task.add_done_callback(self._notices.discard)
            elif (answer := self._waiting.get(number)) and not answer.done():
                if error := message.get("error"):
                    answer.set_exception(Refused(error.get("code", 0), str(error.get("message", "")), error.get("data")))
                else:
                    answer.set_result(message.get("result") or {})

    async def _work(self, number: str | int, method: str, params: dict) -> None:
        try:
            said = {"result": await self._answer(method, params)}
        except Refused as refused:
            said = {"error": refused.error}
        except (OSError, httpx.HTTPError) as error:
            said = {"error": {"code": -32603, "message": str(error) or type(error).__name__}}
        except Exception:
            log.exception("%s broke", method)
            said = {"error": {"code": -32603, "message": "Something broke in The Impostor, so this didn't happen."}}
        try:
            await self._send({"jsonrpc": "2.0", "id": number, **said})
        except (OSError, httpx.HTTPError, Refused):
            log.debug("nobody waits for the answer to %s", method)

    def hang_up(self) -> None:
        for answer in self._waiting.values():
            if not answer.done():
                answer.set_exception(Gone("The other side has ended."))
        for task in [*self._doing.values(), *self._notices]:
            task.cancel()


# ---------- our own side: the client that has started us ----------


async def from_client() -> AsyncIterator[bytes]:
    """The lines on our standard input, until the client goes away. A thread reads them, because that works on every system."""
    loop, lines = asyncio.get_running_loop(), asyncio.Queue()

    def read() -> None:
        rest = b""
        while part := os.read(0, 1 << 16):
            *whole, rest = (rest + part).split(b"\n") if b"\n" in part else (rest + part,)
            for line in whole:
                loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, None)

    threading.Thread(target=read, daemon=True).start()
    while (line := await lines.get()) is not None:
        if line.strip():
            yield line


def to_client() -> Callable[[dict], Awaitable[None]]:
    """Writes to our standard output. From now on nothing else may: a stray word there would break the line."""
    out, sys.stdout = sys.stdout.buffer, sys.stderr

    async def send(message: dict) -> None:
        out.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        out.flush()

    return send


# ---------- the other side: the servers behind us ----------


class Program:
    """A server that runs as a program on this computer."""

    def __init__(self, how: dict, folder: Path):
        self.how, self.folder = how, folder
        self.closed = False
        self.starting: asyncio.Future[asyncio.subprocess.Process] | None = None
        self.child: asyncio.subprocess.Process | None = None
        self.hearing: asyncio.Task | None = None

    async def open(self, wire: Wire) -> None:
        env = {**os.environ, **{name: str(value) for name, value in (self.how.get("env") or {}).items()}}
        program = shutil.which(self.how["command"], path=env.get("PATH"))
        if not program:
            raise Gone(f"there is no command {self.how['command']} here")
        if self.closed:
            raise Gone("it isn't needed any more")
        folder = self.folder / self.how.get("cwd", "")
        self.starting = asyncio.ensure_future(asyncio.create_subprocess_exec(program, *map(str, self.how.get("args") or ()), env=env, cwd=folder, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=LONGEST))
        self.child = await asyncio.shield(self.starting)
        self.hearing = asyncio.create_task(self._hear(wire))

    async def _hear(self, wire: Wire) -> None:
        try:
            while line := await self.child.stdout.readline():
                if line.strip():
                    wire.take(line)
        finally:
            wire.hang_up()

    async def send(self, message: dict) -> None:
        if self.child.returncode is not None:
            raise Gone("it has ended")
        self.child.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        await self.child.stdin.drain()

    async def close(self) -> None:
        """First the polite way: a server ends when nobody can write to it any more. One that is just starting has to be
        up before that, because Python waits for ever if it's told to stop in the middle of a start."""
        self.closed = True
        if self.starting is None:
            return
        try:
            self.child = await self.starting
        except OSError:
            return
        self.child.stdin.close()
        for end in (self.child.terminate, self.child.kill, None):
            try:
                await asyncio.wait_for(self.child.wait(), 2)
                break
            except TimeoutError:
                if end:
                    end()
        if self.hearing:
            self.hearing.cancel()


class Address:
    """A server on the web. Every message is a request of its own, and a whole stream of messages can come back."""

    def __init__(self, how: dict):
        self.url, self.client = how["url"], httpx.AsyncClient(headers={name: str(value) for name, value in (how.get("headers") or {}).items()}, timeout=httpx.Timeout(300, connect=10), follow_redirects=True)
        self.known: dict[str, str] = {}
        """What has to be on every request once the server has said hello."""

    async def open(self, wire: Wire) -> None:
        self.wire = wire

    async def send(self, message: dict) -> None:
        params = message.get("params") or {}
        head = {"Accept": "application/json, text/event-stream", **self.known}
        if version := (params.get("_meta") or {}).get(VERSION):
            named = str(params.get("name") or params.get("uri") or "")
            head |= {"MCP-Protocol-Version": version, "Mcp-Method": message["method"], **({"Mcp-Name": named} if named.isascii() and named else {})}
        async with self.client.stream("POST", self.url, json=message, headers=head) as answer:
            if session := answer.headers.get("mcp-session-id"):
                self.known["Mcp-Session-Id"] = session
            if "text/event-stream" in answer.headers.get("content-type", "") and answer.is_success:
                data = []
                async for line in answer.aiter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].removeprefix(" "))
                    elif not line and data:
                        self.wire.take("\n".join(data))
                        data = []
                return
            text = (await answer.aread()).decode(errors="replace")
        try:
            said = json.loads(text) if text.strip() else None
        except ValueError:
            said = None
        if not answer.is_success and not (isinstance(said, dict) and "error" in said and "jsonrpc" in said):
            raise Gone(f"{self.url} answered with {answer.status_code}")
        if isinstance(said, dict) and "error" in said and said.get("id") is None:
            said["id"] = message.get("id")
        if said:
            self.wire.take(json.dumps(said))

    async def close(self) -> None:
        await self.client.aclose()


class Server:
    """One of the company's MCP servers. We are its client."""

    def __init__(self, name: str, how: dict, folder: Path, answer: Callable[[Server, str, dict], Awaitable[dict]], notice: Callable[[Server, str, dict], Awaitable[None]]):
        self.name = name
        self.way = Address(how) if how.get("url") else Program(how, folder)
        self.wire = Wire(self.way.send, lambda method, params: answer(self, method, params), lambda method, params: notice(self, method, params))
        self.modern = False
        self.can: dict = {}
        """What it offers: tools, resources, prompts."""
        self.advice = ""

    async def start(self, client_can: dict, modern_client: bool) -> None:
        """Say hello the old way first. A server that only knows the new one says so, and then it's asked again."""
        await self.way.open(self.wire)
        try:
            hello = await self.wire.ask("initialize", {"protocolVersion": OLDER[0], "capabilities": {} if modern_client else client_can, "clientInfo": ME})
            if isinstance(self.way, Address):
                self.way.known["MCP-Protocol-Version"] = str(hello.get("protocolVersion", OLDER[0]))
            await self.wire.tell("notifications/initialized")
        except Refused:
            self.modern = True
            hello = await self.ask("server/discover", {})
        self.can, self.advice = hello.get("capabilities") or {}, str(hello.get("instructions") or "")

    async def ask(self, method: str, params: dict) -> dict:
        """A question in the words of its own time. What the client can do is only passed on if both are modern."""
        meta = params.get("_meta") or {}
        own = {name: value for name, value in meta.items() if not name.startswith("io.modelcontextprotocol/")}
        if self.modern:
            own = {VERSION: MODERN, WHO: ME, CAN: meta.get(CAN) or {}, **own}
        params = {name: value for name, value in params.items() if name != "_meta"}
        return await self.wire.ask(method, {**params, **({"_meta": own} if own else {})})

    async def all(self, method: str, what: str) -> list[dict]:
        """Every page of a list."""
        found, cursor = [], None
        while True:
            page = await self.ask(method, {"cursor": cursor} if cursor else {})
            found += page.get(what) or []
            if not (cursor := page.get("nextCursor")) or len(found) > 5000:
                return found

    async def close(self) -> None:
        await self.way.close()
        self.wire.hang_up()
