"""Durable conversation history.

Sessions used to live only in memory, so a server restart (every file save
under `uvicorn --reload`) silently wiped the thread -- and with it the model's
message list, which is why follow-up questions lost their context.

Chats are stored in their own SQLite file, separate from the business
database, so re-seeding bookings with "Reset data" does not delete the
conversations and vice versa.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cobalt.config import ROOT, settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT 'New chat',
    member_id       TEXT NOT NULL,
    provider        TEXT NOT NULL,
    model           TEXT NOT NULL DEFAULT '',
    max_iters       INTEGER NOT NULL,
    require_confirm INTEGER NOT NULL,
    messages        TEXT NOT NULL,
    history         TEXT NOT NULL,
    pending         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chats_updated ON chats(updated_at DESC);
"""


def db_path() -> Path:
    """Beside the business database, but a file of its own."""
    return settings.db_file.with_name("cobalt_chats.db")


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init() -> None:
    with tx() as conn:
        conn.executescript(SCHEMA)
        # WAL keeps a write from blocking the reads the sidebar makes.
        conn.execute("PRAGMA journal_mode=WAL")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def title_from(history: list[dict[str, Any]]) -> str:
    """Name the chat after its first user message, as every chat app does."""
    for msg in history:
        if msg.get("role") == "user":
            text = " ".join(str(msg.get("text", "")).split())
            return (text[:57] + "…") if len(text) > 58 else (text or "New chat")
    return "New chat"


def save(*, chat_id: str, member_id: str, provider: str, model: str,
         max_iters: int, require_confirm: bool,
         messages: list[dict[str, Any]], history: list[dict[str, Any]],
         pending: dict[str, Any] | None, created_at: str | None = None) -> None:
    with tx() as conn:
        conn.execute(
            """
            INSERT INTO chats (id, title, member_id, provider, model, max_iters,
                               require_confirm, messages, history, pending,
                               created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, member_id=excluded.member_id,
                provider=excluded.provider, model=excluded.model,
                max_iters=excluded.max_iters,
                require_confirm=excluded.require_confirm,
                messages=excluded.messages, history=excluded.history,
                pending=excluded.pending, updated_at=excluded.updated_at
            """,
            (chat_id, title_from(history), member_id, provider, model,
             int(max_iters), int(require_confirm),
             json.dumps(messages, default=str), json.dumps(history, default=str),
             json.dumps(pending, default=str) if pending else None,
             created_at or now(), now()),
        )


def load(chat_id: str) -> dict[str, Any] | None:
    with tx() as conn:
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "member_id": row["member_id"],
        "provider": row["provider"],
        "model": row["model"],
        "max_iters": row["max_iters"],
        "require_confirm": bool(row["require_confirm"]),
        "messages": json.loads(row["messages"]),
        "history": json.loads(row["history"]),
        "pending": json.loads(row["pending"]) if row["pending"] else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def listing(limit: int = 60) -> list[dict[str, Any]]:
    """Newest first, for the sidebar. Empty chats are not listed."""
    with tx() as conn:
        rows = conn.execute(
            "SELECT id, title, member_id, provider, updated_at FROM chats"
            " WHERE history != '[]' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def delete(chat_id: str) -> None:
    with tx() as conn:
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))


def purge_empty() -> None:
    """Drop chats that never received a message.

    Opening the app creates a session; if the visitor never types, that row is
    noise. They are hidden from the listing anyway, this just stops them
    accumulating.
    """
    with tx() as conn:
        conn.execute("DELETE FROM chats WHERE history = '[]'")


def delete_all() -> None:
    with tx() as conn:
        conn.execute("DELETE FROM chats")
