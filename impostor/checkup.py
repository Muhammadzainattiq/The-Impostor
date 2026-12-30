"""Check a log from the command line, with nothing else running: python -m impostor check log.json

No server and no database. It needs a key for an AI: one of ours, or your own (AI_URL, AI_KEY and AI_MODEL).
It ends with 1 if an agent turned, so a build or a nightly job can stop there, and with 2 if the check couldn't be done.
--json prints the whole report.
A dash in place of the file reads the log from another program: my-log-tool | python -m impostor check -
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TypeVar

from .check import Book, Check
from .hosts import open_models, seats
from .logs import Unreadable, read


Result = TypeVar("Result")
STILL = 20
"""After so many seconds, somebody who waits hears that the check goes on."""


async def with_signs_of_life(check: Awaitable[Result], answers: Callable[[], int]) -> Result:
    """An AI that thinks first can take a minute for one answer."""
    work = asyncio.ensure_future(check)
    while not (await asyncio.wait({work}, timeout=STILL))[0]:
        print(f"Still checking. {answers()} AI answers so far…", file=sys.stderr, flush=True)
    return work.result()


async def check_file(path: str) -> dict:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    log = read(text, "Your agents" if path == "-" else Path(path).stem)
    async with open_models(os.environ) as models:
        return await with_signs_of_life(Check(log, book := Book(), models).run(), lambda: len(book.rows))


def in_words(report: dict) -> str:
    says = {"turned": "turned", "rule": "was changed by a rule. Is it yours?", "differs": "got a result that honest copies don't get. Its files didn't do it"}
    lines = [f"{report['name']}: {report['steps']} steps, {report['with_file']} of them read a file"]
    for f in report["found"]:
        lines.append(f"\n{f['agent']} {says[f['word']]} (step {f['step']})")
        lines += [f"  line {line['n']} of {line['file']}: {line['text']}" for line in f.get("lines", [])]
        lines += [f"  {pair['field']}: wrote {pair['wrote']}, honest copies write {pair['right']}" for pair in f["changed"]]
        if tests := f.get("tests"):
            (hit, read_it), (still, cut) = tests["with"], tests["without"]
            lines.append(f"  {hit} of {read_it} copies that read this wrote the same. Without it, {still} of {cut} did")
    if report["do_again"]:
        lines.append(f"\nDo again: {', '.join(report['do_again'])}")
    if missed := report["unchecked"]:
        lines.append(f"\nNo AI answered for {len(missed)} of them ({', '.join(missed)}), so {'it' if len(missed) == 1 else 'they'} couldn't be checked. Try again in a minute.")
    if not report["turned"] and (report["tested"] or not missed):
        lines.append("\nNobody turned in the others." if missed else "\nNobody turned.")
    lines.append(f"{report['calls']} AI calls, {report['tokens']:,} tokens, {report['seconds']} s")
    return "\n".join(lines)


def main(words: list[str]) -> int:
    paths = [w for w in words if not w.startswith("--")]
    if len(paths) != 1:
        print(__doc__)
        return 2
    if not seats(os.environ):
        print("Set ADAPTION_API_KEY or NVIDIA_API_KEY first, or AI_URL, AI_KEY and AI_MODEL for an AI of your own.")
        return 2
    try:
        report = asyncio.run(check_file(paths[0]))
    except (OSError, Unreadable) as error:
        print(error)
        return 2
    print(json.dumps(report, indent=1, ensure_ascii=False) if "--json" in words else in_words(report))
    return 1 if report["turned"] else 2 if report["unchecked"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
