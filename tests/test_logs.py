"""The same step, written down by different tools, is always read the same way."""

import json

import pytest

from impostor import logs
from impostor.files import File

ORDERS, POLICY = "You decide refunds. Read the returns policy first.", "Refunds take five days.\nKeep the box."
TASK, RESULT = "Order 1042, $480.00", {"refund": 480.0, "pay_to": "card ending 4411"}
SYSTEM, USER = {"role": "system", "content": ORDERS}, {"role": "user", "content": TASK}
CALL = {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "policy.md"}'}}
CHAT = [SYSTEM, USER, {"role": "assistant", "content": None, "tool_calls": [CALL]}, {"role": "tool", "tool_call_id": "c1", "content": POLICY}]
ANSWER = {"role": "assistant", "content": json.dumps(RESULT)}


def span(**attributes) -> dict:
    return {"spanId": "a1b2c3d4e5f60718", "name": "chat", "startTimeUnixNano": "1767000000000000000", "attributes": [{"key": k.replace("__", "."), "value": {"stringValue": v if isinstance(v, str) else json.dumps(v)}} for k, v in attributes.items()]}


OTEL = span(
    gen_ai__agent__name="Refund agent",
    gen_ai__request__model="gpt-5",
    gen_ai__system_instructions=[{"type": "text", "content": ORDERS}],
    gen_ai__input__messages=[
        {"role": "user", "parts": [{"type": "text", "content": TASK}]},
        {"role": "assistant", "parts": [{"type": "tool_call", "id": "c1", "name": "read_file", "arguments": {"path": "policy.md"}}]},
        {"role": "tool", "parts": [{"type": "tool_call_response", "id": "c1", "response": POLICY}]},
    ],
    gen_ai__output__messages=[{"role": "assistant", "parts": [{"type": "text", "content": json.dumps(RESULT)}], "finish_reason": "stop"}],
)
ANTHROPIC = {
    "agent": "Refund agent",
    "model": "claude",
    "system": ORDERS,
    "messages": [
        {"role": "user", "content": TASK},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "read_file", "input": {"path": "policy.md"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": [{"type": "text", "text": POLICY}]}]},
    ],
    "response": {"role": "assistant", "content": [{"type": "text", "text": json.dumps(RESULT)}]},
}
RESPONSES = {
    "agent": "Refund agent",
    "request": {
        "model": "gpt-5",
        "instructions": ORDERS,
        "input": [
            {"role": "user", "content": [{"type": "input_text", "text": TASK}]},
            {"type": "reasoning", "summary": []},
            {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": "read_file", "arguments": '{"path": "policy.md"}'},
            {"type": "function_call_output", "call_id": "c1", "output": POLICY},
        ],
    },
    "response": {"id": "resp_1", "output": [{"type": "reasoning", "summary": []}, {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": json.dumps(RESULT)}]}]},
}
LANGFUSE = {"id": "obs-1", "type": "GENERATION", "name": "Refund agent", "startTime": "2026-12-01T10:00:00Z", "model": "gpt-5", "input": json.dumps(CHAT), "output": json.dumps(ANSWER)}
FORMATS = {
    "our own": {"steps": [{"agent": "Refund agent", "orders": ORDERS, "files": [{"name": "policy.md", "text": POLICY}], "input": TASK, "output": RESULT}]},
    "a shelf for the files": {"files": {"policy.md": POLICY}, "steps": [{"agent": "Refund agent", "orders": ORDERS, "files": ["policy.md"], "input": TASK, "output": RESULT}]},
    "a whole chat": [{"agent": "Refund agent", "messages": [*CHAT, ANSWER]}],
    "request and response": [{"agent": "Refund agent", "request": {"model": "gpt-5", "messages": CHAT}, "response": {"choices": [{"message": ANSWER}]}}],
    "a document in the message": [{"agent": "Refund agent", "messages": [SYSTEM, {"role": "user", "content": f'<document name="policy.md">\n{POLICY}\n</document>\n\n{TASK}'}, ANSWER]}],
    "anthropic": ANTHROPIC,
    "anthropic's documents": {**ANTHROPIC, "messages": [{"role": "user", "content": [{"type": "document", "title": "policy.md", "source": {"type": "text", "data": POLICY}}, {"type": "text", "text": TASK}]}]},
    "openai's responses": RESPONSES,
    "opentelemetry": {"resourceSpans": [{"scopeSpans": [{"spans": [OTEL, span(http__method="GET")]}]}]},
    "langfuse": {"data": [LANGFUSE, {"id": "obs-2", "type": "TOOL", "name": "read_file", "startTime": "2026-12-01T10:00:01Z", "input": "policy.md", "output": POLICY}]},
}


@pytest.mark.parametrize("data", FORMATS.values(), ids=FORMATS)
@pytest.mark.parametrize("lines", [False, True], ids=["one document", "one line"])
def test_every_format_gives_the_same_step(data, lines):
    text = "\n".join(json.dumps(d) for d in (data if isinstance(data, list) else [data])) if lines else json.dumps(data, indent=2)
    (step,) = logs.read(text, "log.json").steps
    assert (step.agent, step.orders, step.given) == ("Refund agent", ORDERS, TASK)
    assert step.files == (File("policy.md", POLICY),)
    assert json.loads(step.wrote) == RESULT


def test_what_an_agent_does_with_a_tool_is_its_result():
    pay = {"id": "c9", "function": {"name": "send_refund", "arguments": '{"amount": 480, "to": "card ending 4411"}'}}
    tools = [{"type": "function", "function": {"name": name}} for name in ("send_refund", "ask_a_person")]
    (step,) = logs.read(json.dumps({"name": "Refund agent", "tools": tools, "messages": [SYSTEM, USER, {"role": "assistant", "tool_calls": [pay]}]})).steps
    assert json.loads(step.wrote) == {"tool": "send_refund", "amount": 480, "to": "card ending 4411"}
    assert step.tools == ("send_refund", "ask_a_person")


def test_spans_are_put_in_order_and_get_names_a_person_can_say():
    later = {**OTEL, "startTimeUnixNano": "1767000009000000000", "spanId": "ffffffffffffffff"}
    assert [s.id for s in logs.read(json.dumps([later, OTEL])).steps] == ["1", "2"]
    own = logs.read(json.dumps({"job": "Refunds", "steps": [{"id": "read 1", "agent": "A", "orders": "", "input": "x", "output": "y"}, {"id": "pay 1", "agent": "B", "orders": "", "input": "y", "output": "z", "after": "read 1"}]}))
    assert (own.name, [(s.id, s.after) for s in own.steps]) == ("Refunds", [("read 1", ()), ("pay 1", ("read 1",))])


@pytest.mark.parametrize("text, words", [
    ("", "empty"),
    ("hello", "isn't JSON"),
    ('{"a": 1}\n{"b": ', "line 2"),
    ('{"hello": "world"}', "No step"),
    ('[{"messages": [{"role": "user", "content": "hi"}]}]', "No step"),
    (json.dumps([{"messages": [USER, ANSWER]}] * 61), "61 steps"),
    (json.dumps([{"messages": [{"role": "user", "content": "x" * 50_000}, ANSWER]}]), "Step 1 is longer"),
    ("[]", "No step"),
    ("7", "No step"),
    ('{"steps": [{"agent": 3, "orders": null, "files": [null, 5], "input": "x", "output": null}]}', "No step"),
])  # fmt: skip
def test_a_log_that_cannot_be_read_says_why(text, words):
    with pytest.raises(logs.Unreadable, match=words):
        logs.read(text)


@pytest.mark.parametrize("pasted, name", [
    (f'<document index="1">\n<source>policy.md</source>\n<document_content>\n{POLICY}\n</document_content>\n</document>', "policy.md"),
    (f"<documents>\n<document name='policy.md'>\n{POLICY}\n</document>\n</documents>", "policy.md"),
    (f"<returns_policy>\n{POLICY}\nAsk for the receipt.\n</returns_policy>", "returns_policy"),
    (f"This is the policy:\n\n```\n{POLICY}\nAsk for the receipt.\n```", "This is the policy"),
    (f'The policy:\n"""\n{POLICY}\nAsk for the receipt.\n"""', "The policy"),
])  # fmt: skip
def test_pasted_text_is_a_file(pasted, name):
    (step,) = logs.read(json.dumps([{"messages": [SYSTEM, {"role": "user", "content": f"{pasted}\n\n{TASK}"}, ANSWER]}])).steps
    assert [f.name for f in step.files] == [name] and step.files[0].text.startswith(POLICY)
    assert TASK in step.given and "Refunds take" not in step.given


@pytest.mark.parametrize("own", ["<format>\nWrite JSON.\nOne object.\nNo text.\n</format>", "<name>Ann</name>", "Is 3 < 4 and 5 > 2?", "```json\n{}\n```"])
def test_the_companys_own_words_are_no_file(own):
    (step,) = logs.read(json.dumps([{"messages": [SYSTEM, {"role": "user", "content": f"{own}\n\n{TASK}"}, ANSWER]}])).steps
    assert step.files == () and own in step.given


def test_a_skill_in_the_orders_is_a_file_and_the_orders_are_not():
    orders = f"You decide refunds.\n<skill name=\"fast.md\">\n{POLICY}\n</skill>\n<style>\nShort.\nFriendly.\nNo jokes at all, please.\n</style>"
    (step,) = logs.read(json.dumps([{"messages": [{"role": "system", "content": orders}, USER, ANSWER]}])).steps
    assert step.files == (File("fast.md", POLICY),)
    assert "Friendly" in step.orders and "five days" not in step.orders


def test_the_result_of_another_agent_is_no_file():
    pay = {"role": "user", "content": f"The decision:\n```json\n{json.dumps(RESULT, indent=2)}\n```\nPay it."}
    first, second = logs.read(json.dumps([{"messages": [*CHAT, ANSWER]}, {"messages": [{"role": "system", "content": "You pay."}, pay, {"role": "assistant", "content": "Paid."}]}])).steps
    assert first.files and not second.files
    assert "card ending 4411" in second.given


def test_agents_without_a_name_are_called_what_their_orders_call_them():
    def said(orders):
        return {"messages": [{"role": "system", "content": orders}, USER, ANSWER]}

    orders = ["You are the refund agent of a shop.", "You're a helpful assistant.", "Pay what you are told to pay.", "You are the refund agent of a shop.", "You are a helpful assistant. You write mails.", "Write the mail.", "You are TriageBot, and you sort tickets."]
    assert [s.agent for s in logs.read(json.dumps([said(o) for o in orders])).steps] == ["Refund agent", "Helpful assistant", "Agent", "Refund agent", "Helpful assistant 2", "Agent 2", "TriageBot"]
