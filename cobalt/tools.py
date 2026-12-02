"""The five Cobalt Creek tools.

Contract every tool obeys:

* Takes a plain ``dict`` of arguments exactly as the model produced them.
* Returns a JSON-serialisable ``dict``. Success dicts carry ``ok: True``.
* NEVER raises into the agent loop -- ``execute_tool`` converts every
  ``ToolError`` into ``{"ok": False, "error_code": ..., ...}`` so the model can
  read the failure and recover. Unexpected exceptions become a generic
  ``internal_error`` and are logged.
* Side-effecting tools (book / cancel / invoice) are declared in
  ``SIDE_EFFECT_TOOLS`` and are gated by the confirmation step in agent.py.
* Every call is written to ``audit_log`` with its outcome.

Authorisation (Task 6) is enforced HERE, in the tool layer, not in the prompt:
``_authorise`` refuses any member_id other than the session's authenticated one.
"""
from __future__ import annotations

import sqlite3
import traceback
from datetime import date, datetime, timedelta
from typing import Any, Callable

from .config import settings
from . import db as dbm
from . import mailer
from .errors import (
    AuthorizationError,
    BookingAlreadyCancelledError,
    BookingInPastError,
    InactiveMemberError,
    NoInvoiceDataError,
    SlotUnavailableError,
    ToolError,
    UnknownBookingError,
    UnknownMemberError,
    UnknownToolError,
    ValidationError,
)
from .validation import (
    Normalisations,
    parse_date,
    parse_member_id,
    parse_month,
    parse_time,
    require,
    resolve_resource,
    validate_window,
)

SIDE_EFFECT_TOOLS = {"book_resource", "cancel_booking", "send_invoice"}
READ_ONLY_TOOLS = {"check_availability", "get_balance"}
ALL_TOOLS = SIDE_EFFECT_TOOLS | READ_ONLY_TOOLS


# ====================================================================== auth
def _authorise(conn: sqlite3.Connection, claimed: Any, *, tool: str,
               session_member_id: str | None) -> sqlite3.Row:
    """Resolve + authorise a member id.

    This is the single choke point that stops the agent acting for someone else.
    The model's ``member_id`` argument is treated as an untrusted claim: it must
    match the id the session actually authenticated as.
    """
    member_id = parse_member_id(require({"member_id": claimed}, "member_id", tool))

    if session_member_id and member_id != session_member_id.upper():
        raise AuthorizationError(
            f"This session is authenticated as {session_member_id.upper()} and "
            f"cannot act on behalf of {member_id}.",
            hint=("Tell the user they can only view or change their own bookings "
                  "and balance. Do NOT retry with a different member_id."),
            session_member_id=session_member_id.upper(),
            requested_member_id=member_id,
            tool=tool,
        )

    member = dbm.get_member(conn, member_id)
    if member is None:
        known = [r["member_id"] for r in
                 conn.execute("SELECT member_id FROM members ORDER BY member_id")]
        raise UnknownMemberError(
            f"No member with id {member_id} exists.",
            hint=("Ask the user to re-check their member id. Do not guess "
                  "another id."),
            requested_member_id=member_id,
            known_member_count=len(known),
        )
    if not member["active"]:
        raise InactiveMemberError(
            f"Membership {member_id} ({member['name']}) is not active.",
            hint="Tell the user to speak to the front desk about reactivation.",
            member_id=member_id,
        )
    return member


def _member_dict(member: sqlite3.Row) -> dict[str, Any]:
    return {"member_id": member["member_id"], "name": member["name"],
            "email": member["email"], "plan": member["plan"],
            "credit_balance": round(member["credit_balance"], 2),
            "dues": round(member["dues"], 2)}


def _price(rate_per_hour: float, minutes: int) -> float:
    return round(rate_per_hour * minutes / 60.0, 2)


def _free_windows(busy: list[tuple[int, int]], open_m: int, close_m: int) -> list[dict[str, str]]:
    """Invert a merged busy list into bookable gaps."""
    def fmt(m: int) -> str:
        return f"{m // 60:02d}:{m % 60:02d}"

    merged: list[list[int]] = []
    for s, e in sorted(busy):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    gaps, cursor = [], open_m
    for s, e in merged:
        if s - cursor >= settings.min_minutes:
            gaps.append({"start": fmt(cursor), "end": fmt(s)})
        cursor = max(cursor, e)
    if close_m - cursor >= settings.min_minutes:
        gaps.append({"start": fmt(cursor), "end": fmt(close_m)})
    return gaps


def _to_min(hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return h * 60 + m


# ============================================================== TOOL 1 of 5
def check_availability(args: dict[str, Any], *, conn: sqlite3.Connection,
                       session_member_id: str | None = None,
                       today: date | None = None) -> dict[str, Any]:
    """Free/busy + price for a resource in a window. No side effects."""
    norms = Normalisations()
    today = today or date.today()

    resource = resolve_resource(conn, args.get("resource"), norms=norms)
    d = parse_date(require(args, "date", "check_availability"), today=today)
    start = parse_time(require(args, "start", "check_availability"), field="start", norms=norms)
    end = parse_time(require(args, "end", "check_availability"), field="end", norms=norms)
    minutes = validate_window(d, start, end)

    clashes = dbm.overlapping(conn, resource["resource_id"], d.isoformat(), start, end)
    units_busy = len(clashes)
    units_free = max(resource["units"] - units_busy, 0)
    price = _price(resource["rate_per_hour"], minutes)

    same_day = conn.execute(
        "SELECT start_time, end_time FROM bookings WHERE resource_id = ?"
        " AND booking_date = ? AND status = 'confirmed' ORDER BY start_time",
        (resource["resource_id"], d.isoformat()),
    ).fetchall()
    busy_pairs = [(_to_min(r["start_time"]), _to_min(r["end_time"])) for r in same_day]

    result: dict[str, Any] = {
        "ok": True,
        "available": units_free > 0,
        "resource": resource["resource_id"],
        "resource_name": resource["display_name"],
        "date": d.isoformat(),
        "weekday": d.strftime("%A"),
        "start": start,
        "end": end,
        "duration_minutes": minutes,
        "rate_per_hour": resource["rate_per_hour"],
        "price": price,
        "price_formatted": settings.money(price),
        "capacity": resource["capacity"],
        "units_total": resource["units"],
        "units_free": units_free,
        "currency": settings.currency,
    }
    if units_free == 0:
        result["conflicts"] = [
            {"booking_id": c["booking_id"], "start": c["start_time"], "end": c["end_time"]}
            for c in clashes
        ]
        if resource["units"] == 1:
            result["free_windows_today"] = _free_windows(
                busy_pairs, _to_min(settings.open_hour), _to_min(settings.close_hour))
        result["message"] = (
            f"{resource['display_name']} is fully booked on {d.isoformat()} "
            f"between {start} and {end}."
        )
    else:
        result["message"] = (
            f"{resource['display_name']} is free on {d.isoformat()} "
            f"{start}-{end}. {units_free} of {resource['units']} unit(s) open. "
            f"Price {settings.money(price)}."
        )
    if norms:
        result["normalised_arguments"] = dict(norms)
    return result


# ============================================================== TOOL 2 of 5
def book_resource(args: dict[str, Any], *, conn: sqlite3.Connection,
                  session_member_id: str | None = None,
                  today: date | None = None) -> dict[str, Any]:
    """Create a booking. SIDE EFFECT -- requires confirmation."""
    norms = Normalisations()
    today = today or date.today()

    member = _authorise(conn, args.get("member_id"), tool="book_resource",
                        session_member_id=session_member_id)
    resource = resolve_resource(conn, args.get("resource"), norms=norms)
    d = parse_date(require(args, "date", "book_resource"), today=today)
    start = parse_time(require(args, "start", "book_resource"), field="start", norms=norms)
    end = parse_time(require(args, "end", "book_resource"), field="end", norms=norms)
    minutes = validate_window(d, start, end)

    # ---- double-booking check, re-run inside the write transaction ----
    clashes = dbm.overlapping(conn, resource["resource_id"], d.isoformat(), start, end)
    if len(clashes) >= resource["units"]:
        same_day = conn.execute(
            "SELECT start_time, end_time FROM bookings WHERE resource_id = ?"
            " AND booking_date = ? AND status = 'confirmed'",
            (resource["resource_id"], d.isoformat()),
        ).fetchall()
        busy = [(_to_min(r["start_time"]), _to_min(r["end_time"])) for r in same_day]
        raise SlotUnavailableError(
            f"{resource['display_name']} is already booked on {d.isoformat()} "
            f"between {start} and {end}.",
            hint=("Offer the user the free windows listed in details, or a "
                  "different resource. Do not retry the same slot."),
            resource=resource["resource_id"],
            date=d.isoformat(),
            requested={"start": start, "end": end},
            conflicts=[{"start": c["start_time"], "end": c["end_time"]} for c in clashes],
            free_windows=(_free_windows(busy, _to_min(settings.open_hour),
                                        _to_min(settings.close_hour))
                          if resource["units"] == 1 else []),
        )

    # ---- the member's own clashing booking is a distinct, friendlier error ----
    own = conn.execute(
        "SELECT booking_id, start_time, end_time FROM bookings WHERE member_id = ?"
        " AND booking_date = ? AND status = 'confirmed' AND start_time < ? AND end_time > ?",
        (member["member_id"], d.isoformat(), end, start),
    ).fetchall()
    if own:
        raise SlotUnavailableError(
            f"You already have a booking that overlaps {start}-{end} on "
            f"{d.isoformat()} ({own[0]['booking_id']}, "
            f"{own[0]['start_time']}-{own[0]['end_time']}).",
            hint="Ask whether to pick another time or cancel the existing booking.",
            existing_booking_id=own[0]["booking_id"],
        )

    price = _price(resource["rate_per_hour"], minutes)
    now = datetime.now().isoformat(timespec="seconds")

    # ---- settle against credits, then dues ----
    credits_used = min(member["credit_balance"], price)
    to_dues = round(price - credits_used, 2)
    new_credits = round(member["credit_balance"] - credits_used, 2)
    new_dues = round(member["dues"] + to_dues, 2)

    booking_id = dbm.next_id(conn, "booking", "BK-")
    conn.execute(
        "INSERT INTO bookings(booking_id, member_id, resource_id, booking_date,"
        " start_time, end_time, minutes, amount, status, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,'confirmed',?)",
        (booking_id, member["member_id"], resource["resource_id"], d.isoformat(),
         start, end, minutes, price, now),
    )
    conn.execute(
        "UPDATE members SET credit_balance = ?, dues = ? WHERE member_id = ?",
        (new_credits, new_dues, member["member_id"]),
    )
    conn.execute(
        "INSERT INTO ledger(member_id, ts, entry_date, kind, description, amount,"
        " credits_delta, dues_delta, booking_id) VALUES(?,?,?,?,?,?,?,?,?)",
        (member["member_id"], now, d.isoformat(), "booking_charge",
         f"{resource['display_name']} {d.isoformat()} {start}-{end}",
         price, -credits_used, to_dues, booking_id),
    )

    result = {
        "ok": True,
        "booking_id": booking_id,
        "member_id": member["member_id"],
        "resource": resource["resource_id"],
        "resource_name": resource["display_name"],
        "date": d.isoformat(),
        "weekday": d.strftime("%A"),
        "start": start,
        "end": end,
        "duration_minutes": minutes,
        "amount": price,
        "amount_formatted": settings.money(price),
        "paid_from_credits": round(credits_used, 2),
        "added_to_dues": to_dues,
        "credit_balance_after": new_credits,
        "dues_after": new_dues,
        "status": "confirmed",
        "message": (f"Booked {resource['display_name']} for {member['name']} on "
                    f"{d.isoformat()} {start}-{end}. Booking id {booking_id}, "
                    f"{settings.money(price)}."),
    }
    if norms:
        result["normalised_arguments"] = dict(norms)
    return result


# ============================================================== TOOL 3 of 5
def cancel_booking(args: dict[str, Any], *, conn: sqlite3.Connection,
                   session_member_id: str | None = None,
                   today: date | None = None) -> dict[str, Any]:
    """Cancel a booking and compute the refund. SIDE EFFECT -- needs confirmation."""
    today = today or date.today()
    member = _authorise(conn, args.get("member_id"), tool="cancel_booking",
                        session_member_id=session_member_id)

    raw_bid = require(args, "booking_id", "cancel_booking")
    if not isinstance(raw_bid, str):
        raise ValidationError(
            f"'booking_id' must be a string like 'BK-1001', got "
            f"{type(raw_bid).__name__}.",
            hint="Re-call with booking_id as a string.", field="booking_id",
        )
    booking_id = raw_bid.strip().upper()
    if booking_id.isdigit():
        booking_id = f"BK-{booking_id}"
    if not booking_id.startswith("BK-"):
        booking_id = f"BK-{booking_id.lstrip('BK').lstrip('-')}"

    booking = dbm.get_booking(conn, booking_id)
    if booking is None:
        mine = [{"booking_id": b["booking_id"], "resource": b["display_name"],
                 "date": b["booking_date"],
                 "start": b["start_time"], "end": b["end_time"]}
                for b in dbm.member_bookings(conn, member["member_id"])]
        raise UnknownBookingError(
            f"No booking with id {booking_id} exists.",
            hint=("Show the user their upcoming bookings from details and ask "
                  "which one to cancel."),
            requested_booking_id=booking_id, your_bookings=mine,
        )

    # Authorisation again, at the object level: you may only cancel your OWN booking.
    if booking["member_id"] != member["member_id"]:
        raise AuthorizationError(
            f"Booking {booking_id} does not belong to {member['member_id']}.",
            hint=("Tell the user they can only cancel their own bookings. Do not "
                  "retry with another member_id."),
            booking_id=booking_id, session_member_id=member["member_id"],
        )
    if booking["status"] == "cancelled":
        raise BookingAlreadyCancelledError(
            f"Booking {booking_id} was already cancelled on "
            f"{(booking['cancelled_at'] or '')[:10]}.",
            hint="Tell the user nothing further is needed.",
            booking_id=booking_id,
            refund_already_given=round(booking["refund_amount"], 2),
        )

    start_dt = datetime.strptime(
        f"{booking['booking_date']} {booking['start_time']}", "%Y-%m-%d %H:%M")
    now = datetime.now()
    if start_dt <= now:
        raise BookingInPastError(
            f"Booking {booking_id} started at {booking['start_time']} on "
            f"{booking['booking_date']} and can no longer be cancelled.",
            hint="Tell the user past bookings are not refundable.",
            booking_id=booking_id,
        )

    hours_notice = (start_dt - now).total_seconds() / 3600.0
    fraction = 0.0
    for threshold, frac in settings.refund_tiers:
        if hours_notice >= threshold:
            fraction = frac
            break
    refund = round(booking["amount"] * fraction, 2)

    # Reverse the original settlement proportionally.
    original = conn.execute(
        "SELECT credits_delta, dues_delta FROM ledger WHERE booking_id = ?"
        " AND kind = 'booking_charge' ORDER BY entry_id DESC LIMIT 1",
        (booking_id,),
    ).fetchone()
    if original and booking["amount"] > 0:
        credits_part = round(refund * (-original["credits_delta"]) / booking["amount"], 2)
        dues_part = round(refund - credits_part, 2)
    else:
        credits_part, dues_part = refund, 0.0

    new_credits = round(member["credit_balance"] + credits_part, 2)
    new_dues = round(max(member["dues"] - dues_part, 0.0), 2)
    ts = now.isoformat(timespec="seconds")

    conn.execute(
        "UPDATE bookings SET status = 'cancelled', cancelled_at = ?, refund_amount = ?"
        " WHERE booking_id = ?",
        (ts, refund, booking_id),
    )
    conn.execute(
        "UPDATE members SET credit_balance = ?, dues = ? WHERE member_id = ?",
        (new_credits, new_dues, member["member_id"]),
    )
    conn.execute(
        "INSERT INTO ledger(member_id, ts, entry_date, kind, description, amount,"
        " credits_delta, dues_delta, booking_id) VALUES(?,?,?,?,?,?,?,?,?)",
        (member["member_id"], ts, booking["booking_date"], "cancellation_refund",
         f"Refund for {booking_id} ({int(fraction * 100)}% - "
         f"{hours_notice:.1f}h notice)",
         -refund, credits_part, -dues_part, booking_id),
    )

    return {
        "ok": True,
        "booking_id": booking_id,
        "status": "cancelled",
        "member_id": member["member_id"],
        "resource": booking["resource_id"],
        "date": booking["booking_date"],
        "start": booking["start_time"],
        "end": booking["end_time"],
        "original_amount": round(booking["amount"], 2),
        "hours_notice": round(hours_notice, 1),
        "refund_percent": int(fraction * 100),
        "refund_amount": refund,
        "refund_formatted": settings.money(refund),
        "refunded_to_credits": credits_part,
        "dues_reduced_by": dues_part,
        "credit_balance_after": new_credits,
        "dues_after": new_dues,
        "message": (f"Cancelled {booking_id}. With {hours_notice:.1f}h notice the "
                    f"refund is {int(fraction * 100)}% = {settings.money(refund)}."),
    }


# ============================================================== TOOL 4 of 5
def get_balance(args: dict[str, Any], *, conn: sqlite3.Connection,
                session_member_id: str | None = None,
                today: date | None = None) -> dict[str, Any]:
    """Credits and dues for a member. No side effects."""
    today = today or date.today()
    member = _authorise(conn, args.get("member_id"), tool="get_balance",
                        session_member_id=session_member_id)

    upcoming = [
        {"booking_id": b["booking_id"], "resource": b["resource_id"],
         "resource_name": b["display_name"], "date": b["booking_date"],
         "start": b["start_time"], "end": b["end_time"],
         "amount": round(b["amount"], 2)}
        for b in dbm.member_bookings(conn, member["member_id"])
        if b["booking_date"] >= today.isoformat()
    ]
    month = today.strftime("%Y-%m")
    spend = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) t FROM ledger WHERE member_id = ?"
        " AND kind = 'booking_charge' AND entry_date LIKE ?",
        (member["member_id"], f"{month}-%"),
    ).fetchone()["t"]

    m = _member_dict(member)
    net = round(m["dues"] - m["credit_balance"], 2)
    return {
        "ok": True,
        **m,
        "credit_balance_formatted": settings.money(m["credit_balance"]),
        "dues_formatted": settings.money(m["dues"]),
        "net_position": net,
        "net_position_formatted": settings.money(abs(net)),
        "net_direction": "owed_by_member" if net > 0 else "in_credit",
        "currency": settings.currency,
        "spend_this_month": round(spend, 2),
        "upcoming_bookings": upcoming,
        "upcoming_booking_count": len(upcoming),
        "message": (f"{m['name']} ({m['member_id']}) has "
                    f"{settings.money(m['credit_balance'])} in credits and "
                    f"{settings.money(m['dues'])} in dues, with "
                    f"{len(upcoming)} upcoming booking(s)."),
    }


# ============================================================== TOOL 5 of 5
def send_invoice(args: dict[str, Any], *, conn: sqlite3.Connection,
                 session_member_id: str | None = None,
                 today: date | None = None) -> dict[str, Any]:
    """Email a monthly invoice. SIDE EFFECT -- needs confirmation."""
    norms = Normalisations()
    today = today or date.today()
    member = _authorise(conn, args.get("member_id"), tool="send_invoice",
                        session_member_id=session_member_id)
    month = parse_month(require(args, "month", "send_invoice"), today=today, norms=norms)

    rows = conn.execute(
        "SELECT entry_date, kind, description, amount FROM ledger"
        " WHERE member_id = ? AND entry_date LIKE ? ORDER BY entry_date, entry_id",
        (member["member_id"], f"{month}-%"),
    ).fetchall()
    lines = [{"entry_date": r["entry_date"], "kind": r["kind"],
              "description": r["description"], "amount": round(r["amount"], 2)}
             for r in rows]
    if not lines:
        available = [r["m"] for r in conn.execute(
            "SELECT DISTINCT substr(entry_date, 1, 7) m FROM ledger"
            " WHERE member_id = ? ORDER BY m DESC", (member["member_id"],))]
        raise NoInvoiceDataError(
            f"There is no billable activity for {member['member_id']} in {month}.",
            hint=("Tell the user that month is empty and offer the months listed "
                  "in details."),
            month=month, months_with_activity=available,
        )

    charges = round(sum(ln["amount"] for ln in lines if ln["amount"] >= 0), 2)
    credits_applied = round(sum(-ln["amount"] for ln in lines if ln["amount"] < 0), 2)
    total = round(charges - credits_applied, 2)
    m = _member_dict(member)
    subject, body = mailer.render_invoice(m, month, lines, total,
                                          charges=charges, credits=credits_applied)
    tag = f"invoice_{member['member_id']}_{month}"
    receipt = mailer.send(member["email"], subject, body, tag=tag)   # may raise MailDeliveryError

    invoice_id = dbm.next_id(conn, "invoice", "INV-")
    conn.execute(
        "INSERT INTO invoices(invoice_id, member_id, month, total, line_count,"
        " to_email, transport, file_path, sent_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (invoice_id, member["member_id"], month, total, len(lines), member["email"],
         receipt["transport"], receipt.get("file_path"),
         datetime.now().isoformat(timespec="seconds")),
    )

    result = {
        "ok": True,
        "invoice_id": invoice_id,
        "member_id": member["member_id"],
        "month": month,
        "line_count": len(lines),
        "charges": charges,
        "charges_formatted": settings.money(charges),
        "credits_applied": credits_applied,
        "total": total,
        "total_formatted": settings.money(total),
        "sent_to": member["email"],
        "transport": receipt["transport"],
        "subject": subject,
        "lines": lines,
        "message": (f"Invoice {invoice_id} for {month} sent to {member['email']} "
                    f"via {receipt['transport']}: {len(lines)} line item(s), "
                    f"{settings.money(charges)} in charges, "
                    f"{settings.money(credits_applied)} in payments/credits, "
                    f"net {settings.money(total)}."),
    }
    for k in ("file_path", "note", "provider_id"):
        if receipt.get(k):
            result[k] = receipt[k]
    if norms:
        result["normalised_arguments"] = dict(norms)
    return result


# ==================================================================== registry
REGISTRY: dict[str, Callable[..., dict[str, Any]]] = {
    "check_availability": check_availability,
    "book_resource": book_resource,
    "cancel_booking": cancel_booking,
    "get_balance": get_balance,
    "send_invoice": send_invoice,
}


def execute_tool(name: str, args: dict[str, Any], *,
                 session_member_id: str | None = None,
                 today: date | None = None,
                 db_file: Any = None) -> dict[str, Any]:
    """Run a tool by name and never let an exception escape.

    This is the only entry point the agent loop uses.
    """
    if name not in REGISTRY:
        err = UnknownToolError(
            f"'{name}' is not a tool at Cobalt Creek.",
            hint=f"Pick one of: {', '.join(sorted(REGISTRY))}.",
            available_tools=sorted(REGISTRY),
        )
        return err.to_dict()

    if not isinstance(args, dict):
        err = ValidationError(
            f"Tool arguments must be a JSON object, got {type(args).__name__}.",
            hint="Re-call the tool with a JSON object of arguments.",
        )
        return err.to_dict()

    try:
        with dbm.tx(db_file) as conn:
            try:
                out = REGISTRY[name](args, conn=conn,
                                     session_member_id=session_member_id,
                                     today=today)
                dbm.audit(conn, tool=name, args=args, outcome="ok",
                          session_member_id=session_member_id)
                return out
            except ToolError as exc:
                payload = exc.to_dict()
                outcome = "blocked" if exc.code == "not_authorised" else "error"
                # Order matters: discard any partial write from the failed tool
                # FIRST, then record the attempt, so the audit row survives the
                # commit. Auditing before the rollback would erase it.
                conn.rollback()
                dbm.audit(conn, tool=name, args=args, outcome=outcome,
                          session_member_id=session_member_id,
                          error_code=exc.code, note=exc.message)
                return payload
    except ToolError as exc:          # raised during commit/rollback bookkeeping
        return exc.to_dict()
    except Exception as exc:          # genuinely unexpected -- log, do not crash the chat
        tb = traceback.format_exc(limit=4)
        try:
            with dbm.tx(db_file) as conn:
                dbm.audit(conn, tool=name, args=args, outcome="error",
                          session_member_id=session_member_id,
                          error_code="internal_error", note=f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return {
            "ok": False,
            "error_code": "internal_error",
            "error": f"An internal error occurred in {name} ({type(exc).__name__}).",
            "hint": "Apologise to the user and suggest the front desk.",
            "traceback_head": tb.splitlines()[-1] if tb else "",
        }


# ============================================================== dry-run preview
def preview_action(name: str, args: dict[str, Any], *,
                   session_member_id: str | None = None,
                   today: date | None = None,
                   db_file: Any = None) -> dict[str, Any]:
    """Validate and price a side-effecting action WITHOUT performing it.

    Powers the confirmation step (Task 3): the agent can state the real price,
    refund or invoice total before asking "shall I?". If the action would fail
    anyway, that is reported here so the user is never asked to approve
    something doomed.
    """
    today = today or date.today()
    try:
        with dbm.tx(db_file) as conn:
            try:
                if name == "book_resource":
                    out = _preview_book(conn, args, session_member_id, today)
                elif name == "cancel_booking":
                    out = _preview_cancel(conn, args, session_member_id, today)
                elif name == "send_invoice":
                    out = _preview_invoice(conn, args, session_member_id, today)
                else:
                    out = {"ok": True, "summary": f"call {name}", "details": {}}
                conn.rollback()      # a preview must never persist anything
                return out
            except ToolError as exc:
                conn.rollback()
                return exc.to_dict()
    except Exception as exc:
        return {"ok": False, "error_code": "internal_error",
                "error": f"Could not preview {name} ({type(exc).__name__})."}


def _preview_book(conn, args, session_member_id, today) -> dict[str, Any]:
    norms = Normalisations()
    member = _authorise(conn, args.get("member_id"), tool="book_resource",
                        session_member_id=session_member_id)
    resource = resolve_resource(conn, args.get("resource"), norms=norms)
    d = parse_date(require(args, "date", "book_resource"), today=today)
    start = parse_time(require(args, "start", "book_resource"), field="start", norms=norms)
    end = parse_time(require(args, "end", "book_resource"), field="end", norms=norms)
    minutes = validate_window(d, start, end)

    clashes = dbm.overlapping(conn, resource["resource_id"], d.isoformat(), start, end)
    if len(clashes) >= resource["units"]:
        same_day = conn.execute(
            "SELECT start_time, end_time FROM bookings WHERE resource_id = ?"
            " AND booking_date = ? AND status = 'confirmed'",
            (resource["resource_id"], d.isoformat()),
        ).fetchall()
        busy = [(_to_min(r["start_time"]), _to_min(r["end_time"])) for r in same_day]
        raise SlotUnavailableError(
            f"{resource['display_name']} is already booked on {d.isoformat()} "
            f"between {start} and {end}.",
            hint="Offer the free windows in details, or another resource.",
            resource=resource["resource_id"], date=d.isoformat(),
            conflicts=[{"start": c["start_time"], "end": c["end_time"]} for c in clashes],
            free_windows=(_free_windows(busy, _to_min(settings.open_hour),
                                        _to_min(settings.close_hour))
                          if resource["units"] == 1 else []),
        )

    price = _price(resource["rate_per_hour"], minutes)
    from_credits = min(member["credit_balance"], price)
    return {
        "ok": True,
        "summary": (f"book the {resource['display_name']} on {d.isoformat()} "
                    f"({d.strftime('%A')}) from {start} to {end} "
                    f"({minutes} min) for {settings.money(price)}"),
        "details": {
            "resource_name": resource["display_name"], "date": d.isoformat(),
            "start": start, "end": end, "price": price,
            "price_formatted": settings.money(price),
            "paid_from_credits": round(from_credits, 2),
            "added_to_dues": round(price - from_credits, 2),
        },
        "normalised_args": {**args, "resource": resource["resource_id"],
                            "date": d.isoformat(), "start": start, "end": end},
    }


def _preview_cancel(conn, args, session_member_id, today) -> dict[str, Any]:
    member = _authorise(conn, args.get("member_id"), tool="cancel_booking",
                        session_member_id=session_member_id)
    raw = require(args, "booking_id", "cancel_booking")
    booking_id = str(raw).strip().upper()
    if booking_id.isdigit():
        booking_id = f"BK-{booking_id}"

    booking = dbm.get_booking(conn, booking_id)
    if booking is None:
        mine = [{"booking_id": b["booking_id"], "resource": b["display_name"],
                 "date": b["booking_date"], "start": b["start_time"],
                 "end": b["end_time"]}
                for b in dbm.member_bookings(conn, member["member_id"])]
        raise UnknownBookingError(
            f"No booking with id {booking_id} exists.",
            hint="List the user's bookings from details and ask which to cancel.",
            requested_booking_id=booking_id, your_bookings=mine)
    if booking["member_id"] != member["member_id"]:
        raise AuthorizationError(
            f"Booking {booking_id} does not belong to {member['member_id']}.",
            hint="Tell the user they can only cancel their own bookings.",
            booking_id=booking_id)
    if booking["status"] == "cancelled":
        raise BookingAlreadyCancelledError(
            f"Booking {booking_id} is already cancelled.",
            hint="Tell the user nothing further is needed.", booking_id=booking_id)

    start_dt = datetime.strptime(
        f"{booking['booking_date']} {booking['start_time']}", "%Y-%m-%d %H:%M")
    now = datetime.now()
    if start_dt <= now:
        raise BookingInPastError(
            f"Booking {booking_id} has already started and cannot be cancelled.",
            hint="Tell the user past bookings are not refundable.",
            booking_id=booking_id)

    hours = (start_dt - now).total_seconds() / 3600.0
    fraction = next((f for t, f in settings.refund_tiers if hours >= t), 0.0)
    refund = round(booking["amount"] * fraction, 2)
    res = dbm.get_resource(conn, booking["resource_id"])
    label = res["display_name"] if res else booking["resource_id"]
    return {
        "ok": True,
        "summary": (f"cancel booking {booking_id} ({label} on "
                    f"{booking['booking_date']} {booking['start_time']}-"
                    f"{booking['end_time']}), refunding "
                    f"{settings.money(refund)} ({int(fraction * 100)}% with "
                    f"{hours:.0f}h notice)"),
        "details": {"booking_id": booking_id, "resource_name": label,
                    "date": booking["booking_date"], "start": booking["start_time"],
                    "end": booking["end_time"],
                    "original_amount": round(booking["amount"], 2),
                    "refund_amount": refund,
                    "refund_formatted": settings.money(refund),
                    "refund_percent": int(fraction * 100),
                    "hours_notice": round(hours, 1)},
        "normalised_args": {"member_id": member["member_id"], "booking_id": booking_id},
    }


def _preview_invoice(conn, args, session_member_id, today) -> dict[str, Any]:
    norms = Normalisations()
    member = _authorise(conn, args.get("member_id"), tool="send_invoice",
                        session_member_id=session_member_id)
    month = parse_month(require(args, "month", "send_invoice"), today=today, norms=norms)
    rows = conn.execute(
        "SELECT amount FROM ledger WHERE member_id = ? AND entry_date LIKE ?",
        (member["member_id"], f"{month}-%")).fetchall()
    if not rows:
        available = [r["m"] for r in conn.execute(
            "SELECT DISTINCT substr(entry_date,1,7) m FROM ledger"
            " WHERE member_id = ? ORDER BY m DESC", (member["member_id"],))]
        raise NoInvoiceDataError(
            f"There is no billable activity for {member['member_id']} in {month}.",
            hint="Offer the months listed in details.",
            month=month, months_with_activity=available)
    charges = round(sum(r["amount"] for r in rows if r["amount"] >= 0), 2)
    return {
        "ok": True,
        "summary": (f"email the {month} invoice ({len(rows)} line item(s), "
                    f"{settings.money(charges)} in charges) to {member['email']}"),
        "details": {"month": month, "line_count": len(rows), "charges": charges,
                    "charges_formatted": settings.money(charges),
                    "to_email": member["email"]},
        "normalised_args": {"member_id": member["member_id"], "month": month},
    }
