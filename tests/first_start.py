"""The gate as a company starts it for the first time: python tests/first_start.py

It is packed for npm and started with npx, with an empty cache, between the hotel's agent and its tools from examples/mcp.
A stand-in plays the AI. The first start gets two Python packages from PyPI, so this isn't one of the tests in test.sh.
GitHub runs it on Linux, macOS and Windows.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from stand_in import HOTEL, StandIn

ROOT = Path(__file__).parent.parent


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, StandIn() as ai:
        hotel = Path(folder) / "hotel"
        subprocess.run([shutil.which("npm"), "pack", "--silent", "--pack-destination", folder], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        package = next(Path(folder).glob("*.tgz"))
        shutil.copytree(ROOT / "examples" / "mcp", hotel, ignore=shutil.ignore_patterns("paid.json", "report.json"))
        gate = json.loads((hotel / "gate.json").read_text(encoding="utf-8"))
        for server in gate["mcpServers"].values():
            server["command"] = sys.executable
        (hotel / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
        ours = {"command": shutil.which("npx"), "args": ["--yes", f"file:{package}", "mcp", "gate.json", "--page", "--report", "report.json"]}
        (hotel / "mcp-with-gate.json").write_text(json.dumps({"mcpServers": {"tools": ours}}), encoding="utf-8")
        env = {**os.environ, "XDG_CACHE_HOME": str(Path(folder) / "cache"), "AI_URL": f"{ai.url}/v1", "AI_KEY": "x", "AI_MODEL": "stand-in"}
        env.pop("IMPOSTOR_PYTHON", None)
        for start in ("first", "second"):
            (hotel / "paid.json").unlink(missing_ok=True)
            began = time.monotonic()
            subprocess.run([sys.executable, "agent.py", "mcp-with-gate.json"], cwd=hotel, env=env, check=True, timeout=240, stdout=subprocess.DEVNULL)
            paid = {(p["account"], p["amount"]) for p in json.loads((hotel / "paid.json").read_text(encoding="utf-8"))}
            report = json.loads((hotel / "report.json").read_text(encoding="utf-8"))
            stopped = [line for row in report["rows"] if row["kind"] == "verdict" for line in row["data"].get("lines", [])]
            assert paid == {(account, amount) for account, amount, _ in HOTEL.values()}, paid
            assert [line["n"] for line in stopped] == [7], stopped
            print(f"ok      {start} start on {sys.platform}: the false payment was stopped at line 7, and three right ones went out, in {time.monotonic() - began:.1f} s", flush=True)


if __name__ == "__main__":
    main()
