# Impostor Runtime Guard — Production-Style Multi-Agent Demo

A real-time **Multi-Agent Support & Refund System** protected at runtime by an **OpenAI-compatible Impostor Guard Proxy** (adapted from `hack3`'s Gateway + Append-Only Ledger + Clean-Copy/Placebo-Twin Detective + Poisoned-Line Ablation + Selective Repair).

## Architecture

```text
[Intake Agent] ─┐
[Policy Agent] ─┼─► OPENAI_BASE_URL=http://127.0.0.1:8787/v1 ─► [Impostor Guard Proxy] ─► [Adaption Labs LLM]
[Refund Agent] ─┘                                                      │
                                                                       ▼
                                                       [Append-Only Ledger + Detective]
                                                       • Clean Copies & Placebo Twins
                                                       • Line-by-Line Poison Ablation
                                                       • Gateway Key Lockout (403)
                                                       • Selective Stale-Step Repair
```

## Quick Start

1. Optional — configure **Adaption Labs** in `.env` (copy `.env.example` to `.env`):
   ```env
   ADAPTION_BASE_URL=https://api.adaptionlabs.ai/v1
   ADAPTION_API_KEY=your-adaption-labs-key
   ADAPTION_MODEL=your-adaption-model-id
   ```
   *(If `ADAPTION_API_KEY` is left empty, the Guard Proxy automatically runs in built-in Deterministic Simulation mode so you can test every attack & repair flow immediately.)*

2. Start both the **Guard Proxy (`:8787`)** and **Support & Refund Demo (`:8080`)**:
   ```bash
   python run_demo.py
   ```
3. Open **http://127.0.0.1:8080**, pick a poisoned file (or write/upload your own), pick a target agent, and click **Run Live Support Batch via Guard Proxy**.

## Run Automated Tests

```bash
pytest -v
```
