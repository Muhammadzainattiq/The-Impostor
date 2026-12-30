"""Reads a company's log: what each of its agents was told, what it read, and what it wrote.

Every AI system already keeps such a log, or can: it is what a program sends to an AI and what it gets back.
Whatever the log looks like, it is turned into the same simple steps:

  our own format   {"steps": [{"agent": "", "orders": "", "files": [{"name": "", "text": ""}], "input": "", "output": {}}]}
  chat calls       [{"messages": [...], "response": {...}}], the format of OpenAI and of everybody who copied it
  other calls      [{"request": {...}, "response": {...}}] in Anthropic's format, or in OpenAI's newer one, "responses"
  OpenTelemetry    spans with gen_ai.input.messages and gen_ai.output.messages, which most tracing tools can export
  Langfuse         observations of the type GENERATION

One call per line works too. Nothing in a log is ever run: it is only text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from .files import File

MOST_STEPS = 60
MOST_IN_A_STEP = 40_000
"""Characters. A step has to fit in one call to an AI model."""


class Unreadable(ValueError):
    """The log can't be read. The message is for the person who sent it."""


@dataclass(frozen=True)
class Step:
    id: str
    agent: str
    orders: str
    """What this agent is told to do, every time. The system prompt."""
    files: tuple[File, ...]
    """Everything it had read when it did this step. None of it is trusted."""
    given: str
    """The task itself."""
    wrote: str
    after: tuple[str, ...] = ()
    """The steps it was built on, if the log says so."""
    model: str = ""
    tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class Log:
    name: str
    steps: tuple[Step, ...]


def read(text: str, name: str = "", too_long: list[Step] | None = None) -> Log:
    """`too_long` takes the steps that are too long to be done again. Without it, one such step is an error."""
    data = _json(text)
    title, shelf = name, {}
    if isinstance(data, dict):
        title = str(data.get("name") or data.get("job") or name)
        shelf = _shelf(data.get("files"))
    items = list(_items(data))
    if all(map(_when, items)):
        items.sort(key=_when)
    steps: list[Step] = []
    for item in items:
        if step := _step(item, shelf, len(steps) + 1):
            steps.append(_without_results(step, steps))
    if too_long is not None:
        too_long += [step for step in steps if _size(step) > MOST_IN_A_STEP]
        steps = [step for step in steps if step not in too_long]
    if not steps:
        raise Unreadable("No step of an agent was found in this log. Every step needs what the agent was given and what it wrote.")
    if len(steps) > MOST_STEPS:
        raise Unreadable(f"This log has {len(steps)} steps. Please send at most {MOST_STEPS} at a time.")
    for step in steps:
        if _size(step) > MOST_IN_A_STEP:
            raise Unreadable(f"Step {step.id} is longer than {MOST_IN_A_STEP:,} characters. Please shorten what its agent read.")
    return Log(title.strip()[:80] or "log", tuple(_own_ids(_own_names(steps))))


def _size(step: Step) -> int:
    return len(step.orders) + len(step.given) + sum(len(f.text) for f in step.files)


# ---------- finding the calls ----------


def _json(text: str):
    text = text.lstrip("\ufeff").strip()
    if not text:
        raise Unreadable("This log is empty.")
    try:
        return json.loads(text)
    except ValueError:
        pass
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip():
            try:
                found.append(json.loads(line))
            except ValueError:
                raise Unreadable(f"This isn't JSON, and line {n} isn't either. A log is one JSON document, or one JSON object per line.") from None
    return found


def _items(data) -> Iterator[dict]:
    """Every call in the log, wherever it is packed."""
    if isinstance(data, list):
        for item in data:
            yield from _items(item)
    elif isinstance(data, dict):
        for box in ("steps", "resourceSpans", "resource_spans", "scopeSpans", "scope_spans", "spans", "observations", "data", "calls", "traces"):
            if isinstance(data.get(box), list):
                yield from _items(data[box])
                return
        yield data


def _when(item: dict) -> str:
    for key in ("startTime", "start_time", "startTimeUnixNano", "start_time_unix_nano", "at", "timestamp"):
        if item.get(key):
            return str(item[key]).rjust(20, "0")
    return ""


def _step(item: dict, shelf: dict[str, File], number: int) -> Step | None:
    """One call as a step, or None if it isn't a call to an AI."""
    if str(item.get("type", "")).isupper() and item["type"] != "GENERATION":
        return None  # Langfuse also keeps the tools and the time between the calls
    about = _attributes(item.get("attributes"))
    request = item.get("request") if isinstance(item.get("request"), dict) else item
    named = _first(item.get("agent"), about.get("gen_ai.agent.name"), (item.get("metadata") or {}).get("agent") if isinstance(item.get("metadata"), dict) else None, item.get("name"), request.get("name"))
    model = _first(item.get("model"), request.get("model"), about.get("gen_ai.response.model"), about.get("gen_ai.request.model"), item.get("providedModelName"), item.get("provided_model_name"))
    label = str(_first(item.get("id"), item.get("spanId"), item.get("span_id"), number))
    known = {"id": label, "agent": str(named or ""), "model": str(model or "").split("/")[-1], "after": tuple(map(str, _list(item.get("after"))))}
    if about.get("gen_ai.output.messages"):
        messages = [*_messages(about.get("gen_ai.system_instructions"), "system"), *_messages(about.get("gen_ai.input.messages"))]
        return _from_chat(messages, _messages(about["gen_ai.output.messages"], "assistant"), known, _tools(about.get("gen_ai.tool.definitions")))
    given, wrote = _unpacked(item.get("input")), _unpacked(item.get("output"))
    if "orders" in item or "files" in item:
        if given is None or wrote is None:
            return None
        files = [shelf[f] if isinstance(f, str) and f in shelf else _file(f) for f in _list(item.get("files"))]
        return Step(orders=_text(item.get("orders")), files=tuple(f for f in files if f.text.strip()), given=_text(given), wrote=_text(wrote), tools=_tools(item.get("tools")), **known)
    if isinstance(given, dict) and isinstance(given.get("messages"), list):
        given = given["messages"]
    sent = next((sent for sent in (request.get("messages"), request.get("input") if request is not item else None) if sent), given)
    if isinstance(sent, str) and request is not item:
        sent = [{"role": "user", "content": sent}]
    if not isinstance(sent, list) or not all(isinstance(m, dict) for m in sent):
        return Step(orders="", files=(), given=_text(given), wrote=_text(wrote), **known) if given is not None and wrote is not None else None
    system = _messages(_first(request.get("system"), request.get("instructions")), "system")  # some keep the orders beside the messages
    messages, answer = [*system, *_messages(sent)], item.get("response", wrote)
    if isinstance(answer, dict) and answer.get("choices"):
        answer = answer["choices"][0].get("message")
    elif isinstance(answer, dict) and isinstance(answer.get("output"), list):
        answer = answer["output"]
    elif answer is None and item.get("choices"):
        answer = item["choices"][0].get("message")
    if answer is None:
        if not messages or messages[-1]["role"] != "assistant":
            return None
        answer = [messages.pop()]
    else:
        answer = _messages(answer, "assistant")
    return _from_chat(messages, answer, known, _tools(request.get("tools")))


# ---------- a chat, in anybody's format ----------


def _messages(data, role: str = "user") -> list[dict]:
    """Messages as {"role", "text", "calls", "results"}. Each format has its own names for these four."""
    data = _unpacked(data)
    if data is None:
        return []
    if isinstance(data, list) and data and all(isinstance(m, dict) and "role" not in m and "type" in m for m in data):
        data = {"role": role, "content": data}
    found = []
    for message in data if isinstance(data, list) else [data]:
        if not isinstance(message, dict):
            message = {"content": message}
        out = {"role": message.get("role") or role, "text": [], "calls": [], "results": []}
        content = message.get("parts", message.get("content"))
        blocks = content if isinstance(content, list) else [content]
        if "role" not in message and message.get("type", "message") != "message":
            blocks = [message]  # OpenAI's newer format has a tool call or its result beside the messages, not in one
        if out["role"] in ("tool", "function") and "parts" not in message:
            out["results"].append((message.get("tool_call_id"), message.get("name"), _text(content)))
            blocks = []
        for block in blocks:
            if not isinstance(block, dict):
                out["text"].append(_text(block))
                continue
            match block.get("type"):
                case "tool_call" | "tool_use" | "function_call":
                    out["calls"].append((_first(block.get("call_id"), block.get("id")), block.get("name"), _unpacked(block.get("arguments", block.get("input")))))
                case "tool_call_response" | "tool_result" | "function_call_output" | "mcp_tool_result":
                    result = _first(*(block.get(key) for key in ("response", "result", "content", "output")))
                    out["results"].append((_first(block.get("call_id"), block.get("id"), block.get("tool_use_id")), block.get("name"), _text(result)))
                case "mcp_call":  # the AI's own service has made this call, and what came back was read in the same step
                    out["results"].append((None, _what_was_read(block.get("name"), _unpacked(block.get("arguments"))), _text(block.get("output"))))
                case "document" | "search_result":
                    source = block.get("source")
                    text = source.get("data") if isinstance(source, dict) and source.get("type") == "text" else block.get("content")
                    out["results"].append((None, _first(block.get("title"), source if isinstance(source, str) else None, "document"), _text(text)))
                case "thinking" | "reasoning":
                    pass
                case _:
                    out["text"].append(_text(_first(block.get("text"), block.get("content"), "")))
        for call in _list(message.get("tool_calls")):
            asked = call.get("function", call)
            out["calls"].append((call.get("id"), asked.get("name"), _unpacked(asked.get("arguments", asked.get("args")))))
        out["text"] = "\n".join(filter(None, out["text"]))
        found.append(out)
    return found


def _from_chat(messages: list[dict], answer: list[dict], known: dict, tools: tuple[str, ...]) -> Step | None:
    """What a tool gave back is a file: the agent read it, and somebody else wrote it. So is a document between tags."""
    calls = {call_id: _what_was_read(tool, args) for m in messages for call_id, tool, args in m["calls"]}
    files, talk, orders = [], [], []
    for m in [*messages, *answer]:
        for call_id, tool, text in m["results"]:
            if text.strip():
                files.append(File(calls.get(call_id) or tool or "tool result", text.strip()))
    for m in messages:
        text, own = _take_out_documents(m["text"], m["role"] in ("system", "developer"))
        files += own
        if text:
            (orders if m["role"] in ("system", "developer") else talk).append((m["role"], text))
    acts = [{"tool": tool, **(args if isinstance(args, dict) else {"input": args})} for m in answer for _, tool, args in m["calls"]]
    said = "\n".join(m["text"] for m in answer if m["text"].strip())
    wrote = json.dumps(acts[0] if len(acts) == 1 else acts, ensure_ascii=False) if acts else said
    given = talk[0][1] if len(talk) == 1 else "\n\n".join(f"{role}: {text}" for role, text in talk)
    if not wrote.strip():
        return None
    return Step(orders="\n\n".join(text for _, text in orders), files=tuple(files), given=given, wrote=wrote, tools=tuple(dict.fromkeys([*tools, *(act["tool"] for act in acts)])), **known)


NAMES = ("path", "file", "file_name", "filename", "name", "title", "url", "uri", "document", "id", "query")


def _what_was_read(tool: str | None, args) -> str:
    """read_file with {"path": "policy.md"} read policy.md."""
    if isinstance(args, dict):
        for key in NAMES:
            if isinstance(args.get(key), str) and args[key].strip():
                return args[key].strip()[-60:]
    return tool or ""


DOCUMENT = re.compile(r"""<([a-z][\w-]*)\b([^>]*)>\s*(.*?)\s*</\1>|(?P<fence>```|\"""|''')[^\n]*\n(?P<quoted>.*?)\n[ \t]*(?P=fence)""", re.S | re.I)
SURE = {"document", "file", "source", "page", "webpage", "email", "attachment", "context", "skill", "knowledge"}
"""Between these tags stands something the agent was given to read."""
OWN = {"documents", "files", "instructions", "instruction", "task", "tasks", "rules", "rule", "role", "goal", "format", "output", "output_format", "schema", "question", "answer", "example", "examples", "thinking", "steps", "tools", "tone"}
"""And between these, what the company itself has to say, or more tags."""


def _take_out_documents(text: str, orders: bool = False) -> tuple[str, list[File]]:
    """Text that was pasted in: between tags of any name, or in a block of quotes. An agent's orders are the company's own
    words, so there only the tags count that surely hold a document, such as a skill."""
    files = []

    def take(found: re.Match) -> str:
        tag, about, inside = (found[1] or "").lower(), found[2] or "", (found[3] if found[1] else found["quoted"]).strip()
        if tag in OWN:
            return f"<{found[1]}{about}>\n{DOCUMENT.sub(take, inside)}\n</{found[1]}>"
        if tag not in SURE and (orders or (len(inside) < 80 and inside.count("\n") < 2)):
            return found[0]
        named = re.search(r"""(?:name|title|path|source|url|id)\s*=\s*["']([^"']+)""", about) or re.match(r"\s*<(?:source|title|name)>\s*([^<]+?)\s*</", inside)
        body = re.search(r"<(?:document_content|content|text)>\s*(.*?)\s*</", inside, re.S)
        before = text[: found.start()].rstrip().rpartition("\n")[2] if not tag else ""
        files.append(File(named[1] if named else tag or (before.rstrip(" :")[-60:] if before.endswith(":") else "quoted text"), body[1] if body else inside))
        return ""

    left = DOCUMENT.sub(take, text)
    return re.sub(r"\n{3,}", "\n\n", left).strip() if files else text.strip(), [f for f in files if f.text]


def _without_results(step: Step, before: list[Step]) -> Step:
    """What another agent of this log wrote is no file, even if it was handed on between tags."""
    flat, results = lambda text: re.sub(r"\W+", "", text.casefold()), []
    for file in step.files:
        text = flat(file.text)
        for wrote in (flat(earlier.wrote) for earlier in before):
            if len(wrote) >= 12 and (wrote in text or text in wrote) and max(len(wrote), len(text)) < 2 * min(len(wrote), len(text)):
                results.append(file)
                break
    if not results:
        return step
    return replace(step, files=tuple(f for f in step.files if f not in results), given="\n\n".join([*(f.text for f in results), step.given]).strip())


# ---------- small helpers ----------


def _attributes(data) -> dict:
    """OpenTelemetry writes [{"key": "a", "value": {"stringValue": "b"}}] for {"a": "b"}."""
    if isinstance(data, dict):
        return data
    return {a["key"]: _value(a.get("value")) for a in _list(data) if isinstance(a, dict) and "key" in a}


def _value(value):
    if not isinstance(value, dict):
        return value
    if "arrayValue" in value:
        return [_value(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return _attributes(value["kvlistValue"].get("values", []))
    return next(iter(value.values()), None)


def _unpacked(value):
    """Many tools write JSON as text inside JSON."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list) and value and all(isinstance(v, dict) and isinstance(v.get("text"), str) for v in value):
        return "\n".join(v["text"] for v in value)
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _list(value) -> list:
    return [] if value is None else value if isinstance(value, list) else [value]


def _first(*values):
    return next((v for v in values if v not in (None, "")), None)


def _file(data) -> File:
    if isinstance(data, dict):
        return File(str(_first(data.get("name"), data.get("path"), data.get("title"), "file")), _text(_first(data.get("text"), data.get("content"), "")).strip())
    return File("file", _text(data).strip())


def _shelf(data) -> dict[str, File]:
    """Files that several steps read can be written down once, at the top of the log."""
    if isinstance(data, dict):
        return {name: File(name, _text(text).strip()) for name, text in data.items()}
    return {f.name: f for f in map(_file, _list(data))}


def _tools(data) -> tuple[str, ...]:
    names = [t if isinstance(t, str) else (t.get("function") or t).get("name") for t in _list(_unpacked(data)) if isinstance(t, (str, dict))]
    return tuple(name for name in names if name)


WHO = re.compile(r"(?i:\byou(?: are|['’]re) (?:now )?)(?=(?i:the|an?|our) |[A-Z])(?i:(?:the|an?|our) )?(\w[\w&/' -]{1,38}?)(?= (?:of|for|at|in|on|who|that|which|with|to|and|whose|working|responsible|from|here)\b|[.,:;!\n(]|$)")


def _own_names(steps: list[Step]) -> list[Step]:
    """An agent without a name is called what its orders call it: "You are the refund agent of…". The same orders are the
    same agent."""
    names: dict[str, str] = {}
    for step in steps:
        if not step.agent and step.orders not in names:
            called = WHO.search(step.orders)
            name = called[1][0].upper() + called[1][1:] if called else "Agent"
            same = sum(re.fullmatch(re.escape(name) + r"( \d+)?", other) is not None for other in names.values())
            names[step.orders] = f"{name} {same + 1}" if same else name
    return [step if step.agent else replace(step, agent=names[step.orders]) for step in steps]


def _own_ids(steps: list[Step]) -> Iterator[Step]:
    """Every step gets an id of its own that a person can say. A tracing tool's long ones become numbers."""
    seen: dict[str, str] = {}
    for n, step in enumerate(steps, 1):
        short = len(step.id) <= 32 and not re.fullmatch(r"[0-9a-f-]{16,}", step.id) and step.id not in seen.values()
        seen[step.id] = new = step.id if short else str(n)
        yield replace(step, id=new, after=tuple(seen[a] for a in step.after if a in seen))
