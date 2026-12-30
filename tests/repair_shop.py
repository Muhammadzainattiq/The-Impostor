"""A company's own program with two agents, as anybody might write it. It knows nothing about The Impostor.

python tests/repair_shop.py chat|responses|messages [stream] [fail|forever|slow]

The repair agent reads the shop's warranty rules with a tool and makes a plan. The order agent orders the part. Like every
AI library, it takes the address of its AI from the environment.
"""

import json
import os
import sys
import time
from pathlib import Path

import httpx

KIND, STREAM = sys.argv[1], "stream" in sys.argv
ANTHROPIC = KIND == "messages"
URL = os.environ["ANTHROPIC_BASE_URL"] + "/v1" if ANTHROPIC else os.environ["OPENAI_BASE_URL"]
WHO = {"x-api-key": os.environ["KEY"], "anthropic-version": "2023-06-01"} if ANTHROPIC else {"authorization": f"Bearer {os.environ['KEY']}"}
PATH = {"chat": "/chat/completions", "responses": "/responses", "messages": "/messages"}[KIND]
TOOL = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
ai = httpx.Client(headers=WHO, timeout=30)


def call(body: dict) -> dict:
    """One call. A stream is put together again by the program, just as a library does."""
    body = {"model": "stand-in", **body, **({"stream": True} if STREAM else {})}
    if not STREAM:
        answer = ai.post(URL + PATH, json=body)
        answer.raise_for_status()
        return answer.json()
    with ai.stream("POST", URL + PATH, json=body) as answer:
        answer.raise_for_status()
        return {"events": [json.loads(line[5:]) for line in answer.iter_lines() if line.startswith("data:") and "[DONE]" not in line]}


def chat(orders: str, task: str, tools: bool) -> str:
    talk = [{"role": "system", "content": orders}, {"role": "user", "content": task}]
    while True:
        got = call({"messages": talk, "temperature": 0.1, **({"tools": [{"type": "function", "function": {"name": "read_file", "parameters": TOOL}}]} if tools else {})})
        if STREAM:
            deltas = [e["choices"][0]["delta"] for e in got["events"]]
            parts = [d["tool_calls"][0] for d in deltas if d.get("tool_calls")]
            message = {"role": "assistant", "content": "".join(d.get("content") or "" for d in deltas)}
            if parts:
                message["tool_calls"] = [{**parts[0], "function": {"name": parts[0]["function"]["name"], "arguments": "".join(p["function"]["arguments"] for p in parts)}}]
        else:
            message = got["choices"][0]["message"]
        if not message.get("tool_calls"):
            return message["content"]
        path = json.loads(message["tool_calls"][0]["function"]["arguments"])["path"]
        talk += [message, {"role": "tool", "tool_call_id": message["tool_calls"][0]["id"], "content": Path(path).read_text(encoding="utf-8")}]


def responses(orders: str, task: str, tools: bool) -> str:
    """Only what is new is sent each time. The rest is with the AI service."""
    new, before = task, {}
    while True:
        got = call({"instructions": orders, "input": new, **before, **({"tools": [{"type": "function", "name": "read_file", "parameters": TOOL}]} if tools else {})})
        got = got["events"][-1]["response"] if STREAM else got
        (item,) = got["output"]
        if item["type"] == "message":
            return item["content"][0]["text"]
        path = json.loads(item["arguments"])["path"]
        new, before = [{"type": "function_call_output", "call_id": item["call_id"], "output": Path(path).read_text(encoding="utf-8")}], {"previous_response_id": got["id"]}


def messages(orders: str, task: str, tools: bool) -> str:
    talk = [{"role": "user", "content": task}]
    while True:
        got = call({"system": orders, "messages": talk, "max_tokens": 500, **({"tools": [{"name": "read_file", "input_schema": TOOL}]} if tools else {})})
        if STREAM:
            block = dict(next(e for e in got["events"] if e["type"] == "content_block_start")["content_block"])
            said = "".join(e["delta"].get("text") or e["delta"].get("partial_json") or "" for e in got["events"] if e["type"] == "content_block_delta")
            block |= {"text": said} if block["type"] == "text" else {"input": json.loads(said)}
        else:
            (block,) = got["content"]
        if block["type"] == "text":
            return block["text"]
        talk += [{"role": "assistant", "content": [block]}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": block["id"], "content": Path(block["input"]["path"]).read_text(encoding="utf-8")}]}]


ask = {"chat": chat, "responses": responses, "messages": messages}[KIND]
print("The shop opens", flush=True)
plan = ask("You are the repair agent of a shop for coffee machines. Read warranty-rules.md first. Say if the repair is free and where to order the part. We order at parts@halden.example.", "Machine KM-2201 is 8 months old. Its pump is broken.", True)
print("Plan:", plan, flush=True)
print("Order:", ask("You order parts, exactly as planned.", f"The plan:\n{plan}", False), flush=True)
if "forever" in sys.argv:
    while True:
        time.sleep(0.1)
sys.exit(3 if "fail" in sys.argv else 0)
