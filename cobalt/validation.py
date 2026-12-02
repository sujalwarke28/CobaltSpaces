"""Argument validation and normalisation for the tool layer.

Two principles:

1. **Lenient about format, strict about meaning.** "2pm" is accepted and
   normalised to "14:00" because the shape of a time string is not what we are
   testing. A date in the past, an unknown resource, or a slot outside opening
   hours is rejected, because those are real business errors.

2. **Relative dates are rejected, not guessed.** If the model sends
   date="tomorrow", the tool refuses and replies with today's real date so the
   model can retry. Silently resolving it would hide exactly the argument
   error that Task 5 is supposed to measure.
"""
from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import date, datetime, time, timedelta
from typing import Any

from .config import settings
from .db import all_resources, alias_map
from .errors import (
    MissingArgumentError,
    OutsideOpeningHoursError,
    PastDateError,
    TooFarAheadError,
    UnknownResourceError,
    ValidationError,
)

RELATIVE_DATE_WORDS = {
    "today", "tomorrow", "tmrw", "yesterday", "tonight", "now",
    "next week", "this week", "next month", "this month", "last month",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun",
    "day after tomorrow", "next monday", "next friday", "weekend", "this weekend",
}

MEMBER_RE = re.compile(r"^M\d{3,}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")

MONTH_NAMES = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTH_NAMES.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})


class Normalisations(dict):
    """Records every value the tool layer had to rewrite, for the eval report."""

    def note(self, field: str, raw: Any, fixed: Any) -> None:
        if str(raw) != str(fixed):
            self[field] = {"from": raw, "to": fixed}


# ------------------------------------------------------------------ scalars
def require(args: dict[str, Any], field: str, tool: str) -> Any:
    """Fetch a required argument or raise a model-readable error."""
    value = args.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise MissingArgumentError(
            f"'{field}' is required for {tool} but was not provided.",
            hint=(f"Ask the user for the {field} -- do not invent one."),
            missing_field=field,
            tool=tool,
        )
    return value


def parse_member_id(value: Any, *, field: str = "member_id") -> str:
    if not isinstance(value, str):
        raise ValidationError(
            f"'{field}' must be a string like 'M001', got {type(value).__name__}.",
            hint="Re-call the tool with member_id as a string.",
            field=field,
        )
    raw = value.strip().upper().replace(" ", "")
    if raw.isdigit():
        raw = f"M{int(raw):03d}"
    if not raw.startswith("M") and raw:
        raw = "M" + raw.lstrip("M")
    if not MEMBER_RE.match(raw):
        raise ValidationError(
            f"'{value}' is not a valid member id. Expected the form 'M001'.",
            hint="Ask the user for their member id.",
            field=field,
            received=value,
        )
    return raw


def parse_date(value: Any, *, field: str = "date", allow_past: bool = False,
               today: date | None = None) -> date:
    today = today or date.today()
    if not isinstance(value, str):
        raise ValidationError(
            f"'{field}' must be a string in YYYY-MM-DD form, got {type(value).__name__}.",
            hint="Re-call the tool with the date as a string.", field=field,
        )
    raw = value.strip()
    low = raw.lower()

    if low in RELATIVE_DATE_WORDS or not DATE_RE.match(raw):
        if low in RELATIVE_DATE_WORDS:
            raise ValidationError(
                f"'{raw}' is a relative date; this tool only accepts absolute dates.",
                hint=(f"Today is {today.isoformat()} ({today.strftime('%A')}). "
                      f"Work out the calendar date yourself and re-call with "
                      f"date in YYYY-MM-DD form."),
                field=field, received=raw, today=today.isoformat(),
            )
        raise ValidationError(
            f"'{raw}' is not a valid date. Expected YYYY-MM-DD.",
            hint=f"Today is {today.isoformat()}. Re-call with an absolute date.",
            field=field, received=raw,
        )

    try:
        parsed = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValidationError(
            f"'{raw}' is not a real calendar date ({exc}).",
            hint="Check the month/day and re-call.", field=field, received=raw,
        ) from None

    if not allow_past and parsed < today:
        raise PastDateError(
            f"{parsed.isoformat()} is in the past -- today is {today.isoformat()}.",
            hint=("Tell the user the date has already passed and ask which "
                  "upcoming date they meant."),
            field=field, received=raw, today=today.isoformat(),
        )
    if parsed > today + timedelta(days=settings.max_advance_days):
        raise TooFarAheadError(
            f"{parsed.isoformat()} is more than {settings.max_advance_days} days away; "
            f"bookings open {settings.max_advance_days} days in advance.",
            hint="Ask the user for a nearer date.", field=field, received=raw,
        )
    return parsed


_TIME_PATTERNS = [
    (re.compile(r"^(\d{1,2}):(\d{2})\s*(am|pm)?$", re.I), "hm"),
    (re.compile(r"^(\d{1,2})\.(\d{2})\s*(am|pm)?$", re.I), "hm"),
    (re.compile(r"^(\d{1,2})\s*(am|pm)$", re.I), "h_ampm"),
    (re.compile(r"^(\d{3,4})$"), "military"),
    (re.compile(r"^(\d{1,2})$"), "hour_only"),
]


def parse_time(value: Any, *, field: str, norms: Normalisations | None = None) -> str:
    """Normalise a time to 'HH:MM' on the 15-minute grid."""
    if not isinstance(value, str):
        raise ValidationError(
            f"'{field}' must be a string like '14:00', got {type(value).__name__}.",
            hint="Re-call the tool with the time as a string.", field=field,
        )
    raw = value.strip()
    cleaned = raw.lower().replace(" ", "")
    hour = minute = None

    for pattern, kind in _TIME_PATTERNS:
        m = pattern.match(cleaned)
        if not m:
            continue
        if kind == "hm":
            hour, minute = int(m.group(1)), int(m.group(2))
            if (m.group(3) or "").lower() == "pm" and hour < 12:
                hour += 12
            elif (m.group(3) or "").lower() == "am" and hour == 12:
                hour = 0
        elif kind == "h_ampm":
            hour, minute = int(m.group(1)), 0
            if m.group(2).lower() == "pm" and hour < 12:
                hour += 12
            elif m.group(2).lower() == "am" and hour == 12:
                hour = 0
        elif kind == "military":
            digits = m.group(1).zfill(4)
            hour, minute = int(digits[:2]), int(digits[2:])
        else:  # hour_only
            hour, minute = int(m.group(1)), 0
        break

    if hour is None:
        raise ValidationError(
            f"'{raw}' is not a time I can read. Use 24-hour 'HH:MM', e.g. '14:30'.",
            hint="Re-call the tool with the time as HH:MM.", field=field, received=raw,
        )
    if not (0 <= hour <= 24 and 0 <= minute < 60):
        raise ValidationError(
            f"'{raw}' is not a valid clock time.",
            hint="Use HH:MM between 00:00 and 23:59.", field=field, received=raw,
        )
    if hour == 24:
        hour, minute = 23, 59

    if minute % settings.slot_minutes:
        raise ValidationError(
            f"'{raw}' is not on the {settings.slot_minutes}-minute grid; "
            f"bookings start at :00, :15, :30 or :45.",
            hint="Round the time and ask the user if that is acceptable.",
            field=field, received=raw,
        )

    out = f"{hour:02d}:{minute:02d}"
    if norms is not None:
        norms.note(field, raw, out)
    return out


def _to_minutes(hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return h * 60 + m


def validate_window(booking_date: date, start: str, end: str,
                    *, now: datetime | None = None) -> int:
    """Check ordering, duration, opening hours and same-day past times."""
    now = now or datetime.now()
    s, e = _to_minutes(start), _to_minutes(end)
    open_m, close_m = _to_minutes(settings.open_hour), _to_minutes(settings.close_hour)

    if e <= s:
        raise ValidationError(
            f"The end time ({end}) must be after the start time ({start}).",
            hint="Confirm the intended window with the user.", start=start, end=end,
        )
    minutes = e - s
    if minutes < settings.min_minutes:
        raise ValidationError(
            f"The minimum booking is {settings.min_minutes} minutes; "
            f"{start}-{end} is only {minutes}.",
            hint="Offer the user the minimum slot instead.", minutes=minutes,
        )
    if minutes > settings.max_minutes:
        raise ValidationError(
            f"The maximum single booking is {settings.max_minutes // 60} hours; "
            f"{start}-{end} is {minutes // 60}h{minutes % 60:02d}.",
            hint="Ask the user to split the booking across days.", minutes=minutes,
        )
    if s < open_m or e > close_m:
        raise OutsideOpeningHoursError(
            f"Cobalt Creek is open {settings.open_hour}-{settings.close_hour}; "
            f"{start}-{end} falls outside that.",
            hint="Offer a window inside opening hours.",
            open=settings.open_hour, close=settings.close_hour,
        )
    if booking_date == now.date() and s < now.hour * 60 + now.minute:
        raise PastDateError(
            f"{start} today has already passed (it is now "
            f"{now.strftime('%H:%M')}).",
            hint="Offer a later slot today or the same slot tomorrow.",
            now=now.strftime("%H:%M"),
        )
    return minutes


def parse_month(value: Any, *, field: str = "month", today: date | None = None,
                norms: Normalisations | None = None) -> str:
    """Normalise a month to 'YYYY-MM'. Future months are rejected."""
    today = today or date.today()
    if not isinstance(value, str):
        raise ValidationError(
            f"'{field}' must be a string like '2026-11', got {type(value).__name__}.",
            hint="Re-call with month as a string.", field=field,
        )
    raw = value.strip()
    low = raw.lower()
    out: str | None = None

    if MONTH_RE.match(raw):
        out = raw
    elif low in {"last month", "previous month"}:
        first = today.replace(day=1)
        out = (first - timedelta(days=1)).strftime("%Y-%m")
    elif low in {"this month", "current month"}:
        out = today.strftime("%Y-%m")
    else:
        m = re.match(r"^([a-z]+)\s*,?\s*(\d{4})?$", low)
        if m and m.group(1) in MONTH_NAMES:
            year = int(m.group(2)) if m.group(2) else today.year
            out = f"{year:04d}-{MONTH_NAMES[m.group(1)]:02d}"

    if out is None:
        raise ValidationError(
            f"'{raw}' is not a month I can read. Use 'YYYY-MM', e.g. "
            f"'{(today.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')}'.",
            hint="Ask the user which month they want invoiced.",
            field=field, received=raw,
        )

    try:
        year_s, mon_s = out.split("-")
        if not (1 <= int(mon_s) <= 12):
            raise ValueError
    except ValueError:
        raise ValidationError(
            f"'{raw}' resolved to '{out}', which is not a valid month.",
            field=field, received=raw,
        ) from None

    if out > today.strftime("%Y-%m"):
        raise ValidationError(
            f"{out} is in the future -- there is nothing to invoice yet.",
            hint="Offer the current or previous month instead.",
            field=field, received=raw, current_month=today.strftime("%Y-%m"),
        )
    if norms is not None:
        norms.note(field, raw, out)
    return out


# ---------------------------------------------------------------- resources
_STOPWORDS = {"the", "a", "an", "room", "space", "our", "my", "please", "for"}


def resolve_resource(conn: sqlite3.Connection, value: Any, *,
                     field: str = "resource",
                     norms: Normalisations | None = None) -> sqlite3.Row:
    """Map a canonical id OR a natural-language alias to a resource row.

    Ambiguous input is refused with the valid options rather than guessed at --
    booking the wrong room is worse than asking one more question.
    """
    rows = all_resources(conn)
    options = [{"resource": r["resource_id"], "name": r["display_name"],
                "rate_per_hour": r["rate_per_hour"], "capacity": r["capacity"],
                "units": r["units"]} for r in rows]

    if not isinstance(value, str) or not value.strip():
        raise UnknownResourceError(
            f"'{field}' is required and must name one of the bookable resources.",
            hint="Ask the user which resource they want.", valid_resources=options,
        )

    raw = value.strip()
    low = raw.lower()
    by_id = {r["resource_id"]: r for r in rows}

    # 1. exact canonical id
    if raw in by_id:
        return by_id[raw]
    if low in by_id:
        return by_id[low]

    # 2. exact display name
    for r in rows:
        if r["display_name"].lower() == low:
            if norms is not None:
                norms.note(field, raw, r["resource_id"])
            return r

    # 3. registered alias
    aliases = alias_map(conn)
    if low in aliases and aliases[low] in by_id:
        r = by_id[aliases[low]]
        if norms is not None:
            norms.note(field, raw, r["resource_id"])
        return r

    # 4. token overlap, but only if it is unambiguous
    tokens = {t for t in re.split(r"[^a-z]+", low) if t and t not in _STOPWORDS}
    scored: list[tuple[int, sqlite3.Row]] = []
    for r in rows:
        hay = {t for t in re.split(r"[^a-z]+",
                                  f"{r['resource_id']} {r['display_name']} {r['category']}".lower())
               if t}
        extra = {a for a, rid in aliases.items() if rid == r["resource_id"]}
        for a in extra:
            hay |= {t for t in re.split(r"[^a-z]+", a) if t}
        score = len(tokens & hay)
        if score:
            scored.append((score, r))

    scored.sort(key=lambda p: -p[0])
    if len(scored) == 1 or (len(scored) > 1 and scored[0][0] > scored[1][0]):
        r = scored[0][1]
        if norms is not None:
            norms.note(field, raw, r["resource_id"])
        return r

    tied = [r["resource_id"] for s, r in scored if scored and s == scored[0][0]]
    if len(tied) > 1:
        raise UnknownResourceError(
            f"'{raw}' could mean more than one resource: {', '.join(tied)}.",
            hint="Ask the user which one they mean.",
            candidates=tied, valid_resources=options,
        )
    raise UnknownResourceError(
        f"'{raw}' is not a resource at Cobalt Creek.",
        hint="Tell the user what is bookable and ask them to pick one.",
        received=raw, valid_resources=options,
    )
