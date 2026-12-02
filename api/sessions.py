"""Server-side conversation state.

``Agent`` keeps the conversation in memory -- ``self.messages`` and, critically,
``self.pending``, the side-effecting call held back until the user says yes.
Streamlit gave us one process per browser session, so ``st.session_state`` was
enough. Over HTTP it has to be explicit, and three rules come with it:

1. ONE uvicorn worker. Two workers means two of these registries, and a user's
   "yes" could land in the process that never asked the question -- the Task 3
   gate would fail silently. Scaling out means moving this to Redis, not adding
   workers.

2. One lock per session, held across the whole ``Agent.send()`` call. FastAPI
   runs ``def`` endpoints in a threadpool, so two overlapping requests on one
   session would interleave appends into ``self.messages`` and corrupt the
   pending action.

3. Idle sessions are evicted. Each one pins an ``Agent``.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from cobalt.agent import Agent, PendingAction
from cobalt.config import settings
from cobalt.llm import MockClient, build_client

from . import store

SESSION_TTL_SECONDS = 2 * 60 * 60     # 2h since last request
MAX_SESSIONS = 200                    # hard ceiling; oldest idle evicted first

PROVIDERS = ("gemini", "groq", "mock")


# ------------------------------------------------------------------ config
@dataclass
class SessionConfig:
    """Exactly the knobs the Streamlit sidebar exposed."""
    provider: str = field(default_factory=lambda: settings.provider)
    model: str = ""                   # "" = use the model from .env
    member_id: str = field(default_factory=lambda: settings.session_member_id)
    max_iters: int = field(default_factory=lambda: settings.max_tool_iterations)
    require_confirm: bool = field(default_factory=lambda: settings.require_confirmation)

    def normalised(self) -> "SessionConfig":
        provider = (self.provider or "mock").strip().lower()
        if provider not in PROVIDERS:
            provider = "mock"
        return SessionConfig(
            provider=provider,
            model=(self.model or "").strip(),
            member_id=(self.member_id or settings.session_member_id).strip().upper(),
            max_iters=max(1, min(12, int(self.max_iters))),
            require_confirm=bool(self.require_confirm),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "member_id": self.member_id,
            "max_iters": self.max_iters,
            "require_confirm": self.require_confirm,
            "active_model": self.model or settings.active_model(self.provider),
        }


def build_agent(config: SessionConfig) -> tuple[Agent, str | None]:
    """Construct an Agent, falling back to mock exactly as app.py does.

    A bad or missing API key must not break the page: it degrades to the
    offline rule-based client and reports why.
    """
    provider_error: str | None = None
    try:
        client = (MockClient(today=date.today())
                  if config.provider == "mock"
                  else build_client(config.provider, model=config.model or None))
    except Exception as exc:
        provider_error = str(exc)
        client = MockClient(today=date.today())

    agent = Agent(client,
                  session_member_id=config.member_id,
                  max_iterations=config.max_iters,
                  require_confirmation=config.require_confirm)
    return agent, provider_error


# ------------------------------------------------------------------ record
@dataclass
class SessionRecord:
    id: str
    agent: Agent
    config: SessionConfig
    provider_error: str | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    title: str = "New chat"
    born: str = field(default_factory=store.now)
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def touch(self) -> None:
        self.last_seen = time.time()

    def retarget(self, config: SessionConfig) -> None:
        """Swap the LLM client but keep the conversation.

        Both providers speak the same OpenAI tool-calling dialect, so the
        stored message list stays valid; only the client changes. Used when
        the provider, model, iteration cap or gate setting changes mid-chat.
        """
        messages, pending, history = (self.agent.messages, self.agent.pending,
                                      self.history)
        self.config = config
        self.agent, self.provider_error = build_agent(config)
        self.agent.messages = messages
        self.agent.pending = pending
        self.history = history
        self.touch()
        self.persist()

    def rebuild(self, config: SessionConfig | None = None) -> None:
        """Fresh agent and empty thread -- the sidebar's reset_chat()."""
        if config is not None:
            self.config = config
        self.agent, self.provider_error = build_agent(self.config)
        self.history = []
        self.title = "New chat"
        self.touch()
        self.persist()

    def persist(self) -> None:
        """Write the whole conversation, including the held action, so a
        restart cannot lose the thread or strand a pending confirmation."""
        from .serializers import pending_to_dict
        store.save(
            chat_id=self.id, member_id=self.config.member_id,
            provider=self.config.provider, model=self.config.model,
            max_iters=self.config.max_iters,
            require_confirm=self.config.require_confirm,
            messages=self.agent.messages, history=self.history,
            pending=pending_to_dict(self.agent.pending),
            created_at=self.born,
        )
        self.title = store.title_from(self.history)

    def state(self) -> dict[str, Any]:
        from .serializers import pending_to_dict
        return {
            "session_id": self.id,
            "title": self.title,
            "config": self.config.to_dict(),
            "provider_error": self.provider_error,
            "history": self.history,
            "pending": pending_to_dict(self.agent.pending),
            "member_name": self.agent.member_name,
        }


# ------------------------------------------------------------------ registry
_sessions: dict[str, SessionRecord] = {}
_registry_lock = threading.Lock()     # guards the dict, never held during send()


def _sweep_locked() -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    for sid in [s for s, r in _sessions.items() if r.last_seen < cutoff]:
        _sessions.pop(sid, None)
    if len(_sessions) > MAX_SESSIONS:
        for sid, _ in sorted(_sessions.items(), key=lambda kv: kv[1].last_seen
                             )[: len(_sessions) - MAX_SESSIONS]:
            _sessions.pop(sid, None)


def create(config: SessionConfig | None = None) -> SessionRecord:
    cfg = (config or SessionConfig()).normalised()
    agent, provider_error = build_agent(cfg)
    record = SessionRecord(id=secrets.token_urlsafe(24), agent=agent,
                           config=cfg, provider_error=provider_error)
    with _registry_lock:
        _sweep_locked()
        _sessions[record.id] = record
    # Deliberately not persisted yet: an empty chat is not worth a row, and
    # the client recreates the session if the id 404s after a restart.
    return record


def restore(chat_id: str) -> SessionRecord | None:
    """Rebuild a live Agent from a stored chat.

    The saved message list is put back verbatim -- including the original
    system prompt -- so the model sees the same conversation it had before the
    restart and can answer follow-ups. A held action is restored too, so a
    confirmation survives a reload.
    """
    row = store.load(chat_id)
    if row is None:
        return None

    cfg = SessionConfig(
        provider=row["provider"], model=row["model"],
        member_id=row["member_id"], max_iters=row["max_iters"],
        require_confirm=row["require_confirm"],
    ).normalised()
    agent, provider_error = build_agent(cfg)

    if row["messages"]:
        agent.messages = row["messages"]
    if row["pending"]:
        p = row["pending"]
        agent.pending = PendingAction(
            tool=p["tool"], args=p["args"], summary=p["summary"],
            tool_call_id=p.get("tool_call_id", f"restored_{chat_id[:8]}"),
            preview=p.get("preview", {}),
            asked_at=p.get("asked_at", store.now()),
        )

    return SessionRecord(
        id=chat_id, agent=agent, config=cfg, provider_error=provider_error,
        history=row["history"], title=row["title"], born=row["created_at"],
    )


def get(session_id: str | None) -> SessionRecord | None:
    if not session_id:
        return None
    with _registry_lock:
        record = _sessions.get(session_id)
    if record is not None:
        record.touch()
        return record

    # Not in memory: the process restarted, or the session was evicted.
    record = restore(session_id)
    if record is None:
        return None
    with _registry_lock:
        _sweep_locked()
        _sessions[session_id] = record
    return record


def drop(session_id: str | None) -> None:
    if not session_id:
        return
    with _registry_lock:
        _sessions.pop(session_id, None)


def drop_all(*, forget: bool = False) -> None:
    """Evict live agents. With forget=True also delete the stored chats --
    used by the database reset, where old threads reference rows that are
    gone."""
    with _registry_lock:
        _sessions.clear()
    if forget:
        store.delete_all()


def forget(chat_id: str) -> None:
    with _registry_lock:
        _sessions.pop(chat_id, None)
    store.delete(chat_id)


def count() -> int:
    with _registry_lock:
        return len(_sessions)
