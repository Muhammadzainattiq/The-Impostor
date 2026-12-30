"""Calls to the AI models, wherever they run.

An AI model has a seat on every service that hosts it. The same model on two services is still the same
model, and it takes twice as many calls. hosts.py lists the services and the seats.

Free models are slow, busy or gone without warning. So there is a chain of backups, and every answer's
form is checked. If an answer takes longer than usual, the next seat is asked as well, and the first
answer counts. A seat that fails rests for a while, so a dead one costs one wait and not one per call.
A busy one is different: it turns a call away at once, and a little later the next one gets through. So
most callers go straight to the quickest backup. A patient caller needs this very model: it tries every
seat of that model, waits for it, and sends a call that hangs a second time. If the model still doesn't
answer, any other will do.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Generic, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

Form = TypeVar("Form", bound=BaseModel)
Trouble = Callable[[str, str], Awaitable[None]]


class NoModelAnswered(RuntimeError):
    """Every model in the chain failed."""


@dataclass
class Reply(Generic[Form]):
    form: Form
    model: str
    seconds: float
    tokens: int
    host: str = ""


@dataclass(eq=False)
class Host:
    """A service that runs AI models: how to reach it, and how many calls a minute it takes."""

    client: httpx.AsyncClient
    name: str = ""
    per_minute: int = 36
    shared: bool = False
    """The limit counts for all its models together, and not for each one."""
    no_thinking: dict = field(default_factory=lambda: {"chat_template_kwargs": {"enable_thinking": False}})
    """How this service is told to answer at once, without thinking aloud first."""


@dataclass(frozen=True)
class Seat:
    """One AI model on one host."""

    host: Host
    name: str
    """What this host calls the model."""

    @property
    def model(self) -> str:
        """The model itself, by the same name on every host."""
        return self.name.split("/")[-1]

    @property
    def id(self) -> str:
        return f"{self.model} on {self.host.name}" if self.host.name else self.name


@dataclass
class _Health:
    rest_until: float = 0.0
    """Silent or broken until then."""
    busy_until: float = 0.0
    """It turned us away. Ask it again then."""
    turned_away: int = 0
    failures: int = 0
    usual: float = 0.0
    """How many seconds its answers take, learned from the last few."""

    @property
    def silent(self) -> bool:
        """It has been asked and has only failed so far."""
        return self.failures > 0 and not self.usual


@dataclass
class Pace:
    """At most `limit` calls in any minute, in the order they were asked for."""

    limit: int
    window: float = 60.0
    sent: deque = field(default_factory=deque)
    """When each call went out, or when it will."""

    def wait(self) -> float:
        """Seconds until there is room for one more call."""
        now = time.monotonic()
        while self.sent and now - self.sent[0] >= self.window:
            self.sent.popleft()
        return max(0.0, self.sent[-self.limit] + self.window - now) if len(self.sent) >= self.limit else 0.0

    def book(self) -> float:
        """Take the next free place, and say when it is. Done at once, so two callers never count on the same place."""
        at = time.monotonic() + self.wait()
        self.sent.append(at)
        return at

    async def turn(self, at: float | None = None) -> None:
        """Wait for the place that was booked, or for the next free one."""
        at = self.book() if at is None else at
        if (wait := at - time.monotonic()) > 0:
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                self.sent.remove(at)
                raise

    def room(self) -> bool:
        """Is there enough left of this minute for calls that only save time?"""
        since = time.monotonic() - self.window
        return sum(at > since for at in self.sent) < 0.8 * self.limit


class Models:
    def __init__(
        self,
        seats: Sequence[Seat],
        *,
        timeout: float = 20.0,
        slow: float = 8.0,
        late: float = 4.0,
        busy_wait: float = 1.5,
        patience: float = 20.0,
        rest: float = 10.0,
        room_to_think: int = 1,
    ):
        self.seats = {seat.id: seat for seat in seats}
        self.chain = tuple(self.seats)
        """The seats by name, from the best to the weakest."""
        self.best = seats[0].model
        self.names = {seat.model for seat in seats}
        shared = {seat.host: Pace(seat.host.per_minute) for seat in seats if seat.host.shared}
        self.pace = {name: shared.get(seat.host) or Pace(seat.host.per_minute) for name, seat in self.seats.items()}
        self.working = dict.fromkeys(self.chain, 0)
        """How many calls each one is working on right now."""
        self.timeout = timeout
        self.slow = slow
        self.late = late
        self.busy_wait = busy_wait
        self.patience = patience
        self.rest = rest
        self.health = {name: _Health() for name in self.chain}
        self.room_to_think = room_to_think
        """A model that thinks before it answers may write so many times more."""
        self.room = dict.fromkeys(self.chain, 1)
        self.refused: dict[str, set[str]] = {name: set() for name in self.chain}
        """Settings that a service doesn't take. Each one is refused once, and then left out."""
        self.calls = 0
        self.sent_to: Counter[str] = Counter()
        self.busy = 0
        self.twice = 0

    def order(self, prefer: str | None = None, avoid: str | None = None, patient: bool = False) -> list[str]:
        """Working seats first, then the resting ones, soonest back first. The chain goes from the best model to the
        weakest. A patient caller keeps to that order. The others ask the best model, then the quickest seat, then the
        weakest, and last one that has only failed so far, or that somebody else is trying for the first time.
        `prefer` is a model: its seats go to the front even if they rest. `avoid` is only asked if no other works."""
        now = time.monotonic()
        back = {n: max(h.rest_until, 0 if patient else h.busy_until, now + full if (full := self.pace[n].wait()) > 0.5 else 0) for n, h in self.health.items()}
        awake = [n for n in self.chain if back[n] <= now]
        if not patient:
            unsure = {n: h.silent or (self.working[n] > 0 and not h.usual) for n, h in self.health.items()}
            awake.sort(key=lambda n: (self.seats[n].model != self.best, unsure[n], n == self.chain[-1], self.health[n].usual))
        awake.sort(key=lambda n: self.seats[n].model == avoid)
        resting = sorted((n for n in self.chain if back[n] > now), key=back.get)
        return sorted(awake + resting, key=lambda n: self.seats[n].model != prefer)

    async def ask(
        self,
        messages: list[dict],
        form: type[Form],
        *,
        prefer: str | None = None,
        avoid: str | None = None,
        patient: bool = False,
        trouble: Trouble | None = None,
        max_tokens: int = 900,
    ) -> Reply[Form]:
        """Ask until one model gives an answer in the right form. A patient caller waits for the model it prefers. If the
        whole chain fails, go through it once more and wait for every model: a short overload shouldn't end a round."""
        every = set(self.chain)
        for worth_waiting in (self._seats_of(prefer) or every if patient else set(), every):
            if reply := await self._first_answer(messages, form, prefer, avoid, worth_waiting, trouble, max_tokens):
                return reply
        raise NoModelAnswered(f"none of {len(self.chain)} models answered")

    def _seats_of(self, model: str | None) -> set[str]:
        return {name for name, seat in self.seats.items() if seat.model == model}

    async def _first_answer(
        self, messages: list[dict], form: type[Form], prefer: str | None, avoid: str | None, worth_waiting: set[str], trouble: Trouble | None, max_tokens: int
    ) -> Reply[Form] | None:
        """One seat after the other, and the next one as soon as one fails. If an answer is late, a caller in a hurry
        doesn't wait for that: it asks the next seat as well, and the first answer counts. A patient caller only does
        that if the same model sits there too, and it doesn't wait for one seat while another of that model is free."""
        asking: dict[str, asyncio.Task] = {}
        tried: set[str] = set()

        def left() -> list[str]:
            """Looked up again each time: meanwhile, another agent may have found out that a model is down."""
            return [name for name in self.order(prefer, avoid, bool(worth_waiting - tried)) if name not in tried]

        try:
            while left() or asking:
                if names := left():
                    name = names[0]
                    tried.add(name)
                    asking[name] = self._start(name, messages, form, max_tokens, name in worth_waiting and self._seats_of(self.seats[name].model) <= tried)
                names = left()
                model = self.seats[names[0]].model if names else None
                may_ask = not worth_waiting & asking.keys() or model == self.seats[name].model
                side_by_side = names and may_ask and model != avoid and self.pace[names[0]].room()
                late = max(self.late, 1.5 * min(self.health[name].usual, 10)) * _longer(max_tokens)
                await asyncio.wait(asking.values(), timeout=late if side_by_side else None, return_when=asyncio.FIRST_COMPLETED)
                overtaken = []
                for name, task in list(asking.items()):
                    if not task.done():
                        overtaken.append(name)
                        continue
                    del asking[name]
                    if error := task.exception():
                        await self._gave_up(name, error, trouble)
                        continue
                    for other in overtaken:
                        await self._gave_up(other, httpx.ReadTimeout("another model was quicker"), trouble)
                    self._worked(name, task.result().seconds / _longer(max_tokens))
                    return task.result()
        finally:
            for task in asking.values():
                task.cancel()
            await asyncio.gather(*asking.values(), return_exceptions=True)
        return None

    def _start(self, name: str, *how) -> asyncio.Task:
        def done(_) -> None:
            self.working[name] -= 1

        self.working[name] += 1
        task = asyncio.create_task(self._ask_one(name, self.pace[name].book(), *how))
        task.add_done_callback(done)
        return task

    async def _gave_up(self, name: str, error: BaseException, trouble: Trouble | None) -> None:
        if not isinstance(error, (httpx.HTTPError, ValidationError, KeyError, ValueError)):
            raise error
        self._failed(name, error)
        if trouble:
            await trouble(name, _in_words(error))

    async def _ask_one(self, name: str, turn: float | None, messages: list[dict], form: type[Form], max_tokens: int, patient: bool) -> Reply[Form]:
        asked, wrong_form, patience, seat = list(messages), 0, self.patience if patient else 0, self.seats[name]
        while True:
            length = max_tokens * self.room[name]
            response, seconds = await self._send_in_time(
                name,
                turn,
                _longer(max_tokens),
                patient,
                body := _without(self.refused[name], {
                    "model": seat.name,
                    "messages": asked,
                    "max_tokens": length,
                    "temperature": 0.2,
                    **seat.host.no_thinking,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": form.__name__, "schema": form.model_json_schema(), "strict": True},
                    },
                }),
            )
            turn = None
            if response.status_code == 400 and (setting := _refused(response, body)) and setting not in self.refused[name]:
                self.refused[name].add(setting)
                continue
            if response.status_code == 429:
                self.busy += 1
                wait = self._turned_away(name, response.headers.get("retry-after", ""))
                if wait < patience:
                    patience -= wait
                    await asyncio.sleep(wait)
                    continue
            response.raise_for_status()
            body = response.json()
            choice = body["choices"][0]
            text = choice["message"].get("content") or ""
            if self.room[name] < self.room_to_think and _thinks(choice):
                self.room[name] = self.room_to_think
                if choice.get("finish_reason") == "length":
                    continue
            try:
                parsed = form.model_validate_json(_bare(text))
            except ValidationError as error:
                if wrong_form:
                    raise
                wrong_form += 1
                problem = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'answer'}: {e['msg']}" for e in error.errors()[:3])
                asked = [
                    *messages,
                    {"role": "assistant", "content": text or "(empty)"},
                    {"role": "user", "content": f"That was not in the right form ({problem}). Answer again."},
                ]
                continue
            tokens = (body.get("usage") or {}).get("total_tokens", 0)
            return Reply(parsed, seat.model, seconds, tokens, seat.host.name)

    async def _send_in_time(self, name: str, turn: float | None, longer: float, patient: bool, body: dict) -> tuple[httpx.Response, float]:
        """Most answers take 2 to 5 seconds, but now and then a request hangs. A patient caller then sends the same
        request once more, and the first answer wins. Both share one deadline, so a model that is down costs one
        wait and not two. Everybody else gives up at that point and asks the next model, and nobody waits longer
        for a model that has only failed so far. A longer answer gets more time, and so does a model that is slow today."""
        health = self.health[name]
        usual, patient = min(health.usual, 15), patient and not health.silent
        slow = max(self.slow, 2 * usual) * longer
        timeout = max(self.timeout, 3 * usual) * longer if patient else slow
        pace = self.pace[name]
        await pace.turn(turn)
        began, tasks = time.monotonic(), {asyncio.create_task(self._send(name, body))}
        error: BaseException | None = None
        try:
            async with asyncio.timeout(timeout):
                done, tasks = await asyncio.wait(tasks, timeout=slow if patient else None)
                if not done:
                    self.twice += 1
                    await pace.turn()
                    tasks = {*tasks, asyncio.create_task(self._send(name, body))}
                while True:
                    for task in done:
                        if (error := task.exception()) is None:
                            return task.result(), time.monotonic() - began
                    if not tasks:
                        raise error
                    done, tasks = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except TimeoutError:
            raise httpx.ReadTimeout("no answer in time") from None
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _send(self, name: str, body: dict) -> httpx.Response:
        self.calls += 1
        self.sent_to[name] += 1
        return await self.seats[name].host.client.post("/chat/completions", json=body, timeout=httpx.Timeout(None, connect=10))

    def _worked(self, name: str, seconds: float) -> None:
        usual = self.health[name].usual
        self.health[name] = _Health(usual=0.7 * usual + 0.3 * seconds if usual else seconds)

    def _turned_away(self, name: str, come_back: str = "") -> float:
        """How long a patient caller waits before it asks a busy model again. The others leave it alone for longer
        each time in a row: a refused call also counts for the pace, and too many of them slow down the whole round.
        A host can say itself when to come back. If its limit is shared, all of its seats are busy until then."""
        health, host = self.health[name], self.seats[name].host
        wait = self.busy_wait * 2**health.turned_away
        health.turned_away += 1
        told = min(float(come_back), 60) if come_back.isdigit() else 0
        for other, seat in self.seats.items():
            if other == name or (host.shared and seat.host is host):
                self.health[other].busy_until = time.monotonic() + (told or min(wait, 20))
        return told or min(wait, 4)

    def _failed(self, name: str, error: Exception) -> None:
        health = self.health[name]
        if _is_busy(error):
            return
        health.failures += 1
        health.rest_until = time.monotonic() + min(self.rest * 2 ** (health.failures - 1), 600)


def _thinks(choice: dict) -> bool:
    """Did it think before it answered? If a service doesn't show that, an answer without a word that was too long says so."""
    said = choice["message"]
    text = (said.get("content") or "").strip()
    return bool(said.get("reasoning_content") or said.get("reasoning") or text.startswith("<think>") or (not text and choice.get("finish_reason") == "length"))


def _bare(text: str) -> str:
    """The answer alone. Some services leave the thoughts of the model in front of it, or a fence around it."""
    text = re.sub(r"^\s*<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return re.sub(r"^```\w*\s*(.*?)\s*```$", r"\1", text, flags=re.DOTALL)


def _refused(response: httpx.Response, body: dict) -> str | None:
    """The setting that this service doesn't take, if that is what it complains about."""
    try:
        error = response.json()["error"]
        told = f"{error.get('param') or ''} {error.get('message') or ''}"
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if "schema" in told or "response_format" in told:
        return "response_format"
    return next((name for name in body if name not in ("model", "messages") and re.search(rf"(?<!\w){name}(?!\w)", told)), None)


def _without(refused: set[str], body: dict) -> dict:
    """The same call without what this service has refused. Newer models of OpenAI have another name for the longest
    answer, and need room to think. Some services don't take the longest length of a text in a form."""
    body = {name: value for name, value in body.items() if name not in refused or name == "response_format"}
    if "max_tokens" in refused and "max_completion_tokens" not in refused:
        body["max_completion_tokens"] = 6000
    if "response_format" in refused:
        body["response_format"] = _no_lengths(body["response_format"])
    return body


def _no_lengths(schema):
    if isinstance(schema, dict):
        return {key: _no_lengths(value) for key, value in schema.items() if key not in ("maxLength", "minLength", "maxItems", "minItems", "pattern")}
    return [_no_lengths(value) for value in schema] if isinstance(schema, list) else schema


def _longer(max_tokens: int) -> float:
    """1 for a normal answer, more for a longer one."""
    return max(1.0, max_tokens / 900)


def _is_busy(error: Exception) -> bool:
    return isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429


def _in_words(error: Exception) -> str:
    if _is_busy(error):
        return "too busy"
    if isinstance(error, httpx.TimeoutException):
        return "no answer in time"
    if isinstance(error, httpx.HTTPStatusError):
        return f"error {error.response.status_code}"
    if isinstance(error, ValidationError):
        return "answer in the wrong form twice"
    return "connection failed" if isinstance(error, httpx.HTTPError) else "unreadable answer"
