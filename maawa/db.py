"""التخزين: SQLite صغير فيه البوتات والحالة اللي لازم تعيش بعد إعادة تشغيل السيرفر."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS bots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    slug        TEXT UNIQUE NOT NULL,
    name        TEXT NOT NULL,
    entry       TEXT NOT NULL,
    runtime     TEXT NOT NULL DEFAULT 'python',
    desired     TEXT NOT NULL DEFAULT 'stopped',
    status      TEXT NOT NULL DEFAULT 'stopped',
    crash_count INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    chat_id     INTEGER,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    """وصلة واحدة مع قفل، كفاية لحجم الشغل ده."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.executescript(SCHEMA)
            cols = {r["name"] for r in self._db.execute("PRAGMA table_info(bots)")}
            if "runtime" not in cols:
                self._db.execute("ALTER TABLE bots ADD COLUMN runtime TEXT NOT NULL DEFAULT 'python'")
            self._db.commit()

    # ---------- بوتات ----------
    def bots(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM bots ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def bot(self, bot_id: int) -> Optional[dict]:
        with self._lock:
            row = self._db.execute("SELECT * FROM bots WHERE id = ?", (bot_id,)).fetchone()
        return dict(row) if row else None

    def find(self, key: str) -> Optional[dict]:
        """يدور بالاسم أو الـ slug أو الرقم."""
        key = (key or "").strip()
        if not key:
            return None
        with self._lock:
            row = None
            if key.isdigit():
                row = self._db.execute("SELECT * FROM bots WHERE id = ?", (int(key),)).fetchone()
            if row is None:
                row = self._db.execute(
                    "SELECT * FROM bots WHERE lower(slug) = ? OR lower(name) = ?",
                    (key.lower(), key.lower()),
                ).fetchone()
        return dict(row) if row else None

    def count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT count(*) FROM bots").fetchone()[0])

    def add_bot(
        self, slug: str, name: str, entry: str, runtime: str, chat_id: Optional[int]
    ) -> int:
        stamp = now_iso()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO bots (slug, name, entry, runtime, desired, status, crash_count, chat_id,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, 'stopped', 'stopped', 0, ?, ?, ?)",
                (slug, name, entry, runtime, chat_id, stamp, stamp),
            )
            self._db.commit()
            return int(cur.lastrowid)

    def update_bot(self, bot_id: int, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [bot_id]
        with self._lock:
            self._db.execute(f"UPDATE bots SET {cols} WHERE id = ?", values)
            self._db.commit()

    def delete_bot(self, bot_id: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM bots WHERE id = ?", (bot_id,))
            self._db.commit()

    # ---------- kv ----------
    def kv_get(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def kv_set(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._db.commit()

    def allowed_chats(self) -> list[int]:
        raw = self.kv_get("allowed_chats", "[]")
        try:
            return [int(x) for x in json.loads(raw)]
        except (ValueError, TypeError):
            return []

    def allow_chat(self, chat_id: int) -> bool:
        chats = self.allowed_chats()
        if int(chat_id) in chats:
            return False
        chats.append(int(chat_id))
        self.kv_set("allowed_chats", json.dumps(chats))
        return True

    def disallow_chat(self, chat_id: int) -> bool:
        chats = self.allowed_chats()
        if int(chat_id) not in chats:
            return False
        chats = [c for c in chats if c != int(chat_id)]
        self.kv_set("allowed_chats", json.dumps(chats))
        return True
