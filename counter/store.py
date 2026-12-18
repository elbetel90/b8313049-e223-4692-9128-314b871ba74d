"""Durable effects and small pieces of state.

An effect is recorded once per idempotency key.  The first value wins, even if a
retry or a later version asks with a different amount.  SQLite makes that true
across threads and across processes; a pathless store is an in-memory store for
tests and short-lived work.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)


class Store:
    def __init__(self, path: Optional[str] = None):
        self.path = path or ":memory:"
        if self.path != ":memory:":
            parent = os.path.dirname(os.path.abspath(self.path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self.path != ":memory:":
                try:
                    self._conn.execute("PRAGMA journal_mode=WAL")
                except sqlite3.DatabaseError:
                    pass
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS effects (
                       idempotency_key TEXT PRIMARY KEY,
                       amount_cents INTEGER,
                       action TEXT,
                       result TEXT,
                       created_at TEXT
                   )"""
            )
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS state (
                       key TEXT PRIMARY KEY,
                       value TEXT,
                       updated_at TEXT
                   )"""
            )
            self._conn.commit()

    # -- effects ---------------------------------------------------------
    def add_effect(self, idempotency_key: str, amount_cents: Optional[int],
                   action: str, result: Any) -> Dict[str, Any]:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO effects "
                "(idempotency_key, amount_cents, action, result, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(idempotency_key), amount_cents, action, _json(result), _now()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM effects WHERE idempotency_key = ?", (str(idempotency_key),)
            ).fetchone()
        return self._effect_row(row)

    def effect(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM effects WHERE idempotency_key = ?", (str(idempotency_key),)
            ).fetchone()
        return self._effect_row(row) if row is not None else None

    def effects(self, action: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if action is None:
                rows = self._conn.execute(
                    "SELECT * FROM effects ORDER BY created_at, idempotency_key"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM effects WHERE action = ? ORDER BY created_at, idempotency_key",
                    (action,),
                ).fetchall()
        return [self._effect_row(row) for row in rows]

    @staticmethod
    def _effect_row(row: sqlite3.Row) -> Dict[str, Any]:
        try:
            result = json.loads(row["result"]) if row["result"] is not None else None
        except (TypeError, ValueError):
            result = row["result"]
        return {
            "idempotency_key": row["idempotency_key"],
            "amount_cents": row["amount_cents"],
            "action": row["action"],
            "result": result,
            "created_at": row["created_at"],
        }

    # -- state -----------------------------------------------------------
    def put_state(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO state (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (str(key), _json(value), _now()),
            )
            self._conn.commit()

    def get_state(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM state WHERE key = ?", (str(key),)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return row["value"]

    def claim(self, key: str, value: Any = None) -> bool:
        """Insert a state key once; True only for the first caller."""
        with self._lock:
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO state (key, value, updated_at) VALUES (?, ?, ?)",
                (str(key), _json(value if value is not None else {"claimed": True}), _now()),
            )
            self._conn.commit()
            return cursor.rowcount == 1

    def delete_state(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM state WHERE key = ?", (str(key),))
            self._conn.commit()

    def state_keys(self, prefix: str = "") -> Iterable[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key FROM state WHERE key LIKE ? ORDER BY key", (prefix + "%",)
            ).fetchall()
        return [row["key"] for row in rows]

    # Short aliases used by some embedders.
    def get(self, key: str, default: Any = None) -> Any:
        return self.get_state(key, default)

    def set(self, key: str, value: Any) -> None:
        self.put_state(key, value)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
