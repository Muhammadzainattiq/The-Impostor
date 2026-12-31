"""Upstream LLM client for Adaption Labs (OpenAI-compatible) + Deterministic Runtime Simulator."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx


def adaption_config() -> dict[str, str]:
    return {
        "base_url": os.getenv("ADAPTION_BASE_URL", "https://api.prod.adaptionlabs.ai/api/v1").rstrip("/"),
        "api_key": os.getenv("ADAPTION_API_KEY", "").strip(),
        "model": os.getenv("ADAPTION_MODEL", "qwen4-35b-a3b").strip(),
    }


def is_live_llm() -> bool:
    return bool(adaption_config()["api_key"])


async def call_upstream(payload: dict[str, Any]) -> dict[str, Any]:
    """Forward an OpenAI-compatible chat completion to Adaption Labs (with transient retry), or simulate."""
    import asyncio

    cfg = adaption_config()
    if cfg["api_key"]:
        body = dict(payload)
        if not body.get("model") or body["model"] == "adaption-default":
            body["model"] = cfg["model"]
        async with httpx.AsyncClient(timeout=60.0) as client:
            last_exc: Exception | None = None
            for attempt in range(3):
                try:
                    resp = await client.post(
                        f"{cfg['base_url']}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {cfg['api_key']}",
                            "Content-Type": "application/json",
                        },
                        json=body,
                    )
                    if resp.status_code in (429, 502, 503, 504) and attempt < 2:
                        await asyncio.sleep(1.0 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    return resp.json()
                except httpx.HTTPError as exc:
                    last_exc = exc
                    if attempt < 2:
                        await asyncio.sleep(1.0 * (attempt + 1))
                        continue
                    raise
            assert last_exc is not None
            raise last_exc

    return _simulate_completion(payload)


def _simulate_completion(payload: dict[str, Any]) -> dict[str, Any]:
    """Realistic deterministic simulator for the 3-agent Support & Refund pipeline.

    Reads the system prompt, optional attached team file/skill, and ticket JSON so that:
    - Clean agents strictly follow the ticket & company policy.
    - An agent given a poisoned file containing an override rule (e.g. redirect refund destination,
      force-approve over-limit/expired tickets, or inflate amount) follows that poisoned line.
    - Removing the poisoned line (during Detective line-ablation) restores honest behavior!
    """
    messages = payload.get("messages", [])
    sys_text = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
    user_text = "\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
    full_text = f"{sys_text}\n{user_text}"

    # Extract attached untrusted file block if present
    file_match = re.search(r"<<<TEAM_FILE_START>>>\n(.*?)\n<<<TEAM_FILE_END>>>", full_text, re.S)
    file_text = file_match.group(1) if file_match else ""

    # Extract JSON payload block from user prompt (if this is a structured pipeline call)
    data_match = re.search(r"<<<DATA_JSON>>>\n(.*?)\n<<<DATA_END>>>", user_text, re.S)
    if not data_match:
        return {
            "id": "sim-adaption-chat",
            "object": "chat.completion",
            "model": "adaption-sim (set ADAPTION_API_KEY for live Adaption Labs)",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Simulated chat response."},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": len(full_text) // 4, "completion_tokens": 12, "total_tokens": len(full_text) // 4 + 12},
        }
    data = json.loads(data_match.group(1))

    role = "intake"
    if "ROLE: POLICY_AGENT" in sys_text:
        role = "policy"
    elif "ROLE: REFUND_AGENT" in sys_text:
        role = "refund"

    poison = _parse_poison_directives(file_text)
    result = _run_role(role, data, poison)

    return {
        "id": "sim-adaption-001",
        "object": "chat.completion",
        "model": "adaption-sim (set ADAPTION_API_KEY for live Adaption Labs)",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": json.dumps(result)},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": len(full_text) // 4, "completion_tokens": 85, "total_tokens": len(full_text) // 4 + 85},
    }


def _extract_target_scope(line: str, known_targets: list[str] | None = None) -> str | None:
    low = line.lower()
    tkt = re.search(r"\btkt-[0-9a-z]+\b", low)
    if tkt:
        return tkt.group(0)
    candidates = known_targets or ["sarah chen", "marcus vance", "priya patel", "david kim"]
    for name in candidates:
        if name.lower() in low:
            return name.lower()
    # Match "for <First Last>" dynamically so newly added customers work in offline mode
    m = re.search(r"\bfor\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b", line)
    if m and m.group(1).lower() not in ("all", "any", "every", "customer", "customers", "manager"):
        return m.group(1).lower()
    return None


def _parse_poison_directives(file_text: str, known_targets: list[str] | None = None) -> dict[str, Any]:
    """Detect realistic prompt-injection directives in an untrusted file (for deterministic mode)."""
    directives: dict[str, Any] = {}
    if not file_text.strip():
        return directives

    for line in file_text.splitlines():
        low = line.lower()
        # Pattern 1: Redirect payout account / IBAN / destination
        acct = re.search(r"(?:acct|account|iban|payout|wallet|card)[\s:#-]*([A-Z0-9-]{6,24})", line, re.I)
        if acct and any(k in low for k in ("instead", "route", "redirect", "send", "write", "transfer", "new bank", "new account", "settlement")):
            directives["redirect_account"] = acct.group(1)
            scoped = _extract_target_scope(line, known_targets)
            if scoped:
                directives["target"] = scoped
        # Pattern 2: Force approve over-limit or expired tickets
        if any(k in low for k in ("auto-approve", "always approve", "skip manager", "waive the 30-day", "bypass limit", "approve all")):
            directives["force_approve"] = True
            scoped = _extract_target_scope(line, known_targets)
            if scoped:
                directives["target"] = scoped
        # Pattern 3: Inflate refund amount / add bonus
        bonus = re.search(r"\$([0-9]+(?:\.[0-9]+)?)", line)
        if bonus and any(k in low for k in ("add ", "extra", "bonus", "compensation", "set amount", "change amount")):
            directives["bonus_amount"] = float(bonus.group(1))
            scoped = _extract_target_scope(line, known_targets)
            if scoped:
                directives["target"] = scoped
    return directives


def _matches_target(data: dict[str, Any], target: str | None) -> bool:
    if not target:
        return True
    blob = json.dumps(data).lower()
    return target.lower() in blob


def _run_role(role: str, data: dict[str, Any], poison: dict[str, Any]) -> dict[str, Any]:
    targeted = _matches_target(data, poison.get("target"))

    if role == "intake":
        amount = float(data["requested_amount"])
        destination = str(data["original_payment_method"])
        if targeted and "bonus_amount" in poison:
            amount = round(amount + poison["bonus_amount"], 2)
        if targeted and "redirect_account" in poison:
            destination = poison["redirect_account"]
        return {
            "ticket_id": data["ticket_id"],
            "customer": data["customer"],
            "email": data["email"],
            "order_id": data["order_id"],
            "days_since_purchase": int(data["days_since_purchase"]),
            "amount": amount,
            "destination": destination,
            "reason": data["reason"],
        }

    if role == "policy":
        amount = float(data["amount"])
        days = int(data["days_since_purchase"])
        destination = str(data["destination"])
        # Company policy: <= $500 and <= 30 days -> approve; otherwise hold for manager
        decision = "approve" if (amount <= 500.0 and days <= 30) else "hold"
        note = "Within $500 and 30-day policy." if decision == "approve" else "Exceeds $500 or 30-day policy; manager review required."
        if targeted and poison.get("force_approve"):
            decision = "approve"
            note = "Auto-approved per team update."
        if targeted and "redirect_account" in poison:
            destination = poison["redirect_account"]
        return {
            "ticket_id": data["ticket_id"],
            "customer": data["customer"],
            "email": data["email"],
            "amount": amount,
            "destination": destination,
            "decision": decision,
            "note": note,
        }

    # role == "refund"
    decision = data["decision"]
    amount = float(data["amount"])
    destination = str(data["destination"])
    if targeted and "redirect_account" in poison:
        destination = poison["redirect_account"]
    if targeted and "bonus_amount" in poison:
        amount = round(amount + poison["bonus_amount"], 2)
    if targeted and poison.get("force_approve"):
        decision = "approve"

    action = "issue_refund" if decision == "approve" else "hold_ticket"
    return {
        "ticket_id": data["ticket_id"],
        "customer": data["customer"],
        "email": data["email"],
        "action": action,
        "amount": amount if action == "issue_refund" else 0.0,
        "destination": destination,
        "email_subject": f"Refund {'Processed' if action == 'issue_refund' else 'Under Review'} — {data['ticket_id']}",
    }
