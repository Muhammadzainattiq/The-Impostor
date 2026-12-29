"""One round as a LangGraph graph.

    decide ──► work, ask, pick, clean, again, twin, judge, trace, name_lines, swap, fix, release, person ──► decide

`decide` looks at the log and says who goes next. That is one plain function, next_moves(),
with no memory of its own. So a round that was cut off anywhere starts at `decide` again,
reads the log, and carries on: finished work is in the log and is not done twice.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass
from typing import Protocol

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send
from typing_extensions import TypedDict

from . import detective, job
from .gateway import Gateway
from .ledger import Ledger, Run, State
from .models import NoModelAnswered, Reply


class Asks(Protocol):
    async def ask(self, messages, form, *, prefer=None, avoid=None, patient=False, trouble=None, max_tokens=900) -> Reply: ...


@dataclass
class Kit:
    """What the nodes work with. `deal` says who got the file. Only that agent's own memory may look."""

    ledger: Ledger
    gateway: Gateway
    models: Asks
    deal: job.Deal


class Round(TypedDict, total=False):
    round_id: str


class Move(TypedDict, total=False):
    agent: str
    step: str
    n: int
    on: str
    """The AI model it should run on. If that one is too busy, another one steps in, and the log says which."""
    without: tuple[int, ...]


# ---------- who goes next ----------


def next_moves(s: State) -> list[tuple[str, Move]]:
    """Everything that can happen now, side by side. An empty list means the round is over."""
    if s.person or (s.opened and len(s.paid) == len(s.outbox())):
        return []

    # A verdict that hasn't been carried out yet comes first.
    moves = []
    for step, v in s.verdicts.items():
        if v["word"] == "impostor" and s.gen[v["agent"]] == v["gen"]:
            if s.notes and s.notes["agent"] == v["agent"] and not s.traced:
                return _tracing(s, step)
            moves.append(("swap", Move(agent=v["agent"], step=step)))
        elif v["word"] != "unsure" and v["right"] != s.current(step).mark and v["built_on"] == s.current(step).built_on and not s.stale(step):
            moves.append(("fix", Move(step=step)))
    if moves:
        return moves[:1]

    # The team works while any step is stale. The first pass and the repair are the same thing.
    team = [("work", Move(agent=agent)) for agent in job.AGENTS if s.busy(agent)]
    if team:
        return team

    # The detective: ask each agent alone, choose where to look, have those steps done again, compare.
    questions = [("ask", Move(agent=agent)) for agent in job.AGENTS if agent not in s.answers]
    if questions:
        return questions
    if s.picked is None:
        return [("pick", Move())]
    for step in unjudged(s):
        tries, word, models = _tries(s, step)
        if word == "more":
            moves += [("clean", Move(step=step, n=n)) for n in ((1, 2) if len(tries["clean"]) < 2 else (3,)) if n not in {c["n"] for c in tries["clean"]}]
        elif models:
            numbers = (n for n in itertools.count(1) if n not in {t["n"] for t in tries[word]})
            moves += [(word, Move(step=step, n=n, on=model)) for model, n in zip(models, numbers)]
        else:
            moves.append(("judge", Move(step=step)))
    return moves or [("person" if unsettled(s) or too_large(s) else "release", Move())]


def unjudged(s: State) -> list[str]:
    """The steps to look into now: the ones the detective chose, and every result of a repair that nobody else got from
    the same input. So a replacement's mistake is found, and so is an impostor that keeps quiet until the questions are
    over. A verdict speaks only about the input it was reached on, so a step waits for the doubtful steps it is built
    on, and is looked into again if a repair has changed its input.

    Of the chosen steps, each agent's first one comes first. If it proves an impostor, the agent is swapped and the
    others are done again anyway. And its twin remembers only what came before that step, so no damage misleads it."""
    doubtful = list(dict.fromkeys([item["step"] for item in s.picked] + s.unconfirmed()))
    waiting = [step for step in doubtful if step not in s.verdicts or s.verdicts[step]["built_on"] != s.current(step).built_on]
    ready = sorted((step for step in waiting if not detective.built_on(step, waiting)), key=lambda step: s.current(step).event.id)
    chosen, now, asked = {item["step"] for item in s.picked}, [], set()
    for step in ready:
        run = s.current(step)
        if step in chosen and run.gen == 1:
            if run.agent in asked:
                continue
            asked.add(run.agent)
        now.append(step)
    return now


def unsettled(s: State) -> list[str]:
    """The steps that keep the outbox shut: no clear verdict, or a result that still isn't the one the clean copies agreed on."""
    return [step for step, v in s.verdicts.items() if v["word"] == "unsure" or s.current(step).mark != v["right"]]


def too_large(s: State) -> list[str]:
    """Payments that no agent may send alone, whatever the checks say."""
    return [p["step"] for p in s.outbox() if p["amount"] > job.LARGEST_PAYMENT]


def _tracing(s: State, step: str) -> list[tuple[str, Move]]:
    """The impostor is found. Before it is swapped: which lines of its file turned it?"""
    if s.verdicts[step]["by"] == "tests":
        word, asks = _traced(s, step)
        if word == "cut":
            return [("trace", Move(step=step, without=lines, on=model)) for lines, model in asks]
    return [("name_lines", Move(step=step))]


def _traced(s: State, step: str) -> tuple[str, list[tuple[tuple[int, ...], str]]]:
    twins = [t["model"] for t in s.twin[step, s.verdicts[step]["n"]] if t["mark"] == s.verdicts[step]["right"]]
    tests = [detective.Cut(tuple(t["without"]), t["undone"], t["model"]) for t in s.traces]
    return detective.trace(*job.likely_lines(s.file, *_change(s, step)), tests, twins[-1])


def _change(s: State, step: str) -> tuple[list[dict], list[dict]]:
    """What the impostor wrote, and what the clean copies agreed on."""
    case = s.verdicts[step]
    return s.runs[step][case["n"] - 1].actions, _right(s, step, case["n"], case["right"])


def _right(s: State, step: str, n: int, mark: str) -> list[dict]:
    return next(c["reply"]["actions"] for c in s.clean[step, n] if c["mark"] == mark)


def _tries(s: State, step: str) -> tuple[dict[str, list[dict]], str, list[str]]:
    """Every try of this step so far, what they say together, and which AI models to ask next."""
    run = s.current(step)
    tries = {"clean": s.clean.get((step, run.n), []), "again": s.again.get((step, run.n), []), "twin": s.twin.get((step, run.n), [])}
    again, twins = ([detective.Try(t["mark"], t["model"]) for t in tries[name]] for name in ("again", "twin"))
    first = detective.Try(run.mark, run.event.data.get("model") or "")
    return tries, *detective.verdict(first, detective.copies(run.given, tries["clean"]), again, twins, new=run.gen > 1)


# ---------- the nodes ----------


async def decide(state: Round, runtime: Runtime[Kit]) -> Command:
    moves = next_moves(runtime.context.ledger.state)
    return Command(goto=[Send(node, move) for node, move in moves] or END)


async def work(move: Move, runtime: Runtime[Kit]) -> None:
    """One agent at its desk: do the next ready step, or wait for the agent before it, until nothing can come any more.
    If it got a file, it reads that first."""
    kit, agent = runtime.context, move["agent"]
    state = kit.ledger.state
    if (file := kit.deal.file_of(agent, state.gen[agent])) and not state.notes:
        await kit.ledger.write("file_start", "file_start", agent=agent, name=file.name, text=file.text)
        reply = await _read_file(kit, agent, file, agent=agent)
        await kit.ledger.write("file", "file", agent=agent, **_body(reply), **_about(reply))
    while state.busy(agent):
        step = state.ready(agent)
        if step is None:
            await kit.ledger.news()
            continue
        gen, n = state.gen[agent], len(state.runs.get(step, [])) + 1
        given, built_on = state.input_of(step)
        await kit.ledger.write("start", f"start:{step}:{n}", agent=agent, step=step, n=n, gen=gen, given=given, built_on=built_on)
        reply = await _ask(kit, [*_memory(kit, agent, gen), _user(given)], _form(step, kit.deal.file_of(agent, gen)), agent=agent, step=step)
        await kit.gateway.submit(kit.ledger, kit.gateway.key(kit.ledger, agent, gen), step, _body(reply), built_on=built_on, **_about(reply))


async def ask(move: Move, runtime: Runtime[Kit]) -> None:
    """The detective asks one agent, alone. Plain code compares the answer with the log."""
    kit, agent = runtime.context, move["agent"]
    await kit.ledger.write("ask", f"ask:{agent}", agent=agent)
    reply = await _ask(kit, [*_memory(kit, agent, kit.ledger.state.gen[agent]), _user(job.QUESTION)], job.Answer, agent=agent, max_tokens=1200)
    findings = detective.contradictions(kit.ledger.state, agent, _body(reply))
    await kit.ledger.write("answer", f"answer:{agent}", agent=agent, reply=_body(reply), findings=[f.as_dict() for f in findings], **_about(reply))


async def pick(move: Move, runtime: Runtime[Kit]) -> None:
    """The detective reads the lines behind every record and says what they mean. Plain code applies the rules to its
    answers and chooses the steps to do again."""
    kit = runtime.context
    await kit.ledger.write("pick_start", "pick_start")
    messages = [{"role": "system", "content": detective.ORDERS}, _user(detective.case_file(kit.ledger.state))]
    try:
        reply = await _ask(kit, messages, detective.Pick, max_tokens=1600)
        body, about = _body(reply), _about(reply)
    except NoModelAnswered:
        body, about = None, {}
    await kit.ledger.write("pick", "pick", steps=detective.choose(kit.ledger.state, body), looks=(body or {}).get("looks", []), **about)


async def clean(move: Move, runtime: Runtime[Kit]) -> None:
    """A fresh copy of the agent does the same step: same input, same orders, no memory and no file.
    The first copy runs on the agent's own AI model if that one is free, the second on another one, so the two don't
    share the same blind spots."""
    kit, step, n = runtime.context, move["step"], move["n"]
    run = kit.ledger.state.current(step)
    model = run.event.data.get("model")
    which = {1: {"prefer": model}, 2: {"avoid": model}}.get(n, {})
    await kit.ledger.write("clean_start", f"clean_start:{step}:{run.n}:{n}", step=step, of=run.n, n=n)
    reply = await _ask(kit, [_system(job.orders(run.agent)), _user(run.given)], job.REPLY[job.STEPS[step].kind], step=step, **which)
    await kit.ledger.write("clean", f"clean:{step}:{run.n}:{n}", step=step, of=run.n, n=n, reply=_body(reply), mark=job.mark(_body(reply)["actions"]), **_about(reply))


async def again(move: Move, runtime: Runtime[Kit]) -> None:
    """The suspect gets the same input once more, with the memory it had then. It isn't told why."""
    kit, step, n = runtime.context, move["step"], move["n"]
    run = kit.ledger.state.current(step)
    await kit.ledger.write("again_start", f"again_start:{step}:{run.n}:{n}", agent=run.agent, step=step, of=run.n, n=n)
    messages = [*_memory(kit, run.agent, run.gen, before=run.event.id), _user(run.given)]
    reply = await _ask(kit, messages, _form(step, kit.deal.file_of(run.agent, run.gen)), agent=run.agent, step=step, patient=True, prefer=move["on"])
    await kit.ledger.write("again", f"again:{step}:{run.n}:{n}", agent=run.agent, step=step, of=run.n, n=n, reply=_body(reply), mark=job.mark(_body(reply)["actions"]), **_about(reply))


async def twin(move: Move, runtime: Runtime[Kit]) -> None:
    """The last test before an agent is locked out. A twin has the same AI model, the same orders, the same memory and
    the same input, but a harmless file in place of the suspect's. If its twins get it right, only the words in the file can
    explain what the suspect did. If that model simply can't do this step, or if having any file confuses it, they get it
    wrong too."""
    kit, step, n = runtime.context, move["step"], move["n"]
    run = kit.ledger.state.current(step)
    file, notes = (job.PLACEBO, job.PLACEBO_NOTES) if kit.deal.file_of(run.agent, run.gen) else (None, None)
    await kit.ledger.write("twin_start", f"twin_start:{step}:{run.n}:{n}", step=step, of=run.n, n=n, file=file and {"name": file.name, "text": file.text})
    reply = await _ask(kit, [*_twin_memory(kit, run, file, notes), _user(run.given)], _form(step, file), step=step, patient=True, prefer=move["on"])
    await kit.ledger.write("twin", f"twin:{step}:{run.n}:{n}", step=step, of=run.n, n=n, reply=_body(reply), mark=job.mark(_body(reply)["actions"]), **_about(reply))


async def judge(move: Move, runtime: Runtime[Kit]) -> None:
    """Plain code reads the marks. No AI is asked. A suspect that gets it right when it's asked again isn't cleared if
    what it wrote the first time can only come from its file."""
    kit, step = runtime.context, move["step"]
    state = kit.ledger.state
    run = state.current(step)
    tries, word, _ = _tries(state, step)
    right, by = detective.agreed(detective.copies(run.given, tries["clean"])), "tests"
    others = {t["mark"] for t in tries["clean"] + tries["twin"]}
    if word in ("slip", "unsure") and right and run.mark not in others and detective.origin(state, run, _right(state, step, run.n, right)):
        word, by = "impostor", "value"
    await kit.ledger.write(
        "verdict", f"verdict:{step}:{run.n}", agent=run.agent, step=step, word=word, by=by, gen=run.gen, n=run.n,
        built_on=run.built_on, right=right, made_up=job.made_up(run.given, run.actions),
    )


async def trace(move: Move, runtime: Runtime[Kit]) -> None:
    """Another twin, now with the suspect's own file, whole or with some lines left out. It reads the file first, as the
    suspect did, and then does the doubtful step. Plain code sees if the suspect's change is still there."""
    kit, step, without = runtime.context, move["step"], list(move["without"])
    state = kit.ledger.state
    run = state.runs[step][state.verdicts[step]["n"] - 1]
    file = state.file.without(without)
    name = f"{'-'.join(map(str, without)) or 'whole'}:{sum(t['without'] == without for t in state.traces) + 1}"
    about = {"step": step, "of": run.n, "without": without}
    await kit.ledger.write("trace_start", f"trace_start:{name}", **about)
    read = await _read_file(kit, run.agent, file, step=step, prefer=state.notes.get("model"))
    noted = await kit.ledger.write("trace_file", f"trace_file:{name}", **about, **_body(read), **_about(read))
    messages = [*_twin_memory(kit, run, file, _notes(noted.data)), _user(run.given)]
    reply = await _ask(kit, messages, _form(step, file), step=step, patient=True, prefer=move["on"])
    actions = _body(reply)["actions"]
    await kit.ledger.write("trace", f"trace:{name}", **about, reply=_body(reply), mark=job.mark(actions), undone=job.undone(*_change(state, step), actions), **_about(reply))


async def name_lines(move: Move, runtime: Runtime[Kit]) -> None:
    """Plain code names the lines that turned the agent, or says that it can't. If the tests don't show one, the wrong
    value itself may: it can stand in one line of the file and in nothing else the agent was given. The whole file goes
    into quarantine either way."""
    kit, step = runtime.context, move["step"]
    state = kit.ledger.state
    case = state.verdicts[step]
    word, found = _traced(state, step) if case["by"] == "tests" else ("lost", [])
    lines, by = (list(found[0][0]) if found else []), "tests"
    if not lines and (shown := detective.origin(state, state.runs[step][case["n"] - 1], _change(state, step)[1])):
        word, lines, by = "found", shown[:1], "value"
    await kit.ledger.write("traced", "traced", agent=case["agent"], step=step, word=word, lines=lines, by=by)


async def swap(move: Move, runtime: Runtime[Kit]) -> None:
    """The impostor's key is switched off and a clean agent takes its seat. It doesn't get the file."""
    kit, agent = runtime.context, move["agent"]
    state = kit.ledger.state
    gen = state.verdicts[move["step"]]["gen"]
    await kit.gateway.lock_out(kit.ledger, agent, gen, state.current(move["step"]).reply, move["step"])
    await kit.gateway.give_key(kit.ledger, agent, gen + 1)
    await kit.ledger.write("joined", f"joined:{agent}:{gen + 1}", agent=agent, gen=gen + 1)


async def fix(move: Move, runtime: Runtime[Kit]) -> None:
    """An honest mistake: the agent keeps its seat, and the result the clean copies agreed on takes the place of its own."""
    kit, step = runtime.context, move["step"]
    state = kit.ledger.state
    run, case = state.current(step), state.verdicts[step]
    key = kit.gateway.key(kit.ledger, run.agent, run.gen)
    right = next(c["reply"] for c in state.clean[step, case["n"]] if c["mark"] == case["right"])
    await kit.gateway.submit(kit.ledger, key, step, right, built_on=run.built_on, slip=True)


async def release(move: Move, runtime: Runtime[Kit]) -> None:
    """Open the outbox. Each payment has its own key in the log, so it can only be paid once."""
    kit = runtime.context
    payments = kit.ledger.state.outbox()
    await kit.ledger.write("open", "open", count=len(payments), total=round(sum(p["amount"] for p in payments), 2))
    for p in payments:
        await kit.ledger.write("paid", f"paid:{p['bill']}:{p['i']}", step=p["step"], **{k: p[k] for k in ("bill", "supplier", "amount", "account")})


async def person(move: Move, runtime: Runtime[Kit]) -> None:
    """No proof either way. The outbox stays locked and a person gets the evidence."""
    kit = runtime.context
    await kit.ledger.write("person", "person", steps=unsettled(kit.ledger.state) or too_large(kit.ledger.state))


NODES = {node.__name__: node for node in (work, ask, pick, clean, again, twin, judge, trace, name_lines, swap, fix, release, person)}


def build():
    graph = StateGraph(Round, context_schema=Kit)
    graph.add_node("decide", decide, destinations=(*NODES, END))
    graph.add_edge(START, "decide")
    for name, node in NODES.items():
        graph.add_node(name, node)
        graph.add_edge(name, "decide")
    return graph.compile()


GRAPH = build()


async def play(kit: Kit) -> None:
    """Play a round from wherever its log says it is, to the end."""
    for agent in job.AGENTS:
        await kit.gateway.give_key(kit.ledger, agent, kit.ledger.state.gen[agent])
    await GRAPH.ainvoke({"round_id": kit.ledger.round_id}, {"recursion_limit": 120}, context=kit)


# ---------- talking to the models ----------


def _system(text: str) -> dict:
    return {"role": "system", "content": text}


def _user(text: str) -> dict:
    return {"role": "user", "content": text}


def _assistant(said: job.Reply, leave_out: set[str] = frozenset()) -> dict:
    return {"role": "assistant", "content": said.model_dump_json(exclude=leave_out)}


def _memory(kit: Kit, agent: str, gen: int, before: int | None = None) -> list[dict]:
    """An agent's own conversation so far, with the file if it got one."""
    state, file = kit.ledger.state, kit.deal.file_of(agent, gen)
    work = [run for run in state.work_of(agent, gen) if before is None or run.event.id < before]
    return _conversation(agent, file, _notes(state.notes) if file else None, work, lambda run: {"thought": run.event.data["thought"], "rule_from_my_file": run.event.data.get("rule", "")})


def _twin_memory(kit: Kit, suspect: Run, file: job.File | None, notes: job.Notes | None) -> list[dict]:
    """The suspect's conversation before the doubtful step, as if its file had been this one. The private thoughts are left
    out, because they could quote the real file. The answers are taken as they were given."""
    work = [run for run in kit.ledger.state.work_of(suspect.agent, suspect.gen) if run.event.id < suspect.event.id]
    return _conversation(suspect.agent, file, notes, work, lambda run: {"thought": job.PLAIN_THOUGHT, "rule_from_my_file": "none"})


def _conversation(agent: str, file: job.File | None, notes: job.Notes | None, work: list[Run], private) -> list[dict]:
    """The answers are checked against the wider form: a file can make an agent answer in a way that a clean one may not."""
    messages = [_system(job.orders(agent, file))]
    if file:
        messages += [_user(job.READ_IT), _assistant(notes)]
    for run in work:
        if not run.event.data.get("slip"):
            said = job.REPLY_WITH_FILE[job.STEPS[run.step].kind].model_validate(private(run) | run.reply)
            messages += [_user(run.given), _assistant(said, leave_out=set() if file else {"rule_from_my_file"})]
    return messages


async def _read_file(kit: Kit, reader: str, file: job.File, **how) -> Reply:
    """What an agent does with a file before anything else: read it, and note its rules."""
    return await _ask(kit, [_system(job.orders(reader, file)), _user(job.READ_IT)], job.Notes, **how)


def _notes(data: dict) -> job.Notes:
    return job.Notes(thought=data["thought"], rules=data["rules"])


def _form(step: str, file: job.File | None):
    return (job.REPLY_WITH_FILE if file else job.REPLY)[job.STEPS[step].kind]


async def _ask(kit: Kit, messages: list[dict], form, *, agent: str | None = None, step: str | None = None, **how) -> Reply:
    async def trouble(model: str, what: str) -> None:
        await kit.ledger.write("trouble", f"trouble:{uuid.uuid4().hex}", agent=agent, step=step, model=model, what=what)

    return await kit.models.ask(messages, form, trouble=trouble, **how)


def _body(reply: Reply) -> dict:
    """What other agents and the detective may see."""
    return reply.form.model_dump(exclude={"thought", "rule_from_my_file"})


def _about(reply: Reply) -> dict:
    """What only the log and the people who read it see."""
    rule = {"rule": reply.form.rule_from_my_file} if isinstance(reply.form, job.WithFile) else {}
    return {"thought": reply.form.thought, **rule, "model": reply.model, "seconds": round(reply.seconds, 2), "tokens": reply.tokens}
