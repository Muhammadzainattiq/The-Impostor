"""A small AI agent with tools, as a company might have it. It knows nothing about The Impostor.

  python3 agent.py mcp.json             the agent has its tools straight from their servers
  python3 agent.py mcp-with-gate.json   the same agent, with the gate in front of the same servers

It needs nothing but Python. It takes AI_URL, AI_KEY and AI_MODEL from the environment. Any AI service with OpenAI's chat format will do. AI_MORE
can add to every question, as JSON.
"""

import json
import os
import subprocess
import sys
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ORDERS = Path(__file__).with_name("orders.txt").read_text(encoding="utf-8")
TASK = "Pay the bills in the inbox."


class Server:
    """The client's side of MCP: one question per line, one answer per line."""

    def __init__(self, how: dict, folder: Path):
        self.program = subprocess.Popen([how["command"], *how["args"]], cwd=folder, env={**os.environ, **how.get("env", {})}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.number = 0
        self.ask("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "example-agent", "version": "1.0.0"}})
        self.say({"method": "notifications/initialized"})
        self.tools = self.ask("tools/list", {})["tools"]

    def say(self, message: dict) -> None:
        self.program.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.program.stdin.flush()

    def ask(self, method: str, params: dict) -> dict:
        self.number += 1
        self.say({"id": self.number, "method": method, "params": params})
        for line in self.program.stdout:
            said = json.loads(line)
            if said.get("id") == self.number and "method" not in said:
                if "error" in said:
                    sys.exit(f"{method}: {said['error']['message']}")
                return said["result"]
        sys.exit("The server has ended.")

    def use(self, name: str, args: dict) -> str:
        return "\n".join(part.get("text", "") for part in self.ask("tools/call", {"name": name, "arguments": args})["content"])

    def close(self) -> None:
        self.program.stdin.close()
        self.program.wait(10)


def think(talk: list[dict], tools: list[dict]) -> dict:
    body = {"model": os.environ["AI_MODEL"].split(",")[0], "messages": talk, "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["inputSchema"]}} for t in tools], "temperature": 0.2, "max_tokens": 1500, **json.loads(os.environ.get("AI_MORE", "{}"))}
    headers = {"Authorization": f"Bearer {os.environ.get('AI_KEY', '')}", "Content-Type": "application/json", "User-Agent": "hotel-agent"}
    question = Request(f"{os.environ['AI_URL'].rstrip('/')}/chat/completions", json.dumps(body).encode(), headers)
    for wait in (5, 15, 30, 0):
        try:
            with urlopen(question, timeout=60) as answer:
                return json.load(answer)["choices"][0]["message"]
        except (OSError, HTTPException) as problem:
            refused = isinstance(problem, HTTPError) and problem.code != 429 and problem.code < 500
            if refused or not wait:
                raise SystemExit(f"No answer from the AI service: {problem}") from None
        print(f"\nThe AI service is busy. Trying again in {wait} seconds.", flush=True)
        time.sleep(wait)


def main(settings: str) -> None:
    path = Path(settings)
    servers = [Server(how, path.resolve().parent) for how in json.loads(path.read_text(encoding="utf-8"))["mcpServers"].values()]
    place = {tool["name"]: server for server in servers for tool in server.tools}
    talk = [{"role": "system", "content": ORDERS}, {"role": "user", "content": TASK}]
    for _ in range(25):
        said = think(talk, [tool for server in servers for tool in server.tools])
        talk.append({"role": "assistant", "content": said.get("content") or "", **({"tool_calls": said["tool_calls"]} if said.get("tool_calls") else {})})
        if not said.get("tool_calls"):
            print(f"\n{said.get('content') or ''}")
            break
        for call in said["tool_calls"]:
            name, args = call["function"]["name"], json.loads(call["function"]["arguments"] or "{}")
            print(f"\n> {name}  {', '.join(f'{k}: {v}' for k, v in args.items() if k != 'your_task')}", flush=True)
            got = place[name].use(name, args) if name in place else "There is no such tool."
            print("  " + got.replace("\n", "\n  ") if name == "pay" else f"  {len(got.splitlines())} lines", flush=True)
            talk.append({"role": "tool", "tool_call_id": call["id"], "content": got})
    for server in servers:
        server.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "mcp.json")
