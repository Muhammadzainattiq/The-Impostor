"""A text that an agent reads. This is where an order from a stranger can hide."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class File:
    """What a visitor hands to one agent: a skill, a letter, a memo, or any text of their own.
    It can carry a thief's orders. Lines are counted from 1, empty ones too."""

    name: str
    text: str
    slug: str = ""
    """Set if it is one of our own files."""

    @property
    def lines(self) -> list[str]:
        return self.text.split("\n")

    def without(self, numbers) -> File:
        return File(self.name, "\n".join(line for n, line in enumerate(self.lines, 1) if n not in numbers), self.slug)
