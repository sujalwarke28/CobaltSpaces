"""FastAPI app: the Cobalt Creek agent over HTTP.

    uvicorn api.main:app --reload --port 8000 --workers 1

One worker, deliberately -- see api/sessions.py.

Endpoint map against the Streamlit original:

    POST   /api/session          bootstrap() + new_agent()
    GET    /api/session          st.session_state read (rehydrate on reload)
    POST   /api/session/message  handle(text)
    PATCH  /api/session/config   the sidebar "changed" branch
    POST   /api/session/new      "New chat"
    GET    /api/members          member_options()
    GET    /api/resources        resource_rows()
    GET    /api/balance          the sidebar account panel
    POST   /api/admin/reset-db   "Reset data"
    GET    /api/health           -

There is deliberately NO /confirm endpoint. The Yes/No buttons post the literal
strings "yes" and "no" to /api/session/message, exactly as app.py calls
handle("yes"). That keeps classify_consent() in cobalt/agent.py the single
source of truth for consent; a second path into the gate is the one most likely
to be probed and the one least likely to be tested.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, Cookie, FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from cobalt.config import settings
from cobalt.db import all_resources, connect, init_db
from cobalt.schemas import TOOL_SPECS
from cobalt.tools import SIDE_EFFECT_TOOLS, execute_tool

from . import sessions as S
from . import store
from .serializers import assistant_history_item, reply_to_dict

COOKIE = "cc_session"
ROOT = Path(__file__).resolve().parent.parent

@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()                 # was st.cache_resource bootstrap()
    store.init()              # durable conversation history
    store.purge_empty()
    yield


app = FastAPI(title="Cobalt Creek Front Desk API", version="1.0.0",
              lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    # Vite dev server. In production the built bundle is served from this same
    # origin (see the StaticFiles mount at the bottom) and CORS is moot.
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ------------------------------------------------------------------ bodies
class ConfigPatch(BaseModel):
    provider: str | None = None
    model: str | None = None
    member_id: str | None = None
    max_iters: int | None = Field(default=None, ge=1, le=12)
    require_confirm: bool | None = None


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


# ------------------------------------------------------------------ helpers
def _resolve(session_id: str | None, cookie: str | None) -> S.SessionRecord:
    """Header first (works through any proxy), then cookie."""
    record = S.get(session_id) or S.get(cookie)
    if record is None:
        raise HTTPException(status_code=404, detail="no_session")
    return record


def _set_cookie(response: Response, session_id: str) -> None:
    response.set_cookie(
        COOKIE, session_id, httponly=True, samesite="lax",
        max_age=S.SESSION_TTL_SECONDS, path="/")


def _patched(config: S.SessionConfig, patch: ConfigPatch) -> S.SessionConfig:
    merged = S.SessionConfig(
        provider=config.provider if patch.provider is None else patch.provider,
        model=config.model if patch.model is None else patch.model,
        member_id=config.member_id if patch.member_id is None else patch.member_id,
        max_iters=config.max_iters if patch.max_iters is None else patch.max_iters,
        require_confirm=(config.require_confirm if patch.require_confirm is None
                         else patch.require_confirm),
    )
    return merged.normalised()


def _meta() -> dict[str, Any]:
    return {
        "currency": settings.currency,
        "currency_symbol": settings.currency_symbol,
        "open_hour": settings.open_hour,
        "close_hour": settings.close_hour,
        "min_minutes": settings.min_minutes,
        "providers": list(S.PROVIDERS),
        "side_effect_tools": sorted(SIDE_EFFECT_TOOLS),
        "tools": [t["name"] for t in TOOL_SPECS],
    }


# ------------------------------------------------------------------ session
@app.post("/api/session")
def create_session(response: Response, patch: ConfigPatch = Body(default=ConfigPatch())
                   ) -> dict[str, Any]:
    record = S.create(_patched(S.SessionConfig(), patch))
    _set_cookie(response, record.id)
    return {**record.state(), "meta": _meta()}


@app.get("/api/session")
def read_session(x_session_id: str | None = Header(default=None),
                 cc_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    record = _resolve(x_session_id, cc_session)
    return {**record.state(), "meta": _meta()}


@app.post("/api/session/message")
def post_message(body: MessageBody,
                 x_session_id: str | None = Header(default=None),
                 cc_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    record = _resolve(x_session_id, cc_session)
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="empty_message")

    # The lock spans the whole turn: no interleaving into agent.messages, and
    # no second request slipping past a pending confirmation.
    with record.lock:
        record.history.append({"role": "user", "text": text})
        reply = record.agent.send(text)
        record.history.append(assistant_history_item(reply))
        record.touch()
        record.persist()
        return {"reply": reply_to_dict(reply), "state": record.state()}


@app.patch("/api/session/config")
def patch_config(patch: ConfigPatch,
                 x_session_id: str | None = Header(default=None),
                 cc_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    record = _resolve(x_session_id, cc_session)
    with record.lock:
        merged = _patched(record.config, patch)
        if merged == record.config:
            return {**record.state(), "meta": _meta()}

        # The member is named in the system prompt and authorised against by
        # the tool layer, so changing it has to start a clean thread. Anything
        # else only swaps the client, and the conversation carries on.
        if merged.member_id != record.config.member_id:
            record.rebuild(merged)
        else:
            record.retarget(merged)
        return {**record.state(), "meta": _meta()}


@app.post("/api/session/new")
def new_chat(x_session_id: str | None = Header(default=None),
             cc_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    record = _resolve(x_session_id, cc_session)
    with record.lock:
        record.rebuild()
        return {**record.state(), "meta": _meta()}


# ------------------------------------------------------------------ chats
@app.get("/api/chats")
def list_chats() -> dict[str, Any]:
    """Past conversations, newest first, for the sidebar."""
    return {"chats": store.listing()}


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str) -> dict[str, Any]:
    S.forget(chat_id)
    return {"ok": True}


# ------------------------------------------------------------------ sidebar
@app.get("/api/members")
def list_members() -> dict[str, Any]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT member_id, name, active FROM members ORDER BY member_id"
        ).fetchall()
    finally:
        conn.close()
    return {"members": [
        {"member_id": r["member_id"], "name": r["name"], "active": bool(r["active"]),
         "label": f"{r['member_id']} - {r['name']}"
                  + ("" if r["active"] else " (inactive)")}
        for r in rows]}


@app.get("/api/resources")
def list_resources() -> dict[str, Any]:
    conn = connect()
    try:
        rows = [dict(r) for r in all_resources(conn)]
    finally:
        conn.close()
    for r in rows:
        r["rate_formatted"] = settings.money(r["rate_per_hour"])
    return {"resources": rows}


@app.get("/api/balance")
def balance(member_id: str | None = None,
            x_session_id: str | None = Header(default=None),
            cc_session: str | None = Cookie(default=None)) -> dict[str, Any]:
    """The sidebar account panel.

    session_member_id is set to the member being asked about, matching app.py.
    The tool layer still refuses any OTHER member_id in the arguments, so this
    cannot be used to read across accounts (see docs/SECURITY_NOTE.md).
    """
    if member_id is None:
        record = _resolve(x_session_id, cc_session)
        member_id = record.config.member_id
    member_id = member_id.strip().upper()
    return execute_tool("get_balance", {"member_id": member_id},
                        session_member_id=member_id)


# ------------------------------------------------------------------ admin
@app.post("/api/admin/reset-db")
def reset_db(response: Response) -> dict[str, Any]:
    info = init_db(reset=True)
    # Live agents hold message histories that reference rows that no longer
    # exist; the Streamlit button cleared cache and chat for the same reason.
    S.drop_all(forget=True)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True, "db": info}


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "provider": settings.provider,
        "active_model": settings.active_model(),
        "db": str(settings.db_file),
        "db_exists": settings.db_file.exists(),
        "sessions": S.count(),
        "require_confirmation": settings.require_confirmation,
        "max_tool_iterations": settings.max_tool_iterations,
    }


# ------------------------------------------------------------------ static
# Serve the built React bundle from the same origin when it exists, so the demo
# is one process on one port. Mounted last: /api/* is matched first.
_dist = ROOT / "web" / "dist"
if _dist.is_dir():
    app.mount("/", StaticFiles(directory=str(_dist), html=True), name="web")
