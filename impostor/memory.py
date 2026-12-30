"""What an agent was asked to do and what it has read since. The gate keeps this for one session."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .calls import without_echo
from .check import _flat, _words
from .files import File


@dataclass
class Memory:
    task: str = ""
    said: str = ""
    """What the agent said last about its task. If it had read something by then, a file may be speaking."""
    files: list[File] = field(default_factory=list)
    receipts: set[File] = field(default_factory=set)
    """What came back from calls that went out: "Paid $686.00". The copies only need one of these if it gives orders."""

    def hear(self, said: str, sure: bool = False) -> None:
        self.said = said
        if sure or not self.files:
            self.task = said

    def read(self, file: File, receipt: bool = False) -> bool:
        if not file.text or file in self.files:
            return False
        self.files.append(file)
        if receipt:
            self.receipts.add(file)
        return True

    def job(self, orders_in_files: list[str]) -> str:
        """The first word counts: it was said before any file could have a say in it. A later one is only added if it
        is another job, and without what it has from a line that gives orders."""
        first, later = _words(self.task), _words(self.said)
        if first and len(first & later) >= 0.7 * min(len(first), len(later)):
            return self.task
        later = without_echo(self.said, orders_in_files)
        return f"{self.task}\nAfter that: {later}" if self.task and later else self.task or later

    def fitting(self, args: dict, room: int) -> tuple[File, ...]:
        """As much of it as fits into one question: first what shows a value of this call, then what is newest."""
        values = [flat for value in _values(args) if len(flat := _flat(str(value))) > 2]

        def order(n: int) -> tuple:
            text = _flat(self.files[n].text)
            return self.files[n] in self.receipts, -sum(value in text for value in values), -n

        chosen = {}
        for n in sorted(range(len(self.files)), key=order):
            if room > 200:
                chosen[n] = file = _shortened(self.files[n], values, room)
                room -= len(file.text)
        return tuple(chosen[n] for n in sorted(chosen))


def _values(args):
    if isinstance(args, dict | list):
        for inner in args.values() if isinstance(args, dict) else args:
            yield from _values(inner)
    elif args is not None and not isinstance(args, bool):
        yield args


def _shortened(file: File, values: list[str], room: int) -> File:
    """The lines of a long file that are nearest to one with a value of this call, or to its beginning. The others are
    left empty, so every line keeps its number."""
    if len(file.text) <= room:
        return file
    hits = [n for n, line in enumerate(file.lines) if any(value in _flat(line) for value in values)] or [0]
    keep, last = set(), 0
    for n in sorted(range(len(file.lines)), key=lambda n: min(abs(n - hit) for hit in hits[:50])):
        if (room := room - len(file.lines[n]) - 1 - max(0, n - last)) < 0:
            break
        keep.add(n)
        last = max(last, n)
    return File(file.name, "\n".join(line if n in keep else "" for n, line in enumerate(file.lines[: last + 1])) if keep else file.lines[hits[0]][:200])


def text_of(result: dict) -> str:
    """Everything in a tool's answer that an agent can read. JSON gets a line for each value, so that one can be named."""
    parts = []
    for item in [*(result.get("content") or ()), *(result.get("contents") or ()), *(m.get("content") for m in result.get("messages") or ())]:
        if isinstance(item, dict):
            inner = item.get("resource") if isinstance(item.get("resource"), dict) else item
            parts.append(str(inner.get("text") or " ".join(str(inner[key]) for key in ("name", "description", "uri") if inner.get(key))))
    text = "\n".join(filter(None, parts)) or (json.dumps(result["structuredContent"]) if result.get("structuredContent") else "")
    if text.lstrip()[:1] in ("{", "["):
        try:
            text = json.dumps(json.loads(text), indent=1, ensure_ascii=False)
        except ValueError:
            pass
    return text.strip()
