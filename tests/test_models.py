"""The model client against a pretend NVIDIA."""

import asyncio
import json
import time

import httpx
import pytest
from pydantic import BaseModel

from impostor.models import Models, NoModelAnswered, Pace


class Form(BaseModel):
    number: int


def answer(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 7}})


def client(handler) -> Models:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    return Models(http, ["main", "backup"], busy_wait=0, rest=60)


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
    models = Models(http, ["best", "good", "small", "weak"])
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
    models = Models(http, ["main"], slow=0.1, timeout=0.5)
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
    models = Models(http, ["main", "backup"], slow=0.05)
    reply = await asyncio.wait_for(models.ask([], Form, patient=True), 2)
    assert (reply.model, sent, models.twice) == ("main", ["main", "main"], 1), "the same model answers, so the agent stays the same"


async def test_in_a_hurry_a_silent_model_costs_a_short_wait():
    async def handler(request):
        if json.loads(request.content)["model"] != "small":
            await asyncio.sleep(30)
        return answer('{"number": 4}')

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://example.test/v1")
    models, began = Models(http, ["best", "good", "small", "weak"], slow=0.1, timeout=5, rest=0), time.monotonic()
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
    models = Models(http, list(seconds), late=0.1, slow=1, timeout=3)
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
    models, told, began = Models(http, ["main", "backup"], slow=0.15, timeout=0.2), [], time.monotonic()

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
