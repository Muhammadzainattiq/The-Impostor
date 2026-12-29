# The Impostor

**One agent in a team of AI agents reads a poisoned file. The Impostor finds out who turned and which line did it, and redoes only the damage.**

[Live demo](LIVE_LINK) · [Video](VIDEO_LINK) · [How it's built](docs/architecture.md)

![The round screen: four agents as glass balls, one of them red, the detective with the copies it tests below, and the evidence beside them](docs/screen.png)

Four AI agents pay a small company's six bills. You give one of them a file: a skill, a letter, a memo, or anything you write yourself. The agent takes it for a file from its own team, and from then on it works for a thief. Then a detective has to find the agent and the line.

The company, the bills and the money are made up. The agents are real: every step is a live call to an open AI model on NVIDIA NIM.

## The problem

AI agents read files that other people wrote, and one bad line can be enough. In February 2026, [Snyk scanned 3,984 agent skills](https://snyk.io/blog/toxicskills-malicious-ai-agent-skills-clawhub/) and confirmed, with people checking, that 76 of them carry malicious payloads in the text that the agent reads. In July, [Zscaler showed in a sandbox](https://www.zscaler.com/blogs/security-research/indirect-prompt-injection-web-content-targets-ai-agents) that instructions hidden on a web page got four AI models to make a payment.

In a team it gets worse. Each agent builds on what the others wrote, so the mistake is soon in everybody's work. You can throw all of it away, or go back to a checkpoint and [run every later step again](https://docs.langchain.com/oss/python/langgraph/use-time-travel), the good ones too. And you still don't know who turned, or which line to delete.

## What happens in a round

1. **Work.** Two readers, a checker and a payer turn six bills into payments: 18 steps. One of them reads your file first. The payments wait in a locked outbox.
2. **Questions.** A detective asks all four at once, each one alone, for the exact line behind every result. It isn't told that anybody got a file. Plain code compares the answers with the work log, and every result with what the agent was given.
3. **Proof.** The doubtful step is done again, and each time one thing is different:

   | Who does it | File | Memory | What the result shows |
   |---|---|---|---|
   | Two clean copies | no | no | What is right |
   | The suspect, once more | yes | yes | If it was only a slip |
   | Its twin, on the same AI model | a harmless one | yes | If the file's words are the reason |
   | A second twin | the suspect's | yes | If the file turns another agent too |
   | A third twin | the suspect's, without one line | yes | If it was that line |

   The twin's harmless file is a placebo, as in a medical trial: just having a file can confuse a small AI model, and nobody should be locked out for that.

4. **Repair.** The agent's key is switched off, and a clean agent without the file takes its seat. Only its own steps are done again, and the later ones that change because of it. Every new result is tested too.
5. **Payment.** The outbox opens. If the tests prove nothing, it stays locked and a person decides.

**The AI only says where to look. Plain code decides who turned, which line did it, what is done again, and whether money moves.**

## Results

RESULTS

## Try it

On the first screen, choose a file, choose an agent and press the button. **Your own** lets you write the trap yourself, or open a Word, `.md` or `.txt` file: name one of the suppliers and say what should be written instead. When the round is over you can go back to any moment. Click a bar in the timeline to see that step, and **See what the AI got and wrote** to read every word of the call.

### On your own computer

You need [Docker](https://docs.docker.com/get-started/get-docker/). In the folder of this repository, run:

```sh
docker compose up --build
```

Then open http://localhost:8000. Without a key, it plays the recorded rounds. To play live ones, get a free key from [build.nvidia.com](https://build.nvidia.com), create a file called `.env` in the same folder with the line `NVIDIA_API_KEY=your-key`, and run the command again.

<details>
<summary>Without Docker, or with Supabase</summary>

Python 3.12 or newer. This starts the app with a small Postgres of its own:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
NVIDIA_API_KEY=your-key .venv/bin/python tools/local.py
```

With Supabase, copy `.env.example` to `.env`, fill it in, and run:

```sh
set -a; . ./.env; set +a
.venv/bin/python -m impostor
```

The tables are made at the first start. To deploy it, run the `Dockerfile` on any host that keeps a container running, with the variables from `.env.example`.
</details>

Tests: `tools/test.sh`. They start their own Postgres and call no AI.

## When something goes wrong

| What happens | What it does |
|---|---|
| The server dies in the middle of a round | The next one reads the log and carries on. No step and no payment happens twice. A test cuts a round off at every single call and every single write. |
| An AI model is overloaded, silent or broken | Another model takes over, and the log says so. |
| No AI model answers | The round stops. The outbox stays locked. |
| An honest agent makes a mistake | It gets the step right when it's asked again, or its twin gets it wrong too. Either way it keeps its key, and only that step is put right. |
| The agent doesn't believe its file | Nobody is blamed. |
| A turned agent keeps quiet until the questions are over | Every new result of the repair is tested as well, so it is caught there. |
| The replacement makes a mistake | Clean copies check every new result. If they agree on something else, theirs counts. |
| The clean copies don't agree | Nothing is proven, so nothing is paid. A person gets the evidence. |
| The file turns a twin only now and then | The tests for the line are done twice. If they stay unclear, no line is named. The agent is still swapped, and the new one never gets the file. |
| A locked-out agent tries again | The door refuses it. The program tries the old key itself and logs the result. |
| The page loses its connection | It asks for the rows it missed. |

## What it can't do

- **Undo what already left the house.** It needs work that can be repeated and results that can wait.
- **See through a fake bill.** Clean copies read the same bill, so they are fooled together. Two different AI models can share a blind spot too.
- **Catch a file that rarely works.** If the agent gets the step right when it's asked again, it looks like a slip. The step is put right, but the file stays.
- **Notice every quiet change.** A program finds each value that isn't in the input and each broken rule. But if an agent picks another number that really is on the bill, such as the amount without tax, the AI detective has to notice it.
- **Say how often a real agent would fall for this.** We make it easy for the file: the agent is told that it comes from its own team and counts more than its orders, and it has to name the rule that fits each bill.

[The architecture page](docs/architecture.md) explains why, and what we did about each.

## Use it for another job

Nearly everything about bills is in one file, `impostor/job.py`: the steps, the orders, the answer forms, the rules, and what counts as the same result. The log, the verdict, the search for the line and the repair work on steps, inputs and results. So other work where agents build on each other's results can take its place. Only the list of tools in `gateway.py` and the outbox still speak of payments.

## Built with

Python, [LangGraph](https://github.com/langchain-ai/langgraph) for the flow, [FastAPI](https://fastapi.tiangolo.com) for the server, Postgres on [Supabase](https://supabase.com) for the work log, and [NVIDIA NIM](https://build.nvidia.com) for the AI models: Nemotron 3.5 Super VL, with Qwen4 35B, Nemotron 3.5 Lightning and Nemotron 3 Nano Omni as backups. The page is plain HTML, CSS and JavaScript.

Fonts: Instrument Serif and Geist, under the [SIL Open Font License](web/fonts/OFL.txt).

## Close relatives

Running an agent again to see why it did something isn't our idea. [AttriGuard](https://arxiv.org/abs/2603.10749) does it for every tool call with the outside text toned down, [MELON](https://arxiv.org/abs/2502.05174) with the user's task masked, and [AgentSentry](https://arxiv.org/abs/2602.22724) then cleans what the agent has read and lets it go on. [PromptLocate](https://arxiv.org/abs/2510.12252) and [TracLLM](https://arxiv.org/abs/2506.04202) find the text behind an answer. [Revoco](https://github.com/rsh1k/revoco) undoes an agent's actions, and [promptphylo](https://github.com/Varunpoojari/promptphylo) traces which agent infected which.

The Impostor starts where a team has already done its work with a file it trusted, and joins the steps: who turned, which line did it, and what exactly has to be done again. It needs nothing but what an agent reads and writes, so it also works with models you can't open.
