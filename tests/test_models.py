"""The model client against pretend AI services."""

import asyncio
import json
import time

import httpx
import pytest
from pydantic import BaseModel

from impostor.hosts import open_models, seats
from impostor.models import Host, Models, NoModelAnswered, Pace, Seat


class Form(BaseModel):
    number: int


def answer(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 7}})


def on_one_host(http: httpx.AsyncClient, names) -> list[Seat]:
    host = Host(http)
    return [Seat(host, name) for name in names]


def client(handler, **options) -> Models:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    return Models(on_one_host(http, ["main", "backup"]), **{"busy_wait": 0, "rest": 60, **options})


async def test_a_good_answer():
    reply = await client(lambda request: answer('{"number": 4}')).ask([], Form)
    assert (reply.form.number, reply.model, reply.tokens) == (4, "main", 7)


def busy_for(times: int):
    """The main model turns the first few calls away."""
    turned_away = []

    def handler(request):
        if json.loads(request.content)["model"] == "main" and len(turned_away) < times:
            turned_away.append(1)
            return httpx.Response(429)
        return answer('{"number": 4}')

    return handler


async def test_who_can_wait_waits_for_a_busy_model_and_the_others_move_on():
    models = client(busy_for(2))
    assert (await models.ask([], Form)).model == "backup"
    assert (models.calls, models.busy) == (2, 1), "one refusal is enough to move on"
    models = client(busy_for(8))
    assert (await models.ask([], Form, patient=True)).model == "main"
    assert (models.calls, models.busy) == (9, 8)


async def test_a_busy_model_is_left_alone_for_longer_each_time():
    models = client(busy_for(0))
    models.busy_wait = 1.5
    assert [models._turned_away("main") for _ in range(5)] == [1.5, 3, 4, 4, 4], "who can wait asks again soon"
    assert 19 < models.health["main"].busy_until - time.monotonic() <= 20, "the others stay away for longer"
    assert (models.order(), models.order(patient=True)) == (["backup", "main"], ["main", "backup"])
    models._worked("main", 2)
    assert models.order() == ["main", "backup"]
    assert models._turned_away("main") == 1.5


async def test_in_a_hurry_the_quickest_backup_is_asked_first():
    http = httpx.AsyncClient(transport=httpx.MockTransport(busy_for(0)), base_url="https://example.test/v1")
    models = Models(on_one_host(http, ["best", "good", "small", "weak"]))
    for name, seconds in (("best", 3), ("good", 12), ("small", 2), ("weak", 1)):
        models._worked(name, seconds)
    assert models.order() == ["best", "small", "good", "weak"]
    assert models.order(patient=True) == ["best", "good", "small", "weak"]


async def test_a_short_overload_of_every_model_does_not_end_a_round():
    seen = []

    def handler(request):
        seen.append(1)
        return httpx.Response(429) if len(seen) < 10 else answer('{"number": 4}')

    assert (await client(handler).ask([], Form)).form.number == 4


async def test_a_model_that_is_slow_today_gets_more_time():
    sent = []

    async def handler(request):
        sent.append(1)
        await asyncio.sleep(0.12)
        return answer('{"number": 4}')

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    models = Models(on_one_host(http, ["main"]), slow=0.1, timeout=0.5)
    await models.ask([], Form, patient=True)
    assert len(sent) == 2, "the first answer seems late, so the call is sent again"
    await models.ask([], Form, patient=True)
    assert len(sent) == 3, "now this is known to be its usual speed"


async def test_a_wrong_form_is_asked_again_with_the_reason():
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["messages"])
        return answer('{"number": "many"}') if len(asked) == 1 else answer('{"number": 4}')

    assert (await client(handler).ask([{"role": "user", "content": "how many?"}], Form)).model == "main"
    assert "not in the right form" in asked[1][-1]["content"]
    assert "number" in asked[1][-1]["content"]


@pytest.mark.parametrize("cut", [{"content": None, "reasoning_content": "Let me think about"}, {"content": "<think>Let me"}, {"content": ""}])
async def test_a_model_that_thinks_first_gets_more_room_and_keeps_it(cut):
    asked = []

    def handler(request):
        asked.append(json.loads(request.content))
        if asked[-1]["max_tokens"] < 2000:
            return httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": cut}]})
        return answer('{"number": 4}')

    models = client(handler, room_to_think=8)
    for _ in range(2):
        assert (await models.ask([{"role": "user", "content": "how many?"}], Form)).model == "main"
    assert [a["max_tokens"] for a in asked] == [900, 7200, 7200]
    assert all(len(a["messages"]) == 1 for a in asked), "it wasn't a wrong answer, so nobody complains"


@pytest.mark.parametrize("said, room", [({"content": '{"number": 1111111'}, 8), ({"content": None, "reasoning_content": "Let me"}, 1)], ids=["it never ends", "the demo has backups"])
async def test_nobody_else_is_given_more_room(said, room):
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": said}]})

    with pytest.raises(NoModelAnswered):
        await client(handler, room_to_think=room).ask([], Form)
    assert set(asked) == {900}


async def test_a_companys_own_ai_is_asked_again_at_once_after_a_failure():
    asked, env = [], {"AI_URL": "http://localhost:11434/v1", "AI_MODEL": "llama4"}

    def handler(request):
        asked.append(1)
        return httpx.Response(500) if len(asked) < 3 else answer('{"number": 4}')

    async with open_models(env) as models:
        assert models.slow > 60 and models.room_to_think > 1, "it can be slow, and think first"
        models.seats[models.chain[0]].host.client._transport = httpx.MockTransport(handler)
        with pytest.raises(NoModelAnswered):
            await models.ask([], Form)
        assert (await models.ask([], Form)).form.number == 4, "there is no other one to ask, so it doesn't get a rest"
    async with open_models({"NVIDIA_API_KEY": "n"}) as models:
        assert (models.slow, models.rest, models.room_to_think) == (8, 10, 1)


@pytest.mark.parametrize("text", ['<think>\nFour? {"number": 5}?\n</think>\n\n{"number": 4}', '```json\n{"number": 4}\n```', ' {"number": 4}\n'])
async def test_thoughts_or_a_fence_around_the_answer_do_no_harm(text):
    asked = []
    reply = await client(lambda request: asked.append(1) or answer(text)).ask([], Form)
    assert (reply.form.number, len(asked)) == (4, 1)


async def test_a_silent_model_is_replaced_and_rests():
    asked, told = [], []

    def handler(request):
        name = json.loads(request.content)["model"]
        asked.append(name)
        if name == "main":
            raise httpx.ReadTimeout("slow")
        return answer('{"number": 4}')

    async def trouble(model, what):
        told.append((model, what))

    models = client(handler)
    assert (await models.ask([], Form, trouble=trouble)).model == "backup"
    assert (await models.ask([], Form, trouble=trouble)).model == "backup"
    assert asked == ["main", "backup", "backup"], "the silent model costs one wait, not one per call"
    assert told == [("main", "no answer in time")]


async def test_a_call_that_hangs_is_sent_a_second_time():
    sent = []

    async def handler(request):
        sent.append(json.loads(request.content)["model"])
        if len(sent) == 1:
            await asyncio.sleep(30)
        return answer('{"number": 4}')

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    models = Models(on_one_host(http, ["main", "backup"]), slow=0.05)
    reply = await asyncio.wait_for(models.ask([], Form, patient=True), 2)
    assert (reply.model, sent, models.twice) == ("main", ["main", "main"], 1), "the same model answers, so the agent stays the same"


async def test_in_a_hurry_a_silent_model_costs_a_short_wait():
    async def handler(request):
        if json.loads(request.content)["model"] != "small":
            await asyncio.sleep(30)
        return answer('{"number": 4}')

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    models, began = Models(on_one_host(http, ["best", "good", "small", "weak"]), slow=0.1, timeout=5, rest=0), time.monotonic()
    assert (await models.ask([], Form)).model == "small"
    assert 0.2 <= time.monotonic() - began < 0.4
    assert models.order() == ["best", "small", "weak", "good"], "good has never answered, so it doesn't pass for a quick one"


def answers_after(**seconds) -> Models:
    """Each model takes this long."""

    async def handler(request):
        name = json.loads(request.content)["model"]
        asked.append(name)
        await asyncio.sleep(seconds[name])
        return answer('{"number": 4}')

    asked: list[str] = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    models = Models(on_one_host(http, list(seconds)), late=0.1, slow=1, timeout=3)
    models.asked = asked
    return models


async def test_the_next_model_is_asked_before_the_first_one_has_given_up():
    models, told, began = answers_after(best=30, good=0.1), [], time.monotonic()

    async def trouble(model, what):
        told.append((model, what))

    assert (await models.ask([], Form, trouble=trouble)).model == "good"
    assert time.monotonic() - began < 0.4, "and not only after a second"
    assert told == [("best", "no answer in time")], "it was asked first and was overtaken"
    assert models.order() == ["good", "best"], "so it rests"


async def test_a_late_answer_still_counts():
    models, told = answers_after(best=0.2, good=30), []

    async def trouble(model, what):
        told.append(model)

    assert (await models.ask([], Form, trouble=trouble)).model == "best"
    assert (models.asked, told, models.health["good"].failures) == (["best", "good"], [], 0), "good had no time to answer, so nobody blames it"


async def test_a_patient_caller_never_asks_two_models_at_once():
    models = answers_after(best=0.3, good=0)
    assert (await models.ask([], Form, patient=True)).model == "best"
    assert set(models.asked) == {"best"}


async def test_patience_is_only_for_the_model_that_is_needed():
    """A real round: a test waited 22 seconds for the suspect's own model, and then 39 more for a substitute."""
    models = answers_after(suspect=30, slow=30, good=0)
    models.timeout, models.slow = 0.4, 0.2
    assert (await models.ask([], Form, patient=True, prefer="suspect")).model == "good"
    assert models.asked == ["suspect", "suspect", "slow", "good"], "only the suspect's model gets a second request"


async def test_if_nobody_answered_everybody_gets_patience():
    """Then it's a busy spell, and the second time through the chain waits for it to end."""
    calls = []

    def handler(request):
        calls.append(json.loads(request.content)["model"])
        return httpx.Response(429) if calls[-1] == "main" or calls.count("backup") < 4 else answer('{"number": 4}')

    models = client(handler)
    models.busy_wait, models.patience = 0.001, 0.05
    assert (await models.ask([], Form, patient=True, prefer="main")).model == "backup"
    first, last = calls.index("backup"), len(calls) - 1
    assert calls[first + 1] == "main" and calls[last - 2 :] == ["backup"] * 3, "one try, then the whole chain again, now with patience for both"


async def test_the_model_to_avoid_is_only_asked_if_the_others_failed():
    models = answers_after(suspect=0, other=0.3)
    assert (await models.ask([], Form, avoid="suspect")).model == "other"
    assert models.asked == ["other"]


async def test_the_last_calls_of_a_minute_are_not_spent_on_seconds():
    models = answers_after(best=0.3, good=0)
    models.pace["good"].sent.extend([time.monotonic()] * (models.pace["good"].limit - 5))
    assert (await models.ask([], Form)).model == "best"
    assert models.asked == ["best"]


async def test_every_model_has_its_own_pace():
    models = answers_after(best=0, good=0)
    models.pace["best"].sent.extend([time.monotonic()] * models.pace["best"].limit)
    assert (await asyncio.wait_for(models.ask([], Form, avoid="best"), 1)).model == "good", "best has to wait a minute, good doesn't"


async def test_the_wait_for_a_turn_is_not_counted_as_answer_time():
    models = answers_after(best=0.05)
    models.pace["best"] = Pace(1, window=0.4)
    replies = [await models.ask([], Form) for _ in range(2)]
    assert all(reply.seconds < 0.2 for reply in replies), [reply.seconds for reply in replies]


async def test_a_model_nobody_knows_yet_is_tried_by_one_caller_at_a_time():
    """At the start of a round three agents ask at once. A dead model shouldn't cost all three of them a wait."""
    models = answers_after(best=0.01, dead=30, good=0.01, weak=0.01)
    models.health["best"].busy_until = time.monotonic() + 30
    replies = await asyncio.gather(*(models.ask([], Form) for _ in range(3)))
    assert models.asked[:3] == ["dead", "good", "weak"]
    assert [reply.model for reply in replies] == ["good", "good", "weak"] and models.asked.count("dead") == 1


async def test_a_model_that_has_only_failed_so_far_gets_one_short_try_from_everybody():
    async def handler(request):
        if json.loads(request.content)["model"] == "main":
            await asyncio.sleep(5)
        return answer('{"number": 4}')

    models = client(handler)
    models.timeout, models.slow = 0.6, 0.1
    waits = []
    for _ in range(2):
        models.health["main"].rest_until = 0
        began = time.monotonic()
        assert (await models.ask([], Form, patient=True)).model == "backup"
        waits.append(time.monotonic() - began)
    assert waits[0] > 0.55 and waits[1] < 0.3, "the first time it gets the whole wait, the next time a short one"
    assert models.twice == 1


async def test_a_model_that_is_down_costs_one_wait_and_not_two():
    async def handler(request):
        if json.loads(request.content)["model"] == "main":
            await asyncio.sleep(30)
        return answer('{"number": 4}')

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    models, told, began = Models(on_one_host(http, ["main", "backup"]), slow=0.15, timeout=0.2), [], time.monotonic()

    async def trouble(model, what):
        told.append((model, what))

    assert (await models.ask([], Form, trouble=trouble, patient=True)).model == "backup"
    assert told == [("main", "no answer in time")]
    assert 0.2 <= time.monotonic() - began < 0.33, "the second try doesn't start a new wait"


async def test_who_is_asked_first():
    models = client(lambda request: answer('{"number": 4}'))
    assert models.order() == ["main", "backup"]
    assert models.order(avoid="main") == ["backup", "main"], "the second clean copy runs on another model than the suspect"
    models._failed("main", ValueError())
    assert models.order() == models.order(patient=True) == ["backup", "main"]
    assert models.order(avoid="backup") == ["backup", "main"], "with one model left, that one does it"
    assert models.order(prefer="main") == ["main", "backup"], "a suspect is asked on the model it had, even if that one rests"


async def test_nobody_answers():
    with pytest.raises(NoModelAnswered):
        await client(lambda request: httpx.Response(503)).ask([], Form)


async def test_the_pace_is_kept():

    pace = Pace(3, window=0.2)
    began = time.monotonic()
    for _ in range(7):
        await pace.turn()
    assert 0.4 <= time.monotonic() - began < 1.0


# ---------- one model on two services ----------


def two_services(adaption, nvidia, **options) -> Models:
    """The same model on both, and a backup on the second. Adaption's limit counts for all its models together."""

    def http(handler):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")

    a, n = Host(http(adaption), "Adaption", 3, shared=True, no_thinking={"reasoning_effort": "none"}), Host(http(nvidia), "NVIDIA", 5)
    return Models([Seat(a, "qwen"), Seat(n, "qwen/qwen"), Seat(a, "deepseek"), Seat(n, "nvidia/small")], busy_wait=0.01, **options)


def fine(request):
    return answer('{"number": 4}')


async def test_when_one_service_is_full_the_same_model_answers_on_the_other():
    models = two_services(fine, fine)
    replies = await asyncio.wait_for(asyncio.gather(*(models.ask([], Form) for _ in range(8))), 2)
    assert [r.model for r in replies] == ["qwen"] * 8, "eight at once, and nobody waits a minute"
    assert [r.host for r in replies].count("Adaption") == 3 and models.sent_to == {"qwen on Adaption": 3, "qwen on NVIDIA": 5}
    assert models.order()[0] == "small on NVIDIA", "both seats are full now, and Adaption's limit counts for deepseek too"


async def test_a_patient_caller_tries_every_seat_of_its_model_before_it_waits():
    models, began = two_services(lambda request: httpx.Response(429), fine), time.monotonic()
    reply = await models.ask([], Form, patient=True, prefer="qwen")
    assert (reply.model, reply.host, models.calls) == ("qwen", "NVIDIA", 2)
    assert time.monotonic() - began < 0.1


async def test_a_late_answer_on_one_service_is_asked_for_on_the_other():
    async def hangs(request):
        await asyncio.sleep(30)

    reply = await asyncio.wait_for(two_services(hangs, fine, late=0.05).ask([], Form, patient=True, prefer="qwen"), 1)
    assert (reply.model, reply.host) == ("qwen", "NVIDIA"), "it is the same model, so the comparison is still fair"


async def test_a_service_can_say_when_to_come_back():
    models = two_services(lambda request: httpx.Response(429, headers={"retry-after": "30"}), fine)
    await models.ask([], Form)
    for seat in ("qwen on Adaption", "deepseek on Adaption"):
        assert 29 < models.health[seat].busy_until - time.monotonic() <= 30, "its limit is shared, so the other model there is busy too"


async def test_every_service_gets_the_request_the_way_it_wants_it():
    seen = {}

    def note(name):
        def handler(request):
            seen[name] = json.loads(request.content)
            return fine(request)

        return handler

    models = two_services(note("adaption"), note("nvidia"))
    for avoid in (None, "nobody"):
        await models.ask([], Form, avoid=avoid)
        models.pace["qwen on Adaption"].sent.extend([time.monotonic()] * 3)
    assert (seen["adaption"]["model"], seen["adaption"]["reasoning_effort"]) == ("qwen", "none")
    assert (seen["nvidia"]["model"], seen["nvidia"]["chat_template_kwargs"]) == ("qwen/qwen", {"enable_thinking": False})


@pytest.mark.parametrize("env, first, count", [
    ({"ADAPTION_API_KEY": "a", "NVIDIA_API_KEY": "n"}, "qwen4-35b-a3b on Adaption", 7),
    ({"NVIDIA_API_KEY": "n"}, "qwen4-35b-a3b on NVIDIA", 4),
    ({"ADAPTION_API_KEY": "a", "NVIDIA_API_KEY": ""}, "qwen4-35b-a3b on Adaption", 3),
    ({"NVIDIA_API_KEY": "n", "AI_URL": "http://localhost:11434/v1/", "AI_MODEL": "llama4, qwen4"}, "llama4 on your own", 2),
])  # fmt: skip
async def test_the_keys_decide_which_models_there_are(env, first, count):
    async with open_models(env) as models:
        assert (models.chain[0], len(models.chain)) == (first, count)


def test_a_company_can_add_its_own_setting_to_every_question():
    env = {"AI_URL": "http://localhost:11434/v1", "AI_MODEL": "qwen4", "AI_MORE": '{"reasoning_effort": "none"}'}
    assert seats(env)[0][1].no_thinking == {"reasoning_effort": "none"}
    for wrong in ("none", "[1]"):
        with pytest.raises(SystemExit, match="AI_MORE has to be JSON"):
            seats(env | {"AI_MORE": wrong})


def test_without_a_key_there_is_no_model():
    assert seats({"NVIDIA_API_KEY": "", "AI_URL": "http://localhost:11434/v1"}) == []
