"""Dataclass -> JSON-safe dict.

The agent returns dataclasses (``AgentReply``, ``Event``, ``PendingAction``)
whose payloads contain whatever a tool put there -- including ``date`` objects,
which ``json.dumps`` refuses. ``app.py`` papered over that with
``json.dumps(..., default=str)`` at each render site. Here it is done once,
centrally, so no endpoint can forget it and 500 on an invoice receipt.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

from cobalt.agent import AgentReply, Event, PendingAction, ToolInvocation


def jsonable(obj: Any) -> Any:
    """Recursively coerce anything a tool may return into JSON primitives.

    Unknown types degrade to ``str`` rather than raising: a weird value in a
    debug payload must never cost the user their reply.
    """
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, (datetime, date, time)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in obj]
    if is_dataclass(obj) and not isinstance(obj, type):
        return jsonable(asdict(obj))
    if hasattr(obj, "keys"):          # sqlite3.Row and friends
        try:
            return {str(k): jsonable(obj[k]) for k in obj.keys()}
        except Exception:             # pragma: no cover
            pass
    return str(obj)


def event_to_dict(ev: Event) -> dict[str, Any]:
    """One step of a turn. The ``kind`` switch in render_tool_block moves to TSX."""
    return {
        "kind": ev.kind,
        "text": ev.text,
        "tool": ev.tool,
        "args": jsonable(ev.args),
        "result": jsonable(ev.result),
    }


def pending_to_dict(p: PendingAction | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "tool": p.tool,
        "args": jsonable(p.args),
        "summary": p.summary,
        "preview": jsonable(p.preview),
        "asked_at": p.asked_at,
    }


def invocation_to_dict(inv: ToolInvocation) -> dict[str, Any]:
    return {
        "name": inv.name,
        "args": jsonable(inv.args),
        "result": jsonable(inv.result),
        "ok": inv.ok,
        "error_code": inv.error_code,
        "held_for_confirmation": inv.held_for_confirmation,
        "executed": inv.executed,
        "malformed": inv.malformed,
        "duration_ms": inv.duration_ms,
    }


def reply_to_dict(reply: AgentReply) -> dict[str, Any]:
    return {
        "text": reply.text,
        "events": [event_to_dict(e) for e in reply.events],
        "invocations": [invocation_to_dict(i) for i in reply.invocations],
        "pending": pending_to_dict(reply.pending),
        "iterations": reply.iterations,
        "stop_reason": reply.stop_reason,
        "usage": jsonable(reply.usage),
        "latency_ms": reply.latency_ms,
    }


def assistant_history_item(reply: AgentReply) -> dict[str, Any]:
    """The assistant bubble as the UI stores it.

    Mirrors app.py: the final-answer ``assistant`` event is dropped from the
    trace because the bubble itself already shows that text.
    """
    return {
        "role": "assistant",
        "text": reply.text,
        "events": [event_to_dict(e) for e in reply.events
                   if e.kind != "assistant" or e.text != reply.text],
        "stop": reply.stop_reason,
        "iterations": reply.iterations,
        "usage": jsonable(reply.usage),
    }
