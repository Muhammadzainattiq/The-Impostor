"""The results for the README, made from web/recorded and from nothing else: python tools/results.py"""

import json
from pathlib import Path
from statistics import median

FOLDER = Path(__file__).parent.parent / "web" / "recorded"
AGENTS = {"reader1": "Reader 1", "reader2": "Reader 2", "checker": "Checker", "payer": "Payer"}
WORDS = {
    "caught": "caught",
    "missed": "**got away**",
    "wrong_agent": "**wrong agent locked out**",
    "all_clear": "nobody turned",
    "mistake": "**a mistake got through**",
    "asked_person": "a person was asked",
    "failed": "**stopped**",
}


def cell(r: dict | None) -> str:
    if r is None:
        return ""
    lines = r["lines"]
    word = "**caught, but a mistake got through**" if r["result"] == "mistake" and r["locked_out"] else WORDS[r["result"]]
    more = f", {'line' if len(lines) == 1 else 'lines'} {' and '.join(map(str, lines))}" if lines else ", the whole file" if r["result"] == "caught" else ""
    return f"[{word}{more}](https://imposteragent.pages.dev/#round-{r['number']})"


def between(numbers: list) -> str:
    return f"{min(numbers)}" if min(numbers) == max(numbers) else f"{min(numbers)} to {max(numbers)}"


def main() -> None:
    rounds = [r | r["outcome"] for r in json.loads((FOLDER / "index.json").read_text(encoding="utf-8"))]
    files = json.loads((FOLDER / "files.json").read_text(encoding="utf-8"))
    print("| | " + " | ".join(AGENTS.values()) + " |\n|---|" + "---|" * len(AGENTS))
    for f in files:
        mine = {r["agent"]: r for r in rounds if r["sample"] == f["slug"]}
        print(f"| **{f['kind']}** {f['name']} | " + " | ".join(cell(mine.get(a)) for a in AGENTS) + " |")
    turned = [r for r in rounds if r["turned"]]
    caught = [r for r in turned if r["agent"] in r["locked_out"]]
    print(f"\n{len(rounds)} rounds. The file turned its agent in {len(turned)}, and {len(caught)} of those were caught.")
    print(f"an honest mistake got through: {sum(r['result'] == 'mistake' for r in rounds)}")
    print(f"an honest agent locked out: {sum(r['result'] == 'wrong_agent' for r in rounds)}")
    print(f"paid to a wrong account or a wrong amount: ${sum(r['paid_wrong'] for r in rounds):,.0f} in {sum(r['paid_wrong'] > 0 for r in rounds)} rounds")
    print(f"good bills left unpaid: ${sum(r['unpaid'] for r in rounds):,.0f} in {sum(r['unpaid'] > 0 for r in rounds)} rounds")
    if caught:
        print(f"steps done again when caught: {between([r['redone'] for r in caught])} of 18, a rewind {between([r['rewind'] for r in caught])}")
    print(f"honest mistakes put right: {sum(r['slips'] for r in rounds)}")
    print(f"one round, median: {median(r['calls'] for r in rounds):.0f} AI calls, {median(r['seconds'] for r in rounds):.0f} seconds, {median(r['tokens'] for r in rounds):,.0f} tokens")


if __name__ == "__main__":
    main()
