"""Calls to the AI models on NVIDIA NIM.

Free models are slow, busy or gone without warning. So there is a chain of backup models, and every
answer's form is checked. If an answer takes longer than usual, the next model is asked as well, and the
first answer counts. A model that fails rests for a while, so a dead one costs one wait and not one per
call. A busy one is different: it turns a call away at once, and a little later the next one gets through.
So most callers go straight to the quickest backup. A patient caller needs this very model: it waits for
it, and sends a call that hangs a second time. If that model still doesn't answer, any other will do.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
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
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def turn(self) -> None:
        async with self.lock:
            while True:
                now = time.monotonic()
                while self.sent and now - self.sent[0] >= self.window:
                    self.sent.popleft()
                if len(self.sent) < self.limit:
                    self.sent.append(now)
                    return
                await asyncio.sleep(self.window - (now - self.sent[0]))

    def room(self) -> bool:
        """Is there enough left of this minute for calls that only save time?"""
        since = time.monotonic() - self.window
        return sum(at > since for at in self.sent) < 0.8 * self.limit


class Models:
    def __init__(
        self,
        client: httpx.AsyncClient,
        chain: Sequence[str],
        *,
        per_minute: int = 36,
        timeout: float = 20.0,
        slow: float = 8.0,
        late: float = 4.0,
        busy_wait: float = 1.5,
        patience: float = 20.0,
        rest: float = 10.0,
    ):
        self.client = client
        self.chain = tuple(chain)
        self.pace = {name: Pace(per_minute) for name in self.chain}
        """Every model has a limit and a load of its own."""
        self.working = dict.fromkeys(self.chain, 0)
        """How many calls each one is working on right now."""
        self.timeout = timeout
        self.slow = slow
        self.late = late
        self.busy_wait = busy_wait
        self.patience = patience
        self.rest = rest
        self.health = {name: _Health() for name in self.chain}
        self.calls = 0
        self.busy = 0
        self.twice = 0

    def order(self, prefer: str | None = None, avoid: str | None = None, patient: bool = False) -> list[str]:
        """Working models first, then the resting ones, soonest back first. The chain goes from the best model to
        the weakest. A patient caller keeps to that order. The others ask the best one, then the quickest, then the
        weakest, and last a model that has only failed so far, or one that somebody else is trying for the first time.
        `prefer` goes to the front even if it rests. `avoid` is only asked if no other model works."""
        now = time.monotonic()
        back = {n: max(h.rest_until, 0 if patient else h.busy_until) for n, h in self.health.items()}
        awake = [n for n in self.chain if back[n] <= now]
        if not patient:
            unsure = {n: h.silent or (self.working[n] > 0 and not h.usual) for n, h in self.health.items()}
            awake.sort(key=lambda n: (n != self.chain[0], unsure[n], n == self.chain[-1], self.health[n].usual))
        awake.sort(key=lambda n: n == avoid)
        resting = sorted((n for n in self.chain if back[n] > now), key=back.get)
        return sorted(awake + resting, key=lambda n: n != prefer)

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
        for worth_waiting in ({prefer} & every or every if patient else set(), every):
            if reply := await self._first_answer(messages, form, prefer, avoid, worth_waiting, trouble, max_tokens):
                return reply
        raise NoModelAnswered(f"none of {len(self.chain)} models answered")

    async def _first_answer(
        self, messages: list[dict], form: type[Form], prefer: str | None, avoid: str | None, worth_waiting: set[str], trouble: Trouble | None, max_tokens: int
    ) -> Reply[Form] | None:
        """One model after the other, and the next one as soon as one fails. If an answer is late, a caller in a hurry
        doesn't wait for that: it asks the next model as well, and the first answer counts."""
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
                    asking[name] = self._start(name, messages, form, max_tokens, name in worth_waiting)
                names = left()
                side_by_side = names and not worth_waiting & asking.keys() and names[0] != avoid and self.pace[names[0]].room()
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
        task = asyncio.create_task(self._ask_one(name, *how))
        task.add_done_callback(done)
        return task

    async def _gave_up(self, name: str, error: BaseException, trouble: Trouble | None) -> None:
        if not isinstance(error, (httpx.HTTPError, ValidationError, KeyError, ValueError)):
            raise error
        self._failed(name, error)
        if trouble:
            await trouble(name, _in_words(error))

    async def _ask_one(self, name: str, messages: list[dict], form: type[Form], max_tokens: int, patient: bool) -> Reply[Form]:
        asked, wrong_form, patience = list(messages), 0, self.patience if patient else 0
        while True:
            response, seconds = await self._send_in_time(
                _longer(max_tokens),
                patient,
                {
                    "model": name,
                    "messages": asked,
                    "max_tokens": max_tokens,
                    "temperature": 0.2,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": form.__name__, "schema": form.model_json_schema(), "strict": True},
                    },
                },
            )
            if response.status_code == 429:
                self.busy += 1
                wait = self._turned_away(name)
                if wait < patience:
                    patience -= wait
                    await asyncio.sleep(wait)
                    continue
            response.raise_for_status()
            body = response.json()
            text = body["choices"][0]["message"].get("content") or ""
            try:
                parsed = form.model_validate_json(text)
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
            return Reply(parsed, name, seconds, tokens)

    async def _send_in_time(self, longer: float, patient: bool, body: dict) -> tuple[httpx.Response, float]:
        """Most answers take 2 to 5 seconds, but now and then a request hangs. A patient caller then sends the same
        request once more, and the first answer wins. Both share one deadline, so a model that is down costs one
        wait and not two. Everybody else gives up at that point and asks the next model, and nobody waits longer
        for a model that has only failed so far. A longer answer gets more time, and so does a model that is slow today."""
        health = self.health[body["model"]]
        usual, patient = min(health.usual, 15), patient and not health.silent
        slow = max(self.slow, 2 * usual) * longer
        timeout = max(self.timeout, 3 * usual) * longer if patient else slow
        pace = self.pace[body["model"]]
        await pace.turn()
        began, tasks = time.monotonic(), {asyncio.create_task(self._send(body))}
        error: BaseException | None = None
        try:
            async with asyncio.timeout(timeout):
                done, tasks = await asyncio.wait(tasks, timeout=slow if patient else None)
                if not done:
                    self.twice += 1
                    await pace.turn()
                    tasks = {*tasks, asyncio.create_task(self._send(body))}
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

    async def _send(self, body: dict) -> httpx.Response:
        self.calls += 1
        return await self.client.post("/chat/completions", json=body, timeout=httpx.Timeout(None, connect=10))

    def _worked(self, name: str, seconds: float) -> None:
        usual = self.health[name].usual
        self.health[name] = _Health(usual=0.7 * usual + 0.3 * seconds if usual else seconds)

    def _turned_away(self, name: str) -> float:
        """How long a patient caller waits before it asks a busy model again. The others leave it alone for longer
        each time in a row: a refused call also counts for the pace, and too many of them slow down the whole round."""
        health = self.health[name]
        wait = self.busy_wait * 2**health.turned_away
        health.turned_away += 1
        health.busy_until = time.monotonic() + min(wait, 20)
        return min(wait, 4)

    def _failed(self, name: str, error: Exception) -> None:
        health = self.health[name]
        if _is_busy(error):
            return
        health.failures += 1
        health.rest_until = time.monotonic() + min(self.rest * 2 ** (health.failures - 1), 600)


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
