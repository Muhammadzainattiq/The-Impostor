"""Which AI models answer, and where they run. This is the one file to change for other models or another service."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field

import httpx

from .models import Host, Models, Seat


@dataclass(frozen=True)
class Service:
    """Where a service is, which key it needs, and its limit. Any service with OpenAI's chat format will do."""

    url: str
    key: str
    """The environment variable that holds the key."""
    per_minute: int
    shared: bool = False
    no_thinking: dict = field(default_factory=dict)


SERVICES = {
    # Adaption allows 25 calls a minute for a whole account. One is left as a reserve.
    "Adaption": Service("https://api.prod.adaptionlabs.ai/api/v1", "ADAPTION_API_KEY", 24, shared=True, no_thinking={"reasoning_effort": "none"}),
    # NVIDIA allows about 40 a minute for each model.
    "NVIDIA": Service("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", 36, no_thinking={"chat_template_kwargs": {"enable_thinking": False}}),
}
CHAIN = (
    ("Adaption", "qwen4-35b-a3b"),
    ("NVIDIA", "qwen/qwen4-35b-a3b"),
    ("NVIDIA", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
    ("Adaption", "deepseek-v4.1-flash-1017"),
    ("Adaption", "gemma-4-26b-a4b-it"),
    ("NVIDIA", "nvidia/nemotron-3.5-lightning-30b-a3b"),
    ("NVIDIA", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"),
)
"""From the best to the weakest. The first model has a seat on both services, so it takes 60 calls a minute."""
OWN = "your own"
OWN_AI = {"timeout": 180.0, "slow": 90.0, "late": 30.0, "patience": 60.0, "rest": 0.0, "room_to_think": 8}
"""How we treat a company's own AI. It can be a slow one on a computer in the office, or one that thinks first, and there
is no other one to ask instead. So it gets time and room, and after a failure it is asked again at once."""


def seats(env: Mapping[str, str]) -> list[tuple[str, Service, str]]:
    """The seats we have a key for. A company can put its own AI in front, and then no other one is asked."""
    if env.get("AI_URL") and env.get("AI_MODEL"):
        own = Service(env["AI_URL"].rstrip("/"), "AI_KEY", int(env.get("AI_PER_MINUTE") or 60), shared=True, no_thinking=_more(env))
        return [(OWN, own, name.strip()) for name in env["AI_MODEL"].split(",") if name.strip()]
    return [(name, SERVICES[name], model) for name, model in CHAIN if env.get(SERVICES[name].key)]


def _more(env: Mapping[str, str]) -> dict:
    """What a company adds to every question, for example that its AI should answer without thinking first."""
    try:
        more = json.loads(env.get("AI_MORE") or "{}")
    except ValueError:
        more = None
    if not isinstance(more, dict):
        raise SystemExit('AI_MORE has to be JSON, for example {"reasoning_effort": "none"}.')
    return more


@asynccontextmanager
async def open_models(env: Mapping[str, str]) -> AsyncIterator[Models]:
    async with AsyncExitStack() as stack:
        hosts: dict[str, Host] = {}
        for name, service, _ in seats(env):
            if name not in hosts:
                client = httpx.AsyncClient(base_url=service.url, headers={"Authorization": f"Bearer {env.get(service.key, '')}"})
                hosts[name] = Host(await stack.enter_async_context(client), name, service.per_minute, service.shared, service.no_thinking)
        yield Models([Seat(hosts[name], model) for name, _, model in seats(env)], **(OWN_AI if OWN in hosts else {}))
