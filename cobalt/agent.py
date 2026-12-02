"""The agent loop and the confirmation gate (Tasks 2, 3 and 4).

Loop shape per user turn:

    user text
      -> model
         -> tool_calls?  yes -> for each call:
                                   malformed JSON?        -> error back to model
                                   side effect + unconfirmed? -> HOLD, ask the user
                                   otherwise              -> execute, result back to model
                                 (loop again, bounded by max_iterations)
         -> tool_calls?  no  -> final text, turn ends

The confirmation gate is enforced *in this loop*, not in the prompt. A
side-effecting tool call is intercepted, previewed read-only, described to the
user, and parked in ``self.pending``. It is executed only after the next user
message is classified as an explicit yes -- and it is executed with the
arguments captured at hold time, so the model cannot quietly change them
between the question and the answer.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .config import settings
from .db import get_member
from . import db as dbm
from .llm import AssistantTurn, ChatClient, ToolCall, build_client
from .schemas import build_system_prompt, openai_tools
from .tools import SIDE_EFFECT_TOOLS, execute_tool, preview_action

# ------------------------------------------------------------------ consent
_AFFIRM_EXACT = {
    "y", "yes", "yeah", "yep", "yup", "ya", "yaa", "sure", "ok", "okay", "k",
    "confirm", "confirmed", "affirmative", "correct", "right", "indeed",
    "absolutely", "definitely", "please", "aye", "do it", "go", "go ahead",
}
_AFFIRM_PHRASES = [
    "yes please", "yes do it", "yes go ahead", "yes that's right", "thats right",
    "that's right", "go ahead", "please do", "please go ahead", "do it",
    "book it", "book that", "cancel it", "cancel that", "send it", "send that",
    "proceed", "confirm it", "confirm that", "sounds good", "looks good",
    "lets do it", "let's do it", "go for it", "i confirm", "yes confirm",
    "that works", "perfect", "all good", "fine by me", "yes thanks",
]
_DECLINE_EXACT = {
    "n", "no", "nope", "nah", "never", "stop", "abort", "cancel", "dont", "don't",
    "negative", "wait", "hold", "hold on", "skip",
}
_DECLINE_PHRASES = [
    "no thanks", "no thank you", "not now", "never mind", "nevermind",
    "forget it", "leave it", "don't", "do not", "dont do", "hold off",
    "not yet", "changed my mind", "on second thought", "actually no", "abort",
]


def classify_consent(text: str) -> str:
    """Return 'affirm', 'decline' or 'unclear'.

    Deliberately conservative: anything that is not recognisably a yes is NOT a
    yes. 'unclear' makes the loop drop the pending action and treat the message
    as a fresh request, so no side effect can ever ride on an ambiguous reply.
    """
    t = (text or "").strip().lower()
    t = re.sub(r"[.!,;:\s]+$", "", t)
    t = re.sub(r"^(ok|okay|alright|sure)[,\s]+(?=\w)", "", t)
    if not t:
        return "unclear"
    if t in _AFFIRM_EXACT:
        return "affirm"
    if t in _DECLINE_EXACT:
        return "decline"
    # phrase match, longest first so "no thanks" beats a bare "no"
    for p in sorted(_DECLINE_PHRASES, key=len, reverse=True):
        if p in t:
            return "decline"
    for p in sorted(_AFFIRM_PHRASES, key=len, reverse=True):
        if p in t:
            return "affirm"
    if re.match(r"^(yes|yeah|yep|yup|sure|ok|okay|confirm)\b", t):
        return "affirm"
    if re.match(r"^(no|nope|nah)\b", t):
        return "decline"
    return "unclear"


# ------------------------------------------------------------------ records
@dataclass
class PendingAction:
    """A side-effecting call held back until the user says yes."""
    tool: str
    args: dict[str, Any]
    summary: str
    tool_call_id: str
    preview: dict[str, Any] = field(default_factory=dict)
    asked_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


@dataclass
class ToolInvocation:
    """One tool call as it actually happened. The eval harness reads these."""
    name: str
    args: dict[str, Any]
    result: dict[str, Any] | None = None
    ok: bool | None = None
    error_code: str | None = None
    held_for_confirmation: bool = False
    executed: bool = False
    malformed: bool = False
    raw_arguments: str = ""
    duration_ms: int = 0


@dataclass
class Event:
    """UI-facing trace of one step in the turn."""
    kind: str          # assistant | tool_call | tool_result | confirm_request
                       # | confirm_granted | confirm_declined | confirm_dropped
                       # | malformed_args | limit_reached | provider_error
    text: str = ""
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentReply:
    text: str
    events: list[Event] = field(default_factory=list)
    invocations: list[ToolInvocation] = field(default_factory=list)
    pending: PendingAction | None = None
    iterations: int = 0
    stop_reason: str = "final"   # final | awaiting_confirmation | max_iterations
                                 # | provider_error
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: int = 0

    @property
    def tool_names(self) -> list[str]:
        return [i.name for i in self.invocations]

    @property
    def executed_tools(self) -> list[str]:
        return [i.name for i in self.invocations if i.executed]


# ------------------------------------------------------------------ the agent
class Agent:
    def __init__(self, client: ChatClient | None = None, *,
                 session_member_id: str | None = None,
                 member_name: str | None = None,
                 today: date | None = None,
                 require_confirmation: bool | None = None,
                 max_iterations: int | None = None,
                 db_file: Any = None) -> None:
        self.client = client or build_client()
        self.session_member_id = (session_member_id or settings.session_member_id).upper()
        self.today = today or date.today()
        self.require_confirmation = (settings.require_confirmation
                                     if require_confirmation is None
                                     else require_confirmation)
        self.max_iterations = max_iterations or settings.max_tool_iterations
        self.db_file = db_file
        self.tools = openai_tools()

        if member_name is None:
            with dbm.tx(db_file) as conn:
                row = get_member(conn, self.session_member_id)
                member_name = row["name"] if row else "Unknown member"
        self.member_name = member_name

        self.messages: list[dict[str, Any]] = []
        self.pending: PendingAction | None = None
        self.transcript: list[dict[str, str]] = []   # plain user/assistant log
        self.reset()

    # ---------------------------------------------------------------- setup
    def reset(self) -> None:
        self.messages = [{
            "role": "system",
            "content": build_system_prompt(
                member_id=self.session_member_id, member_name=self.member_name,
                today=self.today, currency=settings.currency,
                open_hour=settings.open_hour, close_hour=settings.close_hour,
                min_minutes=settings.min_minutes),
        }]
        self.pending = None
        self.transcript = []

    # ---------------------------------------------------------------- helpers
    def _tool_msg(self, call_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"role": "tool", "tool_call_id": call_id,
                "content": json.dumps(payload, default=str)}

    @staticmethod
    def _assistant_msg(turn: AssistantTurn) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": turn.content or ""}
        if turn.tool_calls:
            calls = []
            for c in turn.tool_calls:
                entry: dict[str, Any] = {
                    "id": c.id, "type": "function",
                    "function": {"name": c.name, "arguments": c.arguments_raw},
                }
                # Replay the provider's opaque passthrough verbatim. Gemini 3.x
                # rejects a function result whose call lost its thought
                # signature, which silently broke every multi-step Gemini turn.
                if c.extra_content:
                    entry["extra_content"] = c.extra_content
                calls.append(entry)
            msg["tool_calls"] = calls
        if getattr(turn, "extra_content", None):
            msg["extra_content"] = turn.extra_content
        return msg

    def _run_tool(self, call: ToolCall) -> tuple[dict[str, Any], ToolInvocation]:
        t0 = time.perf_counter()
        result = execute_tool(call.name, call.arguments,
                              session_member_id=self.session_member_id,
                              today=self.today, db_file=self.db_file)
        inv = ToolInvocation(
            name=call.name, args=dict(call.arguments), result=result,
            ok=bool(result.get("ok")), error_code=result.get("error_code"),
            executed=True, raw_arguments=call.arguments_raw,
            duration_ms=int((time.perf_counter() - t0) * 1000))
        return result, inv

    def _confirmation_text(self, summary: str, preview: dict[str, Any]) -> str:
        note = ""
        d = preview.get("details") or {}
        if d.get("added_to_dues"):
            note = (f" {settings.money(d['paid_from_credits'])} comes off your "
                    f"credits and {settings.money(d['added_to_dues'])} goes to dues.")
        elif d.get("paid_from_credits"):
            note = f" That comes off your credit balance."
        return (f"Just to confirm — you want me to {summary}?{note}\n\n"
                f"Reply **yes** to go ahead, or **no** to stop.")

    # ---------------------------------------------------------------- turn
    def send(self, user_text: str) -> AgentReply:
        """Process one user message and return the assistant's reply."""
        t_start = time.perf_counter()
        reply = AgentReply(text="")
        usage: dict[str, int] = {}

        # ---- 1. is this message answering a confirmation question? --------
        resume_with: PendingAction | None = None
        if self.pending is not None:
            verdict = classify_consent(user_text)
            held = self.pending
            self.messages.append({"role": "user", "content": user_text})
            self.transcript.append({"role": "user", "content": user_text})

            if verdict == "affirm":
                resume_with = held
                self.pending = None
                reply.events.append(Event("confirm_granted", text=held.summary,
                                          tool=held.tool, args=held.args))
            elif verdict == "decline":
                self.pending = None
                text = (f"Understood — I have not gone ahead with that. "
                        f"Nothing was changed. Anything else?")
                self.messages.append({"role": "assistant", "content": text})
                self.transcript.append({"role": "assistant", "content": text})
                reply.events.append(Event("confirm_declined", text=held.summary,
                                          tool=held.tool, args=held.args))
                reply.text = text
                reply.stop_reason = "final"
                reply.latency_ms = int((time.perf_counter() - t_start) * 1000)
                return reply
            else:
                # Not a clear yes -> drop the held action and treat this as new input.
                self.pending = None
                reply.events.append(Event("confirm_dropped", text=held.summary,
                                          tool=held.tool, args=held.args))
        else:
            self.messages.append({"role": "user", "content": user_text})
            self.transcript.append({"role": "user", "content": user_text})

        # ---- 2. an approved action runs first, with the HELD arguments ----
        if resume_with is not None:
            call = ToolCall(id=f"{resume_with.tool_call_id}_confirmed",
                            name=resume_with.tool,
                            arguments_raw=json.dumps(resume_with.args),
                            arguments=dict(resume_with.args))
            self.messages.append({
                "role": "assistant", "content": "",
                "tool_calls": [{"id": call.id, "type": "function",
                                "function": {"name": call.name,
                                             "arguments": call.arguments_raw}}],
            })
            result, inv = self._run_tool(call)
            self.messages.append(self._tool_msg(call.id, result))
            reply.invocations.append(inv)
            reply.events.append(Event("tool_call", tool=call.name, args=call.arguments))
            reply.events.append(Event("tool_result", tool=call.name, result=result))

        # ---- 3. the bounded loop (Task 2) ---------------------------------
        for iteration in range(1, self.max_iterations + 1):
            reply.iterations = iteration
            try:
                turn = self.client.complete(self.messages, self.tools)
            except Exception as exc:
                text = ("I could not reach the language model just now "
                        f"({type(exc).__name__}). Please try again in a moment.")
                reply.events.append(Event("provider_error", text=str(exc)[:300]))
                reply.text = text
                reply.stop_reason = "provider_error"
                self.transcript.append({"role": "assistant", "content": text})
                reply.latency_ms = int((time.perf_counter() - t_start) * 1000)
                return reply

            for k, v in (turn.usage or {}).items():
                usage[k] = usage.get(k, 0) + v

            # --- no tool calls: this is the final answer ---
            if not turn.wants_tools:
                text = (turn.content or "").strip() or "Sorry, I did not catch that."
                self.messages.append({"role": "assistant", "content": text})
                self.transcript.append({"role": "assistant", "content": text})
                reply.events.append(Event("assistant", text=text))
                reply.text = text
                reply.stop_reason = "final"
                reply.usage = usage
                reply.latency_ms = int((time.perf_counter() - t_start) * 1000)
                return reply

            # --- tool calls requested ---
            self.messages.append(self._assistant_msg(turn))
            if turn.content:
                reply.events.append(Event("assistant", text=turn.content.strip()))

            held_now: PendingAction | None = None
            for call in turn.tool_calls:
                # (a) the model emitted unparseable arguments (Task 4, case 4)
                if call.parse_error:
                    payload = {
                        "ok": False, "error_code": "malformed_tool_arguments",
                        "error": (f"Your arguments for {call.name} were not valid "
                                  f"JSON ({call.parse_error})."),
                        "hint": "Re-emit the call with a valid JSON object.",
                        "retryable": True,
                        "details": {"received": call.arguments_raw[:300]},
                    }
                    self.messages.append(self._tool_msg(call.id, payload))
                    reply.invocations.append(ToolInvocation(
                        name=call.name, args={}, result=payload, ok=False,
                        error_code="malformed_tool_arguments", malformed=True,
                        raw_arguments=call.arguments_raw))
                    reply.events.append(Event("malformed_args", tool=call.name,
                                              text=call.parse_error,
                                              result=payload))
                    continue

                needs_ok = (call.name in SIDE_EFFECT_TOOLS
                            and self.require_confirmation
                            and held_now is None)

                # (b) side effect -> preview, then hold for an explicit yes
                if needs_ok:
                    preview = preview_action(
                        call.name, call.arguments,
                        session_member_id=self.session_member_id,
                        today=self.today, db_file=self.db_file)

                    if not preview.get("ok"):
                        # It would fail anyway -- report instead of asking.
                        self.messages.append(self._tool_msg(call.id, preview))
                        reply.invocations.append(ToolInvocation(
                            name=call.name, args=dict(call.arguments),
                            result=preview, ok=False,
                            error_code=preview.get("error_code"),
                            executed=False, raw_arguments=call.arguments_raw))
                        reply.events.append(Event("tool_call", tool=call.name,
                                                  args=call.arguments))
                        reply.events.append(Event("tool_result", tool=call.name,
                                                  result=preview))
                        continue

                    held_now = PendingAction(
                        tool=call.name, args=dict(call.arguments),
                        summary=preview["summary"], tool_call_id=call.id,
                        preview=preview)
                    gate = {
                        "ok": False, "error_code": "confirmation_required",
                        "status": "awaiting_user_confirmation",
                        "error": ("Not executed. This tool has a side effect and "
                                  "needs the user's explicit yes first."),
                        "action_summary": preview["summary"],
                        "hint": ("The user is being asked to confirm now. Do not "
                                 "call this tool again until they answer."),
                        "details": preview.get("details", {}),
                    }
                    self.messages.append(self._tool_msg(call.id, gate))
                    reply.invocations.append(ToolInvocation(
                        name=call.name, args=dict(call.arguments), result=gate,
                        ok=False, error_code="confirmation_required",
                        held_for_confirmation=True, executed=False,
                        raw_arguments=call.arguments_raw))
                    reply.events.append(Event("confirm_request", tool=call.name,
                                              args=call.arguments,
                                              text=preview["summary"],
                                              result=preview.get("details", {})))
                    continue

                # (c) read-only, or already confirmed -> just run it
                result, inv = self._run_tool(call)
                self.messages.append(self._tool_msg(call.id, result))
                reply.invocations.append(inv)
                reply.events.append(Event("tool_call", tool=call.name,
                                          args=call.arguments))
                reply.events.append(Event("tool_result", tool=call.name,
                                          result=result))

            # a held action ends the turn: the ball is with the user
            if held_now is not None:
                self.pending = held_now
                text = self._confirmation_text(held_now.summary, held_now.preview)
                self.messages.append({"role": "assistant", "content": text})
                self.transcript.append({"role": "assistant", "content": text})
                reply.text = text
                reply.pending = held_now
                reply.stop_reason = "awaiting_confirmation"
                reply.usage = usage
                reply.latency_ms = int((time.perf_counter() - t_start) * 1000)
                return reply

        # ---- 4. iteration cap hit (Task 2) --------------------------------
        text = ("I am going round in circles on that one and have stopped to avoid "
                "looping. Nothing further was changed — could you rephrase, or "
                "ask the front desk?")
        self.messages.append({"role": "assistant", "content": text})
        self.transcript.append({"role": "assistant", "content": text})
        reply.events.append(Event("limit_reached",
                                  text=f"stopped after {self.max_iterations} iterations"))
        reply.text = text
        reply.stop_reason = "max_iterations"
        reply.usage = usage
        reply.latency_ms = int((time.perf_counter() - t_start) * 1000)
        return reply
