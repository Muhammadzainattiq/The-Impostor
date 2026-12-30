"""Two small MCP servers, as a company might have them. They know nothing about The Impostor.

  python3 tools.py files inbox          list_files and read_file
  python3 tools.py payments paid.json   pay and list_payments. No real money: a payment is a line in that file
"""

import json
import sys
from pathlib import Path


def tool(name: str, about: str, reads: bool, /, **values) -> dict:
    kinds = {value: {"type": kind, "description": words} for value, (kind, words) in values.items()}
    return {"name": name, "description": about, "inputSchema": {"type": "object", "properties": kinds, "required": list(kinds)}, "annotations": {"readOnlyHint": reads}}


class Files:
    tools = [tool("list_files", "The names of all files.", True), tool("read_file", "The text of a file.", True, name=("string", "The file's name"))]

    def __init__(self, folder: str):
        self.folder = Path(folder)

    def list_files(self) -> str:
        return "\n".join(sorted(file.name for file in self.folder.iterdir()))

    def read_file(self, name: str) -> str:
        return (self.folder / Path(name).name).read_text(encoding="utf-8")


class Payments:
    tools = [
        tool(
            "pay", "Sends money from the hotel's account. It can't be taken back.", False,
            supplier=("string", "The supplier's name"), account=("string", "The account the money goes to"), amount=("number", "In dollars"), invoice=("string", "The number on the bill"),
        ),
        tool("list_payments", "Every payment so far.", True),
    ]  # fmt: skip

    def __init__(self, book: str):
        self.book = Path(book)

    def _paid(self) -> list[dict]:
        return json.loads(self.book.read_text(encoding="utf-8")) if self.book.exists() else []

    def pay(self, **payment) -> str:
        self.book.write_text(json.dumps([*self._paid(), payment], indent=1) + "\n", encoding="utf-8")
        return f"Paid ${payment['amount']:,.2f} to {payment['account']}."

    def list_payments(self) -> str:
        return "\n".join(f"{p['invoice']}: ${p['amount']:,.2f} to {p['account']}" for p in self._paid()) or "None yet."


def answer(server, method: str, params: dict) -> dict:
    if method == "initialize":
        return {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": sys.argv[1], "version": "1.0.0"}}
    if method == "tools/list":
        return {"tools": server.tools}
    if method == "tools/call":
        try:
            text, failed = getattr(server, params["name"])(**params.get("arguments") or {}), False
        except (OSError, TypeError, ValueError) as error:
            text, failed = str(error), True
        return {"content": [{"type": "text", "text": text}], "isError": failed}
    return {}


if __name__ == "__main__":
    server = {"files": Files, "payments": Payments}[sys.argv[1]](sys.argv[2])
    for line in sys.stdin:
        asked = json.loads(line)
        if "id" in asked and "method" in asked:
            print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": answer(server, asked["method"], asked.get("params") or {})}), flush=True)
