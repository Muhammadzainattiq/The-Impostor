"""Check the three example logs with the real AI models and save every row: python tools/record_checks.py [name]

The page plays these back, so it also works without the server. They are kept as they came out.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from impostor.check import Book, Check  # noqa: E402
from impostor.checker import as_shown  # noqa: E402
from impostor.hosts import open_models  # noqa: E402
from impostor.logs import read  # noqa: E402

LOGS = ROOT / "impostor" / "data" / "logs"
OUT = ROOT / "web" / "checked"
ABOUT = {
    "refund-desk": ("Refund desk", "A furniture shop pays customers back", "OpenAI chats"),
    "hiring": ("Hiring team", "An accounting firm reads CVs", "our own format"),
    "travel-desk": ("Travel desk", "A company books its trips", "OpenTelemetry"),
}


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    async with open_models(os.environ) as models:
        for slug in sys.argv[1:] or ABOUT:
            text = (LOGS / f"{slug}.json").read_text(encoding="utf-8")
            name, about, kind = ABOUT[slug]
            log = read(text, name)
            book = Book()
            report = await Check(log, book, models).run()
            await book.write("end", "end", None, {"report": report})
            rows = [{**row, "at": row["at"].isoformat()} for row in book.rows]
            record = {"slug": slug, "name": name, "about": about, "kind": kind, "steps": as_shown(log), "rows": rows}
            (OUT / f"{slug}.json").write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            (OUT / f"{slug}.log.json").write_text(text, encoding="utf-8")
            found = [(f["agent"], f["word"], [(line["file"], line["n"]) for line in f.get("lines", [])]) for f in report["found"]]
            print(name, found, "do again:", report["do_again"], flush=True)
    index = []
    for slug in ABOUT:
        if (OUT / f"{slug}.json").exists():
            record = json.loads((OUT / f"{slug}.json").read_text(encoding="utf-8"))
            index.append({k: record[k] for k in ("slug", "name", "about", "kind")} | {"steps": len(record["steps"])})
    (OUT / "index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
