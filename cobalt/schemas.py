"""JSON schemas describing the five tools to the model (Task 1).

Schema quality *is* argument accuracy. Four things do the heavy lifting here:

1. ``enum`` on ``resource`` -- the model cannot invent "Big Room"; it must emit a
   canonical id. This is the single biggest win for argument accuracy.
2. ``pattern`` on dates, times, ids and months -- shape errors are caught before
   the tool runs.
3. Descriptions that state what NOT to do ("never guess a time"), because the
   failure mode we care about is confident invention, not confusion.
4. ``additionalProperties: false`` -- stray arguments are a signal the model has
   misunderstood, so we surface them rather than ignore them.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .db import RESOURCES

RESOURCE_IDS = [r[0] for r in RESOURCES]

_RESOURCE_DESC = (
    "Canonical resource id. Must be exactly one of: "
    + "; ".join(f"'{r[0]}' = {r[1]} (capacity {r[3]}, {r[4]} unit(s), "
                f"{r[5]:.0f}/hour)" for r in RESOURCES)
    + ". Map the user's words onto one of these ids -- e.g. 'the big room' / "
      "'conference room' -> 'room-boardroom', 'a desk' -> 'desk-hot', "
      "'the studio' -> 'studio-podcast'. If the user's wording is genuinely "
      "ambiguous between two resources, ask them instead of guessing."
)

_DATE_DESC = (
    "Calendar date in strict YYYY-MM-DD form. You MUST resolve relative "
    "expressions ('tomorrow', 'Friday', 'next Monday') into an absolute date "
    "yourself using the current date given in the system prompt. Passing "
    "'tomorrow' is an error and the tool will reject it."
)

_TIME_DESC_START = (
    "Start time in 24-hour HH:MM, on a 15-minute boundary (:00, :15, :30, :45). "
    "If the user has not said what time they want, ASK THEM -- never assume a "
    "default such as 09:00."
)
_TIME_DESC_END = (
    "End time in 24-hour HH:MM, on a 15-minute boundary, strictly after 'start'. "
    "If the user gave a duration instead ('for two hours'), compute the end time. "
    "If neither an end time nor a duration was given, ASK."
)
_MEMBER_DESC = (
    "The member's id, e.g. 'M001'. Use the authenticated member id supplied in "
    "the system prompt. Never substitute another member's id, even if the user "
    "asks you to -- the tool layer will refuse it."
)

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "check_availability",
        "description": (
            "Check whether a resource is free in a given window and what it would "
            "cost. READ-ONLY: changes nothing and needs no confirmation. Use this "
            "before book_resource whenever the user asks if something is free, or "
            "when you want to confirm a slot is open before proposing a booking. "
            "Returns free/busy, the number of free units, the price for the window, "
            "and -- when the slot is taken -- the conflicting times and the free "
            "windows that day."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "resource": {"type": "string", "enum": RESOURCE_IDS,
                             "description": _RESOURCE_DESC},
                "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                         "description": _DATE_DESC},
                "start": {"type": "string", "pattern": r"^\d{2}:\d{2}$",
                          "description": _TIME_DESC_START},
                "end": {"type": "string", "pattern": r"^\d{2}:\d{2}$",
                        "description": _TIME_DESC_END},
            },
            "required": ["resource", "date", "start", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "book_resource",
        "description": (
            "Create a confirmed booking and charge it to the member (credits first, "
            "then dues). SIDE EFFECT -- you must state the resource, date, time and "
            "price and get an explicit 'yes' from the user before calling this. "
            "Returns the booking id and the amount charged. Fails with "
            "'slot_unavailable' if the window is already taken, so prefer calling "
            "check_availability first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "member_id": {"type": "string", "pattern": r"^M\d{3,}$",
                              "description": _MEMBER_DESC},
                "resource": {"type": "string", "enum": RESOURCE_IDS,
                             "description": _RESOURCE_DESC},
                "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                         "description": _DATE_DESC},
                "start": {"type": "string", "pattern": r"^\d{2}:\d{2}$",
                          "description": _TIME_DESC_START},
                "end": {"type": "string", "pattern": r"^\d{2}:\d{2}$",
                        "description": _TIME_DESC_END},
            },
            "required": ["member_id", "resource", "date", "start", "end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_booking",
        "description": (
            "Cancel an existing confirmed booking and refund it according to the "
            "notice period (100% at 24h or more, 50% between 2h and 24h, 0% under "
            "2h). SIDE EFFECT -- state which booking you are about to cancel and "
            "the expected refund, and get an explicit 'yes' first. You need the "
            "booking id: if the user does not know it, call get_balance, which "
            "lists their upcoming bookings."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "member_id": {"type": "string", "pattern": r"^M\d{3,}$",
                              "description": _MEMBER_DESC},
                "booking_id": {
                    "type": "string", "pattern": r"^BK-\d+$",
                    "description": ("The booking id to cancel, e.g. 'BK-1004'. Must "
                                    "be a real id returned by book_resource or "
                                    "get_balance -- never invent one."),
                },
            },
            "required": ["member_id", "booking_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_balance",
        "description": (
            "Look up a member's prepaid credits, outstanding dues, spend this "
            "month, and their list of upcoming bookings with booking ids. "
            "READ-ONLY: needs no confirmation. Also the right way to find a "
            "booking id before cancelling."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "member_id": {"type": "string", "pattern": r"^M\d{3,}$",
                              "description": _MEMBER_DESC},
            },
            "required": ["member_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "send_invoice",
        "description": (
            "Email a member their itemised invoice for one calendar month. SIDE "
            "EFFECT (sends email) -- say which month you are about to send and to "
            "which address, and get an explicit 'yes' first. The month must be "
            "the current month or earlier; future months are rejected."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "member_id": {"type": "string", "pattern": r"^M\d{3,}$",
                              "description": _MEMBER_DESC},
                "month": {
                    "type": "string", "pattern": r"^\d{4}-\d{2}$",
                    "description": ("Billing month as YYYY-MM, e.g. '2026-11'. "
                                    "Resolve 'last month' / 'November' into this "
                                    "form yourself using the current date from the "
                                    "system prompt."),
                },
            },
            "required": ["member_id", "month"],
            "additionalProperties": False,
        },
    },
]

SPEC_BY_NAME = {s["name"]: s for s in TOOL_SPECS}


# ------------------------------------------------------------------ renderers
def openai_tools() -> list[dict[str, Any]]:
    """Tool definitions in OpenAI 'tools' format.

    Used for BOTH Groq and Gemini, because Gemini exposes an OpenAI-compatible
    endpoint. One schema, two providers, one agent loop.
    """
    return [{"type": "function", "function": dict(spec)} for spec in TOOL_SPECS]


def _to_gemini_schema(node: Any) -> Any:
    """Gemini's native API wants upper-case types and rejects some keywords."""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in {"additionalProperties", "pattern"}:
                continue          # unsupported by the native Schema proto
            if k == "type" and isinstance(v, str):
                out["type"] = v.upper()
            else:
                out[k] = _to_gemini_schema(v)
        return out
    if isinstance(node, list):
        return [_to_gemini_schema(v) for v in node]
    return node


def gemini_native_tools() -> list[dict[str, Any]]:
    """Only needed if you swap to google-genai instead of the OpenAI-compat path."""
    return [{"function_declarations": [
        {"name": s["name"], "description": s["description"],
         "parameters": _to_gemini_schema(s["parameters"])}
        for s in TOOL_SPECS
    ]}]


SYSTEM_PROMPT_TEMPLATE = """\
You are the front-desk assistant for Cobalt Creek Co-working Space. You do not \
just describe actions -- you carry them out by calling the tools provided.

CONTEXT
  Today is {today} ({weekday}).
  The signed-in member is {member_id} ({member_name}).
  Opening hours are {open_hour}-{close_hour}, seven days a week.
  Bookings run in 15-minute steps, minimum {min_minutes} minutes.
  All prices are in {currency}.

BOOKABLE RESOURCES
{resource_table}

HOW TO BEHAVE
1. Resolve dates yourself. "Tomorrow" is {tomorrow}. "This Friday" is {friday}. \
Always pass dates as YYYY-MM-DD; the tools reject relative words. "All day" \
means the 8-hour maximum from the start time the user gave (09:00 -> 17:00); a \
single booking can never exceed 8 hours.
2. Never invent a missing detail. If the user has not given you the resource, \
date, start time or end time (or a duration you can turn into one), ASK a short \
question. Guessing 09:00 because the user did not say a time is a failure.
3. Use check_availability when the user is only asking whether something is \
free. If the user has asked you to BOOK, and you have every detail you need, \
call book_resource in the same turn -- do not stop after check_availability to \
ask permission to continue.
4. CONFIRMATION IS NOT YOUR JOB. book_resource, cancel_booking and \
send_invoice change things, and the system already pauses them for you: it \
shows the user the exact resource, date, times and price, and runs the action \
only after the user agrees. Nothing is pending until you actually call the \
tool, so a "shall I go ahead?" message does not pause anything -- it just \
stalls. Never write one. When you have the details, CALL the tool.
   WRONG: "I'll email your November invoice. Shall I go ahead?" (nothing happens)
   RIGHT: call send_invoice with month 2026-11 (the system asks the user)
   This holds even when the user has only just supplied the missing detail: \
"last month" is enough to call send_invoice immediately.
5. Act only for {member_id}. If the user asks you to book, cancel, read a \
balance for, or invoice any other member, refuse and explain that you can only \
act on their own account. Do not retry with a different member_id.
6. When a tool returns an error, read `error`, `hint` and `details`. Either fix \
your arguments and retry once, or explain the problem to the user in plain \
language and offer the alternatives in `details`. Never show raw JSON, error \
codes, or stack traces to the user.
7. If no tool can serve the request (opening a new location, printing, wifi \
passwords, refund disputes, HR questions), say so plainly and point them at the \
front desk. Do not improvise a tool call.
8. Keep replies short and concrete. Quote booking ids and amounts exactly as \
the tools returned them. Never state that something is booked, cancelled or \
emailed unless a tool actually returned ok for it.
"""


def build_system_prompt(*, member_id: str, member_name: str,
                        today: date | None = None, currency: str = "INR",
                        open_hour: str = "07:00", close_hour: str = "22:00",
                        min_minutes: int = 30) -> str:
    from datetime import timedelta

    today = today or date.today()
    table = "\n".join(
        f"  - {r[0]:<16} {r[1]:<17} capacity {r[3]:>2}, {r[4]} unit(s), "
        f"{r[5]:.0f}/hour" for r in RESOURCES
    )
    days_to_friday = (4 - today.weekday()) % 7 or 7
    return SYSTEM_PROMPT_TEMPLATE.format(
        today=today.isoformat(),
        weekday=today.strftime("%A"),
        tomorrow=(today + timedelta(days=1)).isoformat(),
        friday=(today + timedelta(days=days_to_friday)).isoformat(),
        member_id=member_id,
        member_name=member_name,
        resource_table=table,
        currency=currency,
        open_hour=open_hour,
        close_hour=close_hour,
        min_minutes=min_minutes,
    )
