"""SQLite backend for Cobalt Creek.

Deliberately small: five tables plus an audit log. No ORM, no migrations --
the case study only needs a correct, inspectable store.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from .config import settings

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS members (
    member_id      TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    email          TEXT NOT NULL,
    plan           TEXT NOT NULL DEFAULT 'flex',
    credit_balance REAL NOT NULL DEFAULT 0,
    dues           REAL NOT NULL DEFAULT 0,
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resources (
    resource_id   TEXT PRIMARY KEY,
    display_name  TEXT NOT NULL,
    category      TEXT NOT NULL,
    capacity      INTEGER NOT NULL,
    units         INTEGER NOT NULL DEFAULT 1,   -- how many identical copies exist
    rate_per_hour REAL NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS resource_aliases (
    alias       TEXT PRIMARY KEY,
    resource_id TEXT NOT NULL REFERENCES resources(resource_id)
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id    TEXT PRIMARY KEY,
    member_id     TEXT NOT NULL REFERENCES members(member_id),
    resource_id   TEXT NOT NULL REFERENCES resources(resource_id),
    booking_date  TEXT NOT NULL,          -- YYYY-MM-DD
    start_time    TEXT NOT NULL,          -- HH:MM
    end_time      TEXT NOT NULL,          -- HH:MM
    minutes       INTEGER NOT NULL,
    amount        REAL NOT NULL,
    status        TEXT NOT NULL DEFAULT 'confirmed',   -- confirmed | cancelled
    created_at    TEXT NOT NULL,
    cancelled_at  TEXT,
    refund_amount REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_bookings_lookup
    ON bookings(resource_id, booking_date, status);
CREATE INDEX IF NOT EXISTS idx_bookings_member
    ON bookings(member_id, status);

CREATE TABLE IF NOT EXISTS ledger (
    entry_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id    TEXT NOT NULL REFERENCES members(member_id),
    ts           TEXT NOT NULL,
    entry_date   TEXT NOT NULL,           -- YYYY-MM-DD, used for monthly invoices
    kind         TEXT NOT NULL,           -- booking_charge | cancellation_refund | topup | adjustment
    description  TEXT NOT NULL,
    amount       REAL NOT NULL,           -- +ve = member owes, -ve = member is credited
    credits_delta REAL NOT NULL DEFAULT 0,
    dues_delta    REAL NOT NULL DEFAULT 0,
    booking_id   TEXT
);

CREATE INDEX IF NOT EXISTS idx_ledger_member_month
    ON ledger(member_id, entry_date);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id  TEXT PRIMARY KEY,
    member_id   TEXT NOT NULL REFERENCES members(member_id),
    month       TEXT NOT NULL,            -- YYYY-MM
    total       REAL NOT NULL,
    line_count  INTEGER NOT NULL,
    to_email    TEXT NOT NULL,
    transport   TEXT NOT NULL,            -- mock | smtp | resend
    file_path   TEXT,
    sent_at     TEXT NOT NULL
);

-- Every tool invocation, successful or not. Backs the Task 4 and Task 6 write-ups.
CREATE TABLE IF NOT EXISTS audit_log (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                TEXT NOT NULL,
    session_member_id TEXT,
    tool              TEXT NOT NULL,
    args_json         TEXT NOT NULL,
    outcome           TEXT NOT NULL,      -- ok | error | blocked
    error_code        TEXT,
    note              TEXT
);

CREATE TABLE IF NOT EXISTS counters (
    name  TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
"""


# ---------------------------------------------------------------- connection
def connect(db_file: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_file) if db_file else settings.db_file
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def tx(db_file: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Transaction scope: commit on success, roll back on any exception."""
    conn = connect(db_file)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def next_id(conn: sqlite3.Connection, name: str, prefix: str, start: int = 1000) -> str:
    row = conn.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()
    value = (row["value"] if row else start) + 1
    conn.execute(
        "INSERT INTO counters(name, value) VALUES(?, ?) "
        "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
        (name, value),
    )
    return f"{prefix}{value}"


# ---------------------------------------------------------------- seed data
RESOURCES: list[tuple] = [
    # resource_id,      display_name,        category,  cap, units, rate/hr
    ("desk-hot",        "Hot Desk",          "desk",      1,     8,  150.0),
    ("desk-dedicated",  "Dedicated Desk",    "desk",      1,     4,  250.0),
    ("room-huddle",     "Huddle Room",       "room",      4,     2,  500.0),
    ("room-boardroom",  "Boardroom",         "room",     12,     1,  900.0),
    ("studio-podcast",  "Podcast Studio",    "studio",    3,     1, 1200.0),
]

# Natural-language handles the model (or the user) may use. Resolved in the tool
# layer so "the big room" cannot silently become the wrong resource.
ALIASES: dict[str, str] = {
    "hot desk": "desk-hot",
    "hotdesk": "desk-hot",
    "desk": "desk-hot",
    "a desk": "desk-hot",
    "open desk": "desk-hot",
    "flex desk": "desk-hot",
    "dedicated desk": "desk-dedicated",
    "fixed desk": "desk-dedicated",
    "permanent desk": "desk-dedicated",
    "huddle room": "room-huddle",
    "huddle": "room-huddle",
    "small room": "room-huddle",
    "the small room": "room-huddle",
    "little room": "room-huddle",
    "meeting room": "room-huddle",
    "boardroom": "room-boardroom",
    "board room": "room-boardroom",
    "big room": "room-boardroom",
    "the big room": "room-boardroom",
    "large room": "room-boardroom",
    "large meeting room": "room-boardroom",
    "conference room": "room-boardroom",
    "big meeting room": "room-boardroom",
    "podcast studio": "studio-podcast",
    "studio": "studio-podcast",
    "podcast room": "studio-podcast",
    "recording studio": "studio-podcast",
}

MEMBERS: list[tuple] = [
    # member_id, name,              email,                         plan,     credits, dues
    ("M001", "Asha Rane",      "asha.rane@example.com",       "flex",     4500.0,    0.0),
    ("M002", "Devin Okoro",    "devin.okoro@example.com",     "resident", 1200.0,  850.0),
    ("M003", "Mira Castellan", "mira.c@example.com",          "flex",        0.0, 2300.0),
    ("M004", "Tomas Birk",     "tomas.birk@example.com",      "resident",12000.0,    0.0),
    ("M005", "Leena Qureshi",  "leena.q@example.com",         "flex",      300.0,  120.0),
    ("M006", "Ravi Shankar",   "ravi.shankar@example.com",    "flex",     2000.0,    0.0),
]
# M007 is deliberately absent -> exercises the "unknown member" error path.
# M006 is deactivated below      -> exercises the "inactive member" path.


def _hhmm(h: int, m: int = 0) -> str:
    return f"{h:02d}:{m:02d}"


def seed(conn: sqlite3.Connection, today: date | None = None) -> dict[str, Any]:
    """Populate reference + demo data. Idempotent-ish: assumes a fresh DB."""
    today = today or date.today()
    now = datetime.now().isoformat(timespec="seconds")

    conn.executemany(
        "INSERT OR REPLACE INTO resources"
        "(resource_id, display_name, category, capacity, units, rate_per_hour, active)"
        " VALUES(?,?,?,?,?,?,1)",
        RESOURCES,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO resource_aliases(alias, resource_id) VALUES(?,?)",
        list(ALIASES.items()),
    )
    for mid, name, email, plan, credits, dues in MEMBERS:
        conn.execute(
            "INSERT OR REPLACE INTO members"
            "(member_id, name, email, plan, credit_balance, dues, active, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (mid, name, email, plan, credits, dues, 1, now),
        )
    conn.execute("UPDATE members SET active = 0 WHERE member_id = 'M006'")

    # ---- existing bookings, placed relative to today so demos stay valid ----
    # The Boardroom is deliberately blocked 14:00-16:00 two days out: that is the
    # canonical double-booking collision used in the tests.
    plus = lambda n: (today + timedelta(days=n)).isoformat()
    demo = [
        # member, resource,        date,      start, end
        ("M002", "room-boardroom", plus(2),  "14:00", "16:00"),   # collision target
        ("M004", "studio-podcast", plus(2),  "10:00", "12:00"),
        ("M002", "room-huddle",    plus(1),  "09:00", "10:00"),
        ("M004", "room-huddle",    plus(1),  "09:30", "11:00"),   # both huddle units busy 09:30-10:00
        ("M001", "desk-hot",       plus(1),  "09:00", "17:00"),
        ("M001", "room-boardroom", plus(5),  "11:00", "12:00"),   # M001 can cancel this one
        ("M003", "room-boardroom", plus(3),  "09:00", "10:00"),
    ]
    created: list[str] = []
    for mid, rid, d, s, e in demo:
        rate = next(r[5] for r in RESOURCES if r[0] == rid)
        minutes = _minutes_between(s, e)
        amount = round(rate * minutes / 60.0, 2)
        bid = next_id(conn, "booking", "BK-")
        conn.execute(
            "INSERT INTO bookings(booking_id, member_id, resource_id, booking_date,"
            " start_time, end_time, minutes, amount, status, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,'confirmed',?)",
            (bid, mid, rid, d, s, e, minutes, amount, now),
        )
        conn.execute(
            "INSERT INTO ledger(member_id, ts, entry_date, kind, description, amount,"
            " credits_delta, dues_delta, booking_id) VALUES(?,?,?,?,?,?,?,?,?)",
            (mid, now, d, "booking_charge",
             f"{_display(rid)} {d} {s}-{e}", amount, 0.0, 0.0, bid),
        )
        created.append(bid)

    # ---- last month's history, so send_invoice has something to render ----
    first_this = today.replace(day=1)
    last_month_end = first_this - timedelta(days=1)
    lm = last_month_end.strftime("%Y-%m")
    history = [
        ("M001", "desk-hot",      f"{lm}-04", 480, "Hot Desk full day"),
        ("M001", "room-huddle",   f"{lm}-11", 120, "Huddle Room 2h"),
        ("M001", "room-boardroom",f"{lm}-19", 180, "Boardroom 3h"),
        ("M002", "desk-dedicated",f"{lm}-07", 480, "Dedicated Desk full day"),
        ("M003", "studio-podcast",f"{lm}-14", 240, "Podcast Studio 4h"),
    ]
    for mid, rid, d, minutes, desc in history:
        rate = next(r[5] for r in RESOURCES if r[0] == rid)
        amount = round(rate * minutes / 60.0, 2)
        conn.execute(
            "INSERT INTO ledger(member_id, ts, entry_date, kind, description, amount,"
            " credits_delta, dues_delta, booking_id) VALUES(?,?,?,?,?,?,?,?,NULL)",
            (mid, now, d, "booking_charge", desc, amount, 0.0, 0.0),
        )
    conn.execute(
        "INSERT INTO ledger(member_id, ts, entry_date, kind, description, amount,"
        " credits_delta, dues_delta, booking_id) VALUES(?,?,?,?,?,?,?,?,NULL)",
        ("M001", now, f"{lm}-01", "topup", "Credit top-up", -5000.0, 5000.0, 0.0),
    )

    return {"bookings": created, "last_month": lm, "today": today.isoformat()}


def _minutes_between(start: str, end: str) -> int:
    sh, sm = (int(x) for x in start.split(":"))
    eh, em = (int(x) for x in end.split(":"))
    return (eh * 60 + em) - (sh * 60 + sm)


def _display(resource_id: str) -> str:
    for r in RESOURCES:
        if r[0] == resource_id:
            return r[1]
    return resource_id


# ---------------------------------------------------------------- lifecycle
def init_db(db_file: Path | str | None = None, *, reset: bool = False,
            with_seed: bool = True) -> dict[str, Any]:
    path = Path(db_file) if db_file else settings.db_file
    if reset and path.exists():
        path.unlink()
    with tx(path) as conn:
        conn.executescript(SCHEMA)
        info: dict[str, Any] = {"db": str(path), "seeded": False}
        if with_seed:
            existing = conn.execute("SELECT COUNT(*) c FROM members").fetchone()["c"]
            if existing == 0:
                info.update(seed(conn))
                info["seeded"] = True
    return info


# ---------------------------------------------------------------- audit
def audit(conn: sqlite3.Connection, *, tool: str, args: dict[str, Any],
          outcome: str, session_member_id: str | None = None,
          error_code: str | None = None, note: str | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_log(ts, session_member_id, tool, args_json, outcome,"
        " error_code, note) VALUES(?,?,?,?,?,?,?)",
        (datetime.now().isoformat(timespec="seconds"), session_member_id, tool,
         json.dumps(args, sort_keys=True, default=str), outcome, error_code, note),
    )


# ---------------------------------------------------------------- read helpers
def get_member(conn: sqlite3.Connection, member_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM members WHERE member_id = ?", (member_id,)
    ).fetchone()


def get_resource(conn: sqlite3.Connection, resource_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM resources WHERE resource_id = ? AND active = 1", (resource_id,)
    ).fetchone()


def all_resources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM resources WHERE active = 1 ORDER BY category, rate_per_hour"
    ).fetchall()


def alias_map(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["alias"]: r["resource_id"]
            for r in conn.execute("SELECT alias, resource_id FROM resource_aliases")}


def get_booking(conn: sqlite3.Connection, booking_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)
    ).fetchone()


def member_bookings(conn: sqlite3.Connection, member_id: str, *,
                    status: str | None = "confirmed") -> list[sqlite3.Row]:
    sql = ("SELECT b.*, r.display_name FROM bookings b"
           " JOIN resources r ON r.resource_id = b.resource_id"
           " WHERE b.member_id = ?")
    params: list[Any] = [member_id]
    if status:
        sql += " AND b.status = ?"
        params.append(status)
    sql += " ORDER BY b.booking_date, b.start_time"
    return conn.execute(sql, params).fetchall()


def overlapping(conn: sqlite3.Connection, resource_id: str, d: str,
                start: str, end: str) -> list[sqlite3.Row]:
    """Confirmed bookings on `resource_id`/`d` that overlap [start, end)."""
    return conn.execute(
        "SELECT * FROM bookings WHERE resource_id = ? AND booking_date = ?"
        " AND status = 'confirmed' AND start_time < ? AND end_time > ?"
        " ORDER BY start_time",
        (resource_id, d, end, start),
    ).fetchall()
