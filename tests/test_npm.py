"""What npm and pip hand out: the three commands and the gate's page, and nothing of the demo or the server."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
PACKAGE = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))


def test_the_package_has_every_file_that_the_commands_need_and_no_other():
    code = "import sys, impostor.run, impostor.checkup, impostor.gate, impostor.__main__; print(*sorted(n for n in sys.modules if n.startswith('impostor')))"
    loaded = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    needed = {"impostor/__init__.py" if name == "impostor" else name.replace(".", "/") + ".py" for name in loaded}
    assert {f for f in PACKAGE["files"] if f.startswith("impostor/")} == needed


def test_the_package_has_everything_that_the_page_of_the_gate_asks_for():
    asked, found = {"gate.html"}, {"check.html"}  # a link that only the public page shows
    while asked - found:
        name = (asked - found).pop()
        found.add(name)
        if name.endswith((".html", ".js", ".css")):
            text = (ROOT / "web" / name).read_text(encoding="utf-8")
            asked |= {n.removeprefix("./") for n in re.findall(r"""(?:src=|href=|from |url\()['"]?((?:\./|fonts/)?[\w-]+(?:\.\w+)+)""", text)}
    packed = {f.removeprefix("web/") for f in PACKAGE["files"] if f.startswith("web/")}
    assert {n for n in found if "/" not in n and n != "check.html"} == packed - {"fonts"}
    assert all((ROOT / "web" / n).is_file() for n in found)


def test_npm_and_pip_agree():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert (PACKAGE["name"], PACKAGE["version"]) == (project["name"], project["version"])
    command, server = ((ROOT / name).read_text(encoding="utf-8").split() for name in ("requirements-command.txt", "requirements.txt"))
    assert next(n for n in command if n.startswith("httpx")) in server


def test_the_starter_runs_the_command_and_hands_back_its_code():
    env = {"IMPOSTOR_PYTHON": sys.executable, "PATH": "/usr/bin:/bin:" + str(Path(subprocess.run(["which", "node"], capture_output=True, text=True, check=True).stdout.strip()).parent)}
    for words, code in ([["run", "sh", "-c", "exit 7"], 7], [["run", "true"], 0], [["check", "missing.json"], 2], [["mcp", "missing.json"], 2], [["mcp"], 2], [["what"], 2]):
        done = subprocess.run(["node", ROOT / "npm" / "impostor.js", *words], env=env, capture_output=True, text=True)
        assert done.returncode == code, done.stderr
        assert words[0] != "mcp" or not done.stdout, "only MCP may be on that line"
    assert "in front" not in done.stderr and "python -m impostor run npm start" in done.stdout
