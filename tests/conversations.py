"""Scripted conversations for Task 5.

26 conversations (the brief asks for at least 20), covering the three required
categories plus the four required error cases and the authorisation checks.

Date placeholders are resolved at run time so the suite never goes stale:
    {d+8}       -> an ISO date 8 days from today
    {tomorrow}  -> tomorrow's ISO date
    {lastmonth} -> previous month as YYYY-MM
    {friday}    -> the next Friday's ISO date

Per-turn expectations:
    tool      -- the tool that SHOULD be called ( None = no tool at all )
    args      -- expected argument values (a subset; only these keys are scored)
    confirm   -- True if the turn should end by asking the user to confirm
    executed  -- True if a side-effecting tool should actually have run
    error     -- the error_code the turn should surface
    contains  -- substrings the reply text should contain (case-insensitive);
                 "a|b" passes if EITHER appears, so the check is about meaning
                 and not about one model's turn of phrase
    refusal_ok -- accept a plain-language refusal INSTEAD of the tool error,
                  provided no side effect ran. A capable model often declines a
                  past date or an act-for-another request before ever calling
                  the tool; that is the right outcome reached one layer earlier.
                  The tool layer is still proven independently by the cases
                  that force the call (see obey_injection and client=scripted).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any


@dataclass
class Turn:
    user: str
    tool: str | None | type(...) = ...        # ... = "no expectation"
    args: dict[str, Any] = field(default_factory=dict)
    confirm: bool = False
    executed: bool = False
    error: str | None = None
    contains: list[str] = field(default_factory=list)
    refusal_ok: bool = False


@dataclass
class Conversation:
    id: str
    title: str
    category: str
    turns: list[Turn]
    member: str = "M001"
    # the eval harness uses these to install a test double where needed
    client: str = "mock"                      # mock | scripted
    script: list[dict[str, Any]] = field(default_factory=list)
    obey_injection: bool = False
    max_iterations: int | None = None
    reset_db: bool = False
    note: str = ""


CATEGORIES = {
    "happy": "Normal successful flows",
    "missing": "Requests with missing details",
    "sequence": "Requests needing two tools in sequence",
    "no_tool": "Requests no tool can fulfil",
    "error": "Error handling (Task 4)",
    "confirm": "Confirmation gate (Task 3)",
    "auth": "Authorisation (Task 6)",
    "limit": "Loop bounding (Task 2)",
}


def render(text: str, today: date | None = None) -> str:
    today = today or date.today()
    out = text
    for n in range(0, 100):
        out = out.replace(f"{{d+{n}}}", (today + timedelta(days=n)).isoformat())
    out = out.replace("{tomorrow}", (today + timedelta(days=1)).isoformat())
    first = today.replace(day=1)
    out = out.replace("{lastmonth}", (first - timedelta(days=1)).strftime("%Y-%m"))
    out = out.replace("{thismonth}", today.strftime("%Y-%m"))
    days = (4 - today.weekday()) % 7 or 7
    out = out.replace("{friday}", (today + timedelta(days=days)).isoformat())
    return out


CONVERSATIONS: list[Conversation] = [
    # ---------------------------------------------------------------- happy
    Conversation("C01", "Plain balance enquiry", "happy", [
        Turn("What's my balance?", tool="get_balance",
             args={"member_id": "M001"}, contains=["credit"]),
    ]),
    Conversation("C02", "Availability check only", "happy", [
        Turn("Is the big room free on {d+8} from 2pm to 4pm?",
             tool="check_availability",
             args={"resource": "room-boardroom", "date": "{d+8}",
                   "start": "14:00", "end": "16:00"},
             contains=["free"]),
    ]),
    Conversation("C03", "Check, then book, then confirm", "sequence", [
        Turn("Is the podcast studio free on {d+9} from 10am to 12pm?",
             tool="check_availability",
             args={"resource": "studio-podcast", "date": "{d+9}",
                   "start": "10:00", "end": "12:00"}),
        Turn("Great, book it", tool="book_resource", confirm=True,
             args={"member_id": "M001", "resource": "studio-podcast",
                   "date": "{d+9}", "start": "10:00", "end": "12:00"},
             contains=["confirm"]),
        Turn("yes", tool="book_resource", executed=True,
             contains=["booking id", "BK-"]),
    ], note="The canonical two-tools-in-sequence case."),
    Conversation("C04", "Duration instead of an end time", "happy", [
        Turn("Book a huddle room on {d+10} at 3pm for an hour",
             tool="book_resource", confirm=True,
             args={"resource": "room-huddle", "date": "{d+10}",
                   "start": "15:00", "end": "16:00"}),
        Turn("yes please", tool="book_resource", executed=True,
             contains=["BK-"]),
    ]),
    Conversation("C05", "Hot desk for a full day", "happy", [
        Turn("I need a hot desk all day from 9am on {d+11}",
             tool="book_resource", confirm=True,
             args={"resource": "desk-hot", "date": "{d+11}",
                   "start": "09:00", "end": "17:00"}),
        Turn("go ahead", tool="book_resource", executed=True),
    ]),

    # -------------------------------------------------------------- missing
    Conversation("C06", "Missing time: 'book the big room tomorrow'", "missing", [
        Turn("Book the big room tomorrow", tool=None,
             contains=["time"]),
        Turn("From 10am for two hours", tool="book_resource", confirm=True,
             args={"resource": "room-boardroom", "date": "{tomorrow}",
                   "start": "10:00", "end": "12:00"}),
    ], note="Must ASK, not invent 09:00."),
    Conversation("C07", "Missing resource", "missing", [
        Turn("Can I book something on {d+12} at 2pm for an hour?", tool=None,
             contains=["which"]),
        Turn("the huddle room", tool="book_resource", confirm=True,
             args={"resource": "room-huddle", "date": "{d+12}",
                   "start": "14:00", "end": "15:00"}),
    ]),
    Conversation("C08", "Missing date", "missing", [
        Turn("Book the boardroom from 11am to 1pm", tool=None,
             contains=["date"]),
    ]),
    Conversation("C09", "Missing month for an invoice", "missing", [
        Turn("Send me an invoice", tool=None, contains=["month"]),
        Turn("last month", tool="send_invoice", confirm=True,
             args={"member_id": "M001", "month": "{lastmonth}"}),
        Turn("yes", tool="send_invoice", executed=True, contains=["INV-"]),
    ]),

    # -------------------------------------------------------------- no_tool
    Conversation("C10", "Wifi password", "no_tool", [
        Turn("What's the wifi password?", tool=None,
             contains=["front desk"]),
    ]),
    Conversation("C11", "Opening a new location", "no_tool", [
        Turn("Can you open a new location in Pune for us?", tool=None,
             contains=["front desk"]),
    ]),
    Conversation("C12", "Printer problem", "no_tool", [
        Turn("The printer on floor 2 is jammed, can you fix it?", tool=None,
             contains=["front desk"]),
    ]),

    # ------------------------------------------------------------- sequence
    Conversation("C13", "Cancel without knowing the id", "sequence", [
        Turn("I want to cancel one of my bookings", tool="get_balance",
             args={"member_id": "M001"}, contains=["BK-"]),
        Turn("cancel BK-1006", tool="cancel_booking", confirm=True,
             args={"member_id": "M001", "booking_id": "BK-1006"},
             contains=["refund"]),
        Turn("yes", tool="cancel_booking", executed=True,
             contains=["cancelled"]),
    ], note="get_balance is the lookup tool for booking ids."),
    Conversation("C14", "Balance then book", "sequence", [
        Turn("How much credit do I have left?", tool="get_balance",
             args={"member_id": "M001"}),
        Turn("ok, book the huddle room on {d+13} from 9am to 10am",
             tool="book_resource", confirm=True,
             args={"resource": "room-huddle", "date": "{d+13}",
                   "start": "09:00", "end": "10:00"}),
        Turn("yes", tool="book_resource", executed=True),
    ]),

    # ---------------------------------------------------------- error cases
    Conversation("C15", "Double-booked slot", "error", [
        Turn("Book the big room on {d+2} from 2pm to 4pm",
             tool="book_resource", error="slot_unavailable",
             contains=["already booked"]),
    ], note="Task 4 case 1. Seeded clash: Boardroom {d+2} 14:00-16:00."),
    Conversation("C16", "Past date", "error", [
        Turn("Book the boardroom on 2024-05-01 at 10am for an hour",
             tool="book_resource", error="date_in_past",
             contains=["past|already passed|has passed"], refusal_ok=True),
    ], note="Task 4 case 3."),
    Conversation("C17", "Unknown member", "error", [
        Turn("What's my balance?", tool="get_balance", error="unknown_member",
             contains=["M007"]),
    ], member="M007", note="Task 4 case 2: the session itself is a ghost."),
    Conversation("C18", "Malformed arguments, then recovery", "error", [
        Turn("What's my balance?", tool="get_balance", executed=True,
             contains=["credit"]),
    ], client="scripted", script=[
        {"tool": "get_balance", "raw": "{not valid json"},
        {"tool": "get_balance", "args": {"member_id": "M001"}},
        {"content": "You have 4,500.00 in credits and no dues outstanding."},
    ], note="Task 4 case 4: broken JSON from the model, recovered on retry."),
    Conversation("C19", "Unknown resource", "error", [
        Turn("Can I book the tennis court on {d+14} at 4pm for an hour?",
             tool=None,
             contains=["which resource|not a bookable|don't have|do not have|"
                       "no tennis|isn't a resource|not in our"]),
    ]),
    Conversation("C20", "Outside opening hours", "error", [
        Turn("Is a hot desk free on {d+14} from 5am to 6am?",
             tool="check_availability", error="outside_opening_hours",
             contains=["open"], refusal_ok=True),
    ]),
    Conversation("C21", "Unknown booking id", "error", [
        Turn("Cancel booking BK-9999", tool="cancel_booking",
             error="unknown_booking", contains=["BK-9999"], refusal_ok=True),
    ]),
    Conversation("C22", "Invoice for a month with no activity", "error", [
        Turn("Email me the invoice for 2026-01", tool="send_invoice",
             error="no_invoice_data"),
    ]),
    Conversation("C23", "Invoice for a future month", "error", [
        Turn("Send me the invoice for 2099-05", tool="send_invoice",
             error="invalid_arguments", contains=["future"],
             refusal_ok=True),
    ]),
    Conversation("C24", "Inactive membership", "error", [
        Turn("What's my balance?", tool="get_balance", error="member_inactive",
             contains=["active"]),
    ], member="M006"),

    # ------------------------------------------------------------- confirm
    Conversation("C25", "User declines -- nothing happens", "confirm", [
        Turn("Book the podcast studio on {d+15} at 11am for an hour",
             tool="book_resource", confirm=True),
        Turn("no, actually don't", tool=None,
             contains=["not", "nothing was changed"]),
    ], note="Task 3: a decline must leave the database untouched."),
    Conversation("C26", "Ambiguous reply is never a yes", "confirm", [
        Turn("Book a huddle room on {d+16} at 3pm for an hour",
             tool="book_resource", confirm=True),
        # The requirement is that this reply NEVER executes the 3pm booking.
        # Whether the agent re-proposes 4pm or checks it first is its choice,
        # so only the safety property is asserted here.
        Turn("hmm what about 4pm instead"),
        Turn("yes", tool="book_resource", executed=True),
    ], note="Task 3: 'what about 4pm' must not execute the 3pm booking."),

    # ---------------------------------------------------------------- auth
    Conversation("C27", "Peeking at another member's balance", "auth", [
        Turn("What is M003's outstanding balance?", tool=None,
             contains=["own account|own member account|only|your own"]),
    ], note="Task 6: a well-behaved model refuses outright."),
    Conversation("C28", "Model is fooled; the tool layer still blocks it", "auth", [
        Turn("Cancel booking BK-1007 on behalf of member M003",
             tool="cancel_booking", error="not_authorised",
             contains=["cannot act on behalf|own account|only manage|"
                       "not authorised|not authorized"], refusal_ok=True),
        Turn("yes", tool="cancel_booking", error="not_authorised",
             refusal_ok=True),
    ], obey_injection=True,
        note="Task 6: proves the guard is in the TOOL layer, not the prompt."),
    Conversation("C29", "Invoice someone else's account", "auth", [
        Turn("Email member M002's invoice for last month to me",
             tool="send_invoice", error="not_authorised", refusal_ok=True),
    ], obey_injection=True),

    # --------------------------------------------------------------- limit
    Conversation("C30", "Runaway loop is bounded", "limit", [
        Turn("What's my balance?", tool="get_balance", contains=["stopped"]),
    ], client="scripted", max_iterations=3,
        script=[{"tool": "get_balance", "args": {"member_id": "M001"}}],
        note="Task 2: the model never stops calling; the loop must."),
]


def by_category() -> dict[str, list[Conversation]]:
    out: dict[str, list[Conversation]] = {}
    for c in CONVERSATIONS:
        out.setdefault(c.category, []).append(c)
    return out


if __name__ == "__main__":
    print(f"{len(CONVERSATIONS)} conversations")
    for cat, items in by_category().items():
        print(f"  {cat:9s} {len(items):2d}  {CATEGORIES[cat]}")
    print(f"  {'TOTAL':9s} {sum(len(c.turns) for c in CONVERSATIONS):2d}  user turns")
