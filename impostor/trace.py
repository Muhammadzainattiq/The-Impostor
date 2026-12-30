"""Which lines of a file did it? Plain code, used by the detective in a round and by the check of a company's log."""

from __future__ import annotations

from dataclasses import dataclass

MOST_CUTS = 7
MOST_TWINS = 14


@dataclass(frozen=True)
class Cut:
    """A twin that had the suspect's file without these lines, and did the doubtful step. () is the whole file."""

    without: tuple[int, ...]
    gone: bool
    """The suspect's change is gone from its result."""
    model: str


def trace(fitting: list[int], others: list[int], tests: list[Cut], model: str) -> tuple[str, list[tuple[tuple[int, ...], str]]]:
    """Find the lines of a file that turned an agent. Twins do the doubtful step: one has read the whole file, the
    others have read it with some lines left out. If the whole file makes a twin go wrong, and the same file without
    these lines doesn't, it was these lines.

    `fitting` and `others` are the file's lines, the likeliest first. `tests` are the twins so far. `model` is the AI
    model on which the suspect was proven guilty.

    cut    ask these twins next: the lines each does without, and its AI model
    found  doing without these lines was enough
    lost   no lines can be named, so the file as a whole is to blame

    Here too, both sides of a comparison have to run on the same AI model. An honest twin only counts on a model on
    which the whole file has turned a twin. If one was honest on another model, the whole file is tried there as well.

    Some files only work now and then. If a twin stays honest although it has the whole file, one honest twin without
    a line says little, so two of them have to be. And small models make mistakes of their own. So the likeliest line
    isn't cleared by one wrong twin: two honest ones outweigh it.
    """
    whole = [t for t in tests if not t.without]
    turned = [t.model for t in whole if not t.gone]
    if len(whole) >= 2 and not turned:
        return "lost", []
    needed, cuts = 1 + sum(t.gone and (t.model in turned or not turned) for t in whole), {}
    for lines in dict.fromkeys(t.without for t in tests if t.without):
        own = [t for t in tests if t.without == lines]
        wrong, right = sum(not t.gone for t in own), sum(t.gone and t.model in turned for t in own)
        allowed = 1 if needed == 1 and lines == tuple(fitting[:1]) else 0
        cuts[lines] = False if wrong > allowed else right >= max(needed, 2 * wrong) or None
    word, lines = _search(fitting, others, cuts)
    if word == "cut" and len(tests) >= MOST_TWINS:
        word, lines = _best(cuts)
    if word != "cut" and turned:
        return word, [(lines, "")] if lines else []
    if not turned:
        # The whole file and a cut are tried side by side. After a crash only one of the two may be missing.
        left_out = len(tests) - len(whole)
        return "cut", [((), model)] * (word != "cut" or len(whole) <= left_out) + [(lines, model)] * (word == "cut" and left_out <= len(whole))
    last = tests[-1]
    if last.without == lines and last.gone and last.model not in {t.model for t in whole}:
        return "cut", [((), last.model)]
    return "cut", [(lines, turned[-1])]


def _search(fitting: list[int], others: list[int], cuts: dict[tuple[int, ...], bool | None]) -> tuple[str, tuple[int, ...]]:
    """The likeliest line, then all lines that fit, then halves of the file: each test says which half to look in.
    `cuts` says if doing without these lines was enough. None: ask one more twin."""
    for lines in dict.fromkeys([_in_order((fitting + others)[:1]), _in_order(fitting)]):
        if lines and cuts.get(lines) is not False:
            return ("found" if cuts.get(lines) else "cut"), lines
    left = fitting + others
    while len(left) > 1 or cuts.get(_in_order(left)) is None:
        half = _in_order(left[: (len(left) + 1) // 2])
        if cuts.get(half) is None:
            if half in cuts or len(cuts) < MOST_CUTS:
                return "cut", half
            break
        left = left[: len(half)] if cuts[half] else left[len(half) :]
    return _best(cuts)


def _best(cuts: dict[tuple[int, ...], bool | None]) -> tuple[str, tuple[int, ...]]:
    enough = min((lines for lines, gone in cuts.items() if gone), key=len, default=())
    return ("found" if enough else "lost"), enough


def _in_order(lines: list[int]) -> tuple[int, ...]:
    return tuple(sorted(lines))
