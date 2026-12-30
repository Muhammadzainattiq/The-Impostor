"""The gate's own page, for whoever runs it: http://127.0.0.1:4343 and nowhere else.

It is a window and not a door. It shows what the gate has written down, and there is nothing on it that could let a call
out. Other computers can't reach it, and a website that is open in the same browser can't read it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

FILES = Path(__file__).parent.parent / "web"
KINDS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
PORT = 4343
TRIES = 10
"""Every agent has a gate of its own. The second one's page is on the next number, and so on."""


class Page:
    def __init__(self, report: Callable[[], dict]):
        self.report = report
        self.files = {f"/{path.relative_to(FILES).as_posix()}": path for path in FILES.rglob("*") if path.suffix in KINDS}
        self.hosts: set[str] = set()
        self._server: asyncio.Server | None = None

    async def open(self, port: int = PORT) -> str:
        """Its address."""
        if "/gate.html" not in self.files:
            raise OSError("the page's files aren't in this installation")
        for number in range(port, port + TRIES):
            try:
                self._server = await asyncio.start_server(self._visitor, "127.0.0.1", number)
                break
            except OSError as error:
                refused = error
        else:
            raise refused
        number = self._server.sockets[0].getsockname()[1]
        self.hosts = {f"{name}:{number}" for name in ("127.0.0.1", "localhost")}
        return f"http://127.0.0.1:{number}"

    async def close(self) -> None:
        if self._server:
            self._server.close()

    async def _visitor(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(10):
                line, *headers = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
                code, kind, body = self._answer(line, dict(h.lower().split(": ", 1) for h in headers if ": " in h))
                head = [f"HTTP/1.1 {code}", f"Content-Type: {kind}", f"Content-Length: {len(body)}", "Cache-Control: no-store", "X-Content-Type-Options: nosniff", "Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'", "Connection: close"]
                writer.write("\r\n".join([*head, "", ""]).encode() + body)
                await writer.drain()
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()

    def _answer(self, line: str, headers: dict[str, str]) -> tuple[str, str, bytes]:
        method, address, _ = line.split(" ", 2)
        plain = "text/plain; charset=utf-8"
        if headers.get("host") not in self.hosts:  # a website that has pointed its own name at this computer
            return "403 Forbidden", plain, b"This page is only for the computer it runs on."
        if method != "GET":
            return "405 Method Not Allowed", plain, b"This page only shows things."
        url = urlsplit(address)
        if url.path == "/now":
            now = self.report()
            sum_ = len(now["events"]) + len(now["rows"])
            if parse_qs(url.query).get("after") == [str(sum_)]:
                return "204 No Content", plain, b""
            return "200 OK", "application/json", json.dumps(now, ensure_ascii=False).encode()
        path = self.files.get("/gate.html" if url.path == "/" else url.path)
        if path is None:
            return "404 Not Found", plain, b"There is nothing here."
        body = path.read_bytes()
        return "200 OK", KINDS[path.suffix], body.replace(b"<body ", b"<body data-live ", 1) if path.suffix == ".html" else body
