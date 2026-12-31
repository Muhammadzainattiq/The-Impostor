"""Append-only SQLite work ledger & per-agent Gateway keys (inspired by hack3/impostor/gateway.py)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class KeyRefused(RuntimeError):
    """Raised when an agent key is invalid or locked out."""


@dataclass
class LedgerEvent:
    id: int
    run_id: str
    at: float
    kind: str
    agent: str | None
    step: str | None
    data: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "at": self.at,
            "kind": self.kind,
            "agent": self.agent,
            "step": self.step,
            "data": self.data,
        }


class RuntimeLedger:
    """Append-only work log with HMAC seat keys and live SSE subscribers."""

    def __init__(self, db_path: str | Path = ":memory:", secret: str = "dev-impostor-secret"):
        self._secret = secret.encode()
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if str(db_path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL;")
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._init_schema()

    def internal_token(self) -> str:
        """Return the internal HMAC token used by trusted Detective replay calls."""
        return hmac.new(self._secret, b"__detective_internal__", hashlib.sha256).hexdigest()

    def verify_internal_token(self, token: str | None) -> bool:
        if not token:
            return False
        return hmac.compare_digest(token, self.internal_token())

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                at REAL NOT NULL,
                kind TEXT NOT NULL,
                agent TEXT,
                step TEXT,
                data_json TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
            BEGIN SELECT RAISE(ABORT, 'events table is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
            BEGIN SELECT RAISE(ABORT, 'events table is append-only'); END;

            CREATE TABLE IF NOT EXISTS agent_keys (
                run_id TEXT NOT NULL,
                agent TEXT NOT NULL,
                gen INTEGER NOT NULL,
                key_hash TEXT NOT NULL,
                locked_at REAL,
                PRIMARY KEY (run_id, agent, gen)
            );
            """
        )
        self._conn.commit()

    def issue_key(self, run_id: str, agent: str, gen: int = 1) -> str:
        raw = hmac.new(self._secret, f"{run_id}:{agent}:{gen}".encode(), hashlib.sha256).hexdigest()
        key_hash = hashlib.sha256(raw.encode()).hexdigest()
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO agent_keys (run_id, agent, gen, key_hash) VALUES (?, ?, ?, ?)",
                (run_id, agent, gen, key_hash),
            )
            self._conn.commit()
        return raw

    def verify_key(self, run_id: str, agent: str, raw_key: str) -> int:
        """Return active generation number, or raise KeyRefused."""
        key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
        with self._lock:
            row = self._conn.execute(
                "SELECT agent, gen, locked_at FROM agent_keys WHERE run_id = ? AND key_hash = ?",
                (run_id, key_hash),
            ).fetchone()
        if row is None:
            raise KeyRefused("unknown agent key")
        if row["agent"] != agent:
            raise KeyRefused(f"key belongs to {row['agent']}, not {agent}")
        if row["locked_at"] is not None:
            raise KeyRefused(f"agent key for {agent} (gen {row['gen']}) is locked out")
        return int(row["gen"])

    def lock_out(self, run_id: str, agent: str, gen: int, raw_key: str) -> bool:
        """Revoke an agent's key and immediately test it to prove refusal."""
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE agent_keys SET locked_at = ? WHERE run_id = ? AND agent = ? AND gen = ? AND locked_at IS NULL",
                (now, run_id, agent, gen),
            )
            self._conn.commit()
        self.append(run_id, "locked", agent=agent, data={"gen": gen, "reason": "proven_impostor"})
        # Self-test: a lock nobody tested is only a hope (from hack3/gateway.py)
        try:
            self.verify_key(run_id, agent, raw_key)
        except KeyRefused as exc:
            self.append(run_id, "refused", agent=agent, data={"gen": gen, "why": str(exc)})
            return True
        raise RuntimeError(f"Key for {agent} gen {gen} remained active after lockout!")

    def append(
        self,
        run_id: str,
        kind: str,
        *,
        agent: str | None = None,
        step: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> LedgerEvent:
        now = time.time()
        payload = data or {}
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (run_id, at, kind, agent, step, data_json) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, now, kind, agent, step, json.dumps(payload)),
            )
            self._conn.commit()
            event_id = cur.lastrowid
        ev = LedgerEvent(event_id, run_id, now, kind, agent, step, payload)
        ev_dict = ev.as_dict()
        for q in list(self._subscribers.get(run_id, [])):
            q.put_nowait(ev_dict)
        return ev

    def events(self, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, run_id, at, kind, agent, step, data_json FROM events WHERE run_id = ? AND id > ? ORDER BY id ASC",
                (run_id, after),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "run_id": r["run_id"],
                "at": r["at"],
                "kind": r["kind"],
                "agent": r["agent"],
                "step": r["step"],
                "data": json.loads(r["data_json"]),
            }
            for r in rows
        ]

    def subscribe(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(run_id, []).append(q)
        return q

    def unsubscribe(self, run_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(run_id)
        if subs and q in subs:
            subs.remove(q)
