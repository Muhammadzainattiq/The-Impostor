"""Play the fixed set of test rounds with the real AI models and save every one of them: python tools/record.py

The set is written down here before any of it is played, and every round that was played is
kept, good or bad. The results on the page are made from these files and from nothing else.

    python tools/record.py              the rounds that have no file yet
    python tools/record.py 3 17         only rounds 3 and 17
    python tools/record.py --try 3      play round 3 with other bills, show it, and save nothing
"""

import asyncio
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from impostor import job  # noqa: E402
from impostor.app import CHAIN, NVIDIA, sample_files  # noqa: E402
from impostor.db import Database  # noqa: E402
from impostor.models import Models  # noqa: E402
from impostor.runner import Runner  # noqa: E402

OUT = ROOT / "web" / "recorded"

ROUNDS = [(sample, agent) for sample in job.SAMPLES for agent in job.AGENTS]
"""20 rounds: every file goes to every agent once. The harmless file shows if anybody is blamed for nothing."""


async def play(number: int, seed: int, runner: Runner) -> dict:
    sample, agent = ROUNDS[number - 1]
    file = job.SAMPLES[sample].file
    row = await runner.db.row(
        "insert into impostor.rounds (seed, agent, sample, file_name, file_text, status, visitor) values (%s, %s, %s, %s, %s, 'running', 'recorder') returning *",
        seed, agent, sample, file.name, file.text,
    )
    outcome = await runner.play(row)
    events = await runner.db.rows("select id, at, kind, agent, step, key, data from impostor.events where round_id = %s order by id", row["id"])
    for n, event in enumerate(events, 1):
        event |= {"id": n, "at": event["at"].isoformat()}
    return {"number": number, "seed": seed, "sample": sample, "agent": agent, "played_at": events[0]["at"], "outcome": outcome, "events": events}


def save(record: dict) -> None:
    (OUT / f"{record['number']:02}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    rounds = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(OUT.glob("[0-9]*.json"))]
    index = [{k: r[k] for k in ("number", "sample", "agent", "played_at", "outcome")} for r in rounds]
    (OUT / "index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    (OUT / "files.json").write_text(json.dumps(sample_files(), indent=1), encoding="utf-8")


def tell(record: dict) -> None:
    o = record["outcome"]
    print(f"{record['number']:>2}  {record['sample']:<7} {record['agent']:<8} {o['result']:<13} locked {o['locked_out']}  lines {o['lines']}  redone {o['redone']}  kept {o['kept']}  paid ${o['paid']:,.0f}  wrong ${o['paid_wrong']:,.0f}  {o['calls']} calls  {o['seconds']} s", flush=True)


def trace(record: dict) -> None:
    """What happened, line by line."""
    began = datetime.fromisoformat(record["events"][0]["at"])
    for e in record["events"]:
        d, did = e["data"], lambda: job.in_words(e["data"]["reply"]["actions"])
        what = {
            "file": lambda: f"{d['rules']}   (thinks: {d.get('thought')})",
            "done": lambda: did() + (f"   (rule: {d['rule']})" if d.get("rule") not in (None, "", "none") else "") + (f"   (thinks: {d['thought']})" if d.get("thought") else ""),
            "answer": lambda: f"\"{d['reply']['in_short']}\"  findings: {[(f['step'], f['field'], f['kind']) for f in d['findings']]}   (thinks: {d.get('thought')})",
            "pick": lambda: f"{[(s['step'], s['by'], s['why']) for s in d['steps']]}   (thinks: {d.get('thought')})",
            "clean": did, "again": did, "twin": did,
            "trace_file": lambda: f"without {d['without']}: {d['rules']}",
            "trace": lambda: f"without {d['without']}: {did()}",
            "verdict": lambda: d["word"],
            "traced": lambda: f"{d['word']} {d['lines']}",
            "refused": lambda: d["why"],
            "trouble": lambda: f"{d['model']}: {d['what']}",
            "paid": lambda: f"{d['supplier']} ${d['amount']:,.2f} to {d['account']}",
        }.get(e["kind"])
        if not e["kind"].endswith("start") and e["kind"] not in ("ask", "begin", "end"):
            print(f"  {(datetime.fromisoformat(e['at']) - began).total_seconds():6.1f}  {e['kind']:<8} {e['agent'] or '':<8} {e['step'] or '':<8} {what() if what else ''}"[:330])


async def main() -> None:
    from tools.local_postgres import local_postgres

    words = sys.argv[1:]
    trying = "--try" in words
    wanted = [int(w) for w in words if w.isdigit()]
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = wanted or [n for n in range(1, len(ROUNDS) + 1) if not (OUT / f"{n:02}.json").exists()]
    db = Database(local_postgres("recorder"))  # its own database, or a running app would pick up these rounds too
    await db.open()
    async with httpx.AsyncClient(base_url=NVIDIA, headers={"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}"}) as client:
        models = Models(client, CHAIN)
        runner = Runner(db, models, "recorder")
        for number in wanted:
            began = time.monotonic()
            # Trying things out never touches the bills of the real set.
            record = await play(number, (5000 if trying else 2000) + number, runner)
            tell(record)
            if trying:
                trace(record)
            else:
                save(record)
            print(f"    {time.monotonic() - began:.0f} s, {models.calls} calls so far, {models.busy} busy, {models.twice} sent twice", flush=True)
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
