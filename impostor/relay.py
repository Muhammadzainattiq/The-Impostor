"""Hears what a program says to its AI, on this computer only.

Every AI library takes the address of its AI from an environment variable. We put our own address there, hand each call
on to the real one, and hand the answer back as it comes in, word by word if it is streamed. What was said stays in
memory. Keys are handed on too, and never written down.

It understands the three formats that nearly all programs use: OpenAI's chats and responses, and Anthropic's messages.
Everything else, such as embeddings, goes through unheard.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

SERVICES = {
    # the variables that libraries read, and the address they use if there is none
    "openai": (("OPENAI_BASE_URL", "OPENAI_API_BASE"), "https://api.openai.com/v1"),
    "anthropic": (("ANTHROPIC_BASE_URL",), "https://api.anthropic.com"),
}
HEARD = {"/chat/completions": "chat", "/responses": "responses", "/messages": "messages"}
ONE_HOP = {"host", "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade", "accept-encoding"}
"""Headers that are only meant for the next computer."""
WHO_ASKS = ("authorization", "api-key", "openai-organization", "openai-project", "x-api-key", "anthropic-version")


@dataclass(frozen=True)
class Call:
    """One call that the program made, and the answer it got."""

    kind: str
    address: str
    """The real address of its AI."""
    headers: dict
    """Who asked. Only used to ask the same AI again, never shown or saved."""
    request: dict
    response: dict


class Relay:
    def __init__(self, env: Mapping[str, str]):
        self.real = {name: next(filter(None, map(env.get, variables)), usual).rstrip("/") for name, (variables, usual) in SERVICES.items()}
        self.calls: list[Call] = []
        """In the order in which the answers were finished. So whatever a step was built on stands before it."""
        self.last = time.monotonic()
        self.open = 0
        """Calls that are being answered right now."""
        self._said_before: dict[str, list] = {}
        self._lock = threading.Lock()
        self.out = httpx.Client(timeout=None, limits=httpx.Limits(max_connections=None))
        self.server = _Server(("127.0.0.1", 0), _Door)
        self.server.relay = self

    def __enter__(self) -> Relay:
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.out.close()

    def environment(self, env: Mapping[str, str]) -> dict[str, str]:
        """What the program has to be started with."""
        here = f"http://127.0.0.1:{self.server.server_port}"
        ours = {variable: f"{here}/{name}" for name, (variables, _) in SERVICES.items() for variable in variables}
        for name in ("NO_PROXY", "no_proxy"):  # a company's own proxy must not look for us on the internet
            ours[name] = ",".join(filter(None, (env.get(name), "127.0.0.1")))
        return ours

    def where(self, path: str) -> tuple[str, str] | None:
        """The real address for a path at our door, and the format that is spoken there."""
        name, _, rest = path.lstrip("/").partition("/")
        if name not in self.real:
            return None
        base = self.real[name]
        if name == "anthropic" and base == SERVICES[name][1] and not rest.startswith("v1/"):
            base += "/v1"  # some libraries expect it to be part of the address
        return f"{base}/{rest}", next((kind for end, kind in HEARD.items() if rest.partition("?")[0].endswith(end.lstrip("/"))), "")

    def busy(self, more: int) -> None:
        with self._lock:
            self.open += more
            self.last = time.monotonic()

    def hear(self, kind: str, address: str, headers: Mapping[str, str], asked: bytes, answer: bytes) -> None:
        """Remember a finished call. If we don't understand it, the program still got its answer."""
        with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError, IndexError):
            request, text = json.loads(asked), answer.decode("utf-8")
            response = ASSEMBLE[kind](list(_events(text))) if request.get("stream") else json.loads(text)
            if kind == "responses":
                request = self._with_what_was_said_before(request, response)
            who = {name: headers[name] for name in WHO_ASKS if name in headers}
            with self._lock:
                self.calls.append(Call(kind, address, who, request, response))

    def _with_what_was_said_before(self, request: dict, response: dict) -> dict:
        """A program can send only what is new, and the number of the answer before. We put the whole talk together."""
        new = request.get("input")
        talk = [*self._said_before.get(request.get("previous_response_id"), []), *([{"role": "user", "content": new}] if isinstance(new, str) else new or [])]
        self._said_before[response.get("id")] = [*talk, *response.get("output", [])]
        return {**request, "input": talk}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256
    relay: Relay

    def handle_error(self, *_) -> None:
        pass  # the program hung up


class _Door(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    server: _Server

    def log_message(self, *_) -> None:
        pass

    def _hand_on(self) -> None:
        relay, body = self.server.relay, self._body()
        if not (place := relay.where(self.path)):
            return self._say(404, "This address only hands on calls to an AI.")
        address, kind = place
        relay.busy(+1)
        try:
            headers = [(k, v) for k, v in self.headers.items() if k.lower() not in ONE_HOP | {"content-length"}]
            with relay.out.stream(self.command, address, headers=[*headers, ("accept-encoding", "identity")], content=body) as answer:
                said = self._hand_back(answer)
            if kind and self.command == "POST" and answer.is_success:
                read = httpx.Response(200, headers={"content-encoding": answer.headers.get("content-encoding", "")}, content=said).content
                relay.hear(kind, address.rpartition(next(end for end, k in HEARD.items() if k == kind))[0], {k.lower(): v for k, v in headers}, body, read)
        except httpx.HTTPError as error:
            self.close_connection = True
            self._say(502, f"The AI at {httpx.URL(address).host} can't be reached: {error}")
        finally:
            relay.busy(-1)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _hand_on

    def _body(self) -> bytes:
        if "chunked" not in self.headers.get("transfer-encoding", "").lower():
            return self.rfile.read(int(self.headers.get("content-length") or 0))
        parts = []
        while size := int(self.rfile.readline().partition(b";")[0], 16):
            parts.append(self.rfile.read(size))
            self.rfile.readline()
        while self.rfile.readline().strip():
            pass
        return b"".join(parts)

    def _hand_back(self, answer: httpx.Response) -> bytes:
        """Every piece goes on at once, as it came. Gives back all of it."""
        self.send_response_only(answer.status_code, answer.reason_phrase)
        for name, value in answer.headers.multi_items():
            if name.lower() not in ONE_HOP:
                self.send_header(name, value)
        empty = self.command == "HEAD" or answer.status_code in (204, 304)
        chunked = not empty and "content-length" not in answer.headers
        if chunked:
            self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        said = bytearray()
        for piece in () if empty else answer.iter_raw():
            if piece:
                said += piece
                self.wfile.write(b"%x\r\n%b\r\n" % (len(piece), piece) if chunked else piece)
        if chunked:
            self.wfile.write(b"0\r\n\r\n")
        return bytes(said)

    def _say(self, status: int, words: str) -> None:
        text = json.dumps({"error": {"message": words, "type": "relay"}}).encode()
        self.send_response_only(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)


# ---------- a streamed answer, put together again ----------


def _events(text: str) -> Iterator[dict]:
    for line in text.splitlines():
        if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
            yield json.loads(line[5:])


def _chat(events: list[dict]) -> dict:
    text, calls = [], {}
    for delta in (choice.get("delta") or {} for event in events for choice in event.get("choices") or [] if not choice.get("index")):
        text.append(delta.get("content") or "")
        for part in delta.get("tool_calls") or []:
            call = calls.setdefault(part.get("index", 0), {"id": part.get("id"), "function": {"name": "", "arguments": ""}})
            for key, value in (part.get("function") or {}).items():
                call["function"][key] = call["function"].get(key, "") + (value or "")
    return {"choices": [{"message": {"role": "assistant", "content": "".join(text), "tool_calls": [calls[n] for n in sorted(calls)]}}]}


def _responses(events: list[dict]) -> dict:
    return next(event["response"] for event in reversed(events) if event.get("type") in ("response.completed", "response.incomplete"))


def _anthropic(events: list[dict]) -> dict:
    blocks, pieces = {}, {}
    for event in events:
        match event.get("type"):
            case "content_block_start":
                blocks[event["index"]] = dict(event["content_block"])
            case "content_block_delta":
                delta = event["delta"]
                pieces.setdefault(event["index"], []).append(delta.get("text") or delta.get("partial_json") or "")
    for n, block in blocks.items():
        said = "".join(pieces.get(n, ()))
        if block["type"] == "text":
            block["text"] = block.get("text", "") + said
        elif said and "input" in block:
            block["input"] = json.loads(said)
    return {"role": "assistant", "content": [blocks[n] for n in sorted(blocks)]}


ASSEMBLE = {"chat": _chat, "responses": _responses, "messages": _anthropic}
