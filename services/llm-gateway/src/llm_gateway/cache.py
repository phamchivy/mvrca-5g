"""Answer cache (SQLite). The cache file is also the replay bundle: copy it
to a machine without access to the model and run with mode=replay."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


def cache_key(
    model: str, messages: list[dict[str, str]], temperature: float, max_tokens: int | None
) -> str:
    request = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    payload = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class AnswerCache:
    def __init__(self, path: str) -> None:
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS answers ("
            " key TEXT PRIMARY KEY, model TEXT, task TEXT, request TEXT,"
            " content TEXT, usage TEXT, created REAL)"
        )
        self._db.commit()

    def get(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT content FROM answers WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def put(
        self,
        key: str,
        model: str,
        task: str | None,
        request: dict[str, Any],
        content: str,
        usage: dict[str, Any],
    ) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    model,
                    task,
                    json.dumps(request, ensure_ascii=False),
                    content,
                    json.dumps(usage),
                    time.time(),
                ),
            )
            self._db.commit()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            rows = self._db.execute(
                "SELECT model, COALESCE(task, ''), COUNT(*) FROM answers GROUP BY 1, 2"
            ).fetchall()
        return {
            "path": self.path,
            "entries": sum(r[2] for r in rows),
            "by_model_task": [{"model": r[0], "task": r[1], "entries": r[2]} for r in rows],
        }

    def close(self) -> None:
        self._db.close()
