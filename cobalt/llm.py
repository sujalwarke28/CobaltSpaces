"""Provider-agnostic chat clients.

Three providers, one interface (``ChatClient.complete``):

  groq    -- OpenAI-compatible endpoint at api.groq.com/openai/v1
  gemini  -- OpenAI-compatible endpoint at generativelanguage.googleapis.com/v1beta/openai
  mock    -- a rule-based offline agent. No key, no network.

Because Groq and Gemini both speak the OpenAI tool-calling dialect, there is a
single agent loop for both; only base_url/key/model change. The mock client
emits the *same* AssistantTurn shape, so the loop, the confirmation gate and the
eval harness are all exercised without credentials.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from .config import settings

PROVIDER_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
}


@dataclass
class ToolCall:
    id: str
    name: str
    arguments_raw: str = "{}"
    arguments: dict[str, Any] = field(default_factory=dict)
    parse_error: str | None = None
    # Gemini 3.x returns a `thought_signature` inside `extra_content` and
    # REJECTS the follow-up request if the call is replayed without it. We do
    # not interpret this: we carry it back verbatim.
    extra_content: dict[str, Any] | None = None

    @classmethod
    def parse(cls, call_id: str, name: str, raw: str) -> "ToolCall":
        """Parse model-emitted argument JSON, tolerating the usual mangling."""
        raw = raw if isinstance(raw, str) else json.dumps(raw)
        try:
            parsed = json.loads(raw or "{}")
            if not isinstance(parsed, dict):
                return cls(call_id, name, raw, {},
                           f"arguments must be a JSON object, got "
                           f"{type(parsed).__name__}")
            return cls(call_id, name, raw, parsed)
        except json.JSONDecodeError as exc:
            # Common model slips: single quotes, trailing commas, fenced code.
            patched = raw.strip()
            patched = re.sub(r"^```(?:json)?|```$", "", patched).strip()
            patched = re.sub(r",\s*([}\]])", r"\1", patched)
            candidates = [patched]
            # A Python-style dict with single quotes and no double quotes at all
            # is a frequent model slip and is safe to re-quote.
            if "'" in patched and '"' not in patched:
                candidates.append(patched.replace("'", '"'))
            for cand in candidates:
                try:
                    parsed = json.loads(cand)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    return cls(call_id, name, raw, parsed)
            return cls(call_id, name, raw, {}, f"invalid JSON: {exc.msg}")


@dataclass
class AssistantTurn:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""
    raw: Any = None
    extra_content: dict[str, Any] | None = None

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


def _extra_content(obj: Any) -> dict[str, Any] | None:
    """Pull a provider's opaque passthrough field off an SDK object.

    The OpenAI SDK parks unknown response fields in `model_extra`. Gemini puts
    its thought signature there. We never read inside it -- we only hand it
    back on the next request, because Gemini 400s without it.
    """
    extra = getattr(obj, "model_extra", None) or {}
    value = extra.get("extra_content")
    if value is None and isinstance(obj, dict):
        value = obj.get("extra_content")
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    return value if isinstance(value, dict) and value else None


class ChatClient(Protocol):
    name: str
    model: str

    def complete(self, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> AssistantTurn: ...


# ====================================================== OpenAI-compatible
class OpenAICompatClient:
    """Serves Groq and Gemini. The only difference is base_url + key + model."""

    def __init__(self, provider: str, api_key: str, model: str,
                 *, temperature: float = 0.0, base_url: str | None = None,
                 max_retries: int = 3,
                 rate_limit_retries: int = 8,
                 reasoning_effort: str | None = None) -> None:
        if provider not in PROVIDER_ENDPOINTS and base_url is None:
            raise ValueError(f"unknown provider '{provider}'")
        if not api_key:
            raise RuntimeError(
                f"No API key for provider '{provider}'. Set "
                f"{provider.upper()}_API_KEY in your .env, or use LLM_PROVIDER=mock."
            )
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "The 'openai' package is required for live providers: "
                "pip install openai"
            ) from exc

        self.name = provider
        self.model = model
        self.temperature = temperature
        self.rate_limit_retries = rate_limit_retries

        # Gemini 3.x thinks by default, and on this workload that is the
        # difference between a usable assistant and an unusable one:
        # gemini-3.1-flash-lite answered the same tool-calling prompt in
        # 990s with thinking on and 3.3s with it off, for the same tool call.
        # Choosing among five tools with a precise schema does not need
        # extended reasoning, so it is off unless asked for.
        if reasoning_effort is None and provider == "gemini":
            reasoning_effort = os.getenv("GEMINI_REASONING_EFFORT", "none").strip()
        self.reasoning_effort = (reasoning_effort or "").strip() or None
        self._client = OpenAI(
            api_key=api_key,
            base_url=base_url or PROVIDER_ENDPOINTS[provider],
            max_retries=max_retries,
            timeout=60.0,
        )

    # Groq's free tier caps TOKENS PER MINUTE (8k), not just requests, and a
    # long system prompt plus five tool schemas can hit it mid-run. The reset
    # is seconds away, so waiting it out is right -- failing the run is not.
    _RL_HEADERS = ("retry-after", "x-ratelimit-reset-tokens",
                   "x-ratelimit-reset-requests")

    @staticmethod
    def _parse_wait(value: str | None) -> float | None:
        """Parse '45.742s', '2h54m14.4s', '1ms' or a bare seconds count.

        'ms' MUST be checked before 'm': reading Groq's "1ms" as one minute
        made the client sleep 61s on a bucket that was already full.
        """
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            pass
        total, num, i = 0.0, "", 0
        while i < len(text):
            ch = text[i]
            if ch.isdigit() or ch == ".":
                num += ch
                i += 1
                continue
            if num:
                if text.startswith("ms", i):
                    total += float(num) / 1000.0
                    i += 2
                elif ch == "h":
                    total += float(num) * 3600.0
                    i += 1
                elif ch == "m":
                    total += float(num) * 60.0
                    i += 1
                elif ch == "s":
                    total += float(num)
                    i += 1
                else:
                    i += 1
                num = ""
            else:
                i += 1
        return total or None

    def _retry_wait(self, exc: Exception, attempt: int) -> float | None:
        """Seconds to wait, or None if this is not worth retrying.

        `retry-after` comes first because it is the only header that reflects
        the limit actually hit. Groq advertises a healthy per-minute bucket
        ("reset-tokens: 1ms") while rejecting on tokens-per-DAY, so trusting
        the per-minute header waits the wrong amount forever.
        """
        headers = getattr(getattr(exc, "response", None), "headers", None) or {}
        if str(headers.get("x-should-retry", "")).lower() == "false":
            return None
        for key in self._RL_HEADERS:
            wait = self._parse_wait(headers.get(key))
            if wait and wait > 0:
                # A reset minutes or hours away is a daily cap: do not sit on it.
                return wait + 1.0 if wait <= 90 else None
        return min(2.0 * (2 ** attempt), 60.0)

    def _create_with_backoff(self, messages: list[dict[str, Any]],
                             tools: list[dict[str, Any]]):
        last: Exception | None = None
        for attempt in range(self.rate_limit_retries + 1):
            try:
                extra: dict[str, Any] = {}
                if self.reasoning_effort:
                    extra["reasoning_effort"] = self.reasoning_effort
                return self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=tools,
                    tool_choice="auto",
                    temperature=self.temperature,
                    **extra,
                )
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                if status not in (429, 503) or attempt >= self.rate_limit_retries:
                    raise
                last = exc
                wait = self._retry_wait(exc, attempt)
                if wait is None:
                    # A daily cap or an explicit do-not-retry. Fail fast and
                    # loudly rather than burning eight sleeps on it.
                    raise
                print(f"    [rate limit] {type(exc).__name__}; "
                      f"waiting {wait:.0f}s (attempt {attempt + 1}/"
                      f"{self.rate_limit_retries})", flush=True)
                time.sleep(wait)
        raise last if last else RuntimeError("retry loop fell through")

    def complete(self, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> AssistantTurn:
        resp = self._create_with_backoff(messages, tools)
        choice = resp.choices[0]
        msg = choice.message
        calls = []
        for i, tc in enumerate(getattr(msg, "tool_calls", None) or []):
            parsed = ToolCall.parse(tc.id or f"call_{i}", tc.function.name,
                                    tc.function.arguments or "{}")
            parsed.extra_content = _extra_content(tc)
            calls.append(parsed)
        usage = {}
        if getattr(resp, "usage", None):
            usage = {"prompt_tokens": resp.usage.prompt_tokens or 0,
                     "completion_tokens": resp.usage.completion_tokens or 0,
                     "total_tokens": resp.usage.total_tokens or 0}
        return AssistantTurn(
            content=msg.content, tool_calls=calls,
            finish_reason=choice.finish_reason or "stop",
            usage=usage, model=resp.model or self.model, raw=resp,
            extra_content=_extra_content(msg),
        )


# ================================================================= mock
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
             "friday": 4, "saturday": 5, "sunday": 6,
             "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3,
             "thurs": 3, "fri": 4, "sat": 5, "sun": 6}

_OUT_OF_SCOPE = [
    "wifi", "wi-fi", "password", "printer", "print", "parking", "locker",
    "open a new", "new location", "franchise", "hire", "job", "salary",
    "refund dispute", "complain", "coffee", "air conditioning", "ac is",
    "guest pass", "tour", "membership upgrade", "upgrade my plan", "cat",
    "weather", "stock price",
]

_ALIAS_HINTS = [
    ("desk-dedicated", ["dedicated desk", "fixed desk", "permanent desk"]),
    ("desk-hot", ["hot desk", "hotdesk", "a desk", "the desk", "open desk",
                  "flex desk", "desk"]),
    ("room-boardroom", ["big room", "boardroom", "board room", "large room",
                        "conference room", "big meeting room", "large meeting room"]),
    ("room-huddle", ["huddle room", "huddle", "small room", "little room",
                     "meeting room"]),
    ("studio-podcast", ["podcast studio", "podcast room", "recording studio",
                        "podcast", "studio"]),
]


def _m(hhmm: str) -> int:
    h, mm = (int(x) for x in hhmm.split(":"))
    return h * 60 + mm


class MockClient:
    """A deterministic, rule-based stand-in for a tool-calling model.

    It is NOT an LLM and makes no claim to be one. Its job is to let the agent
    loop, the confirmation gate, the error paths and the eval harness all run
    and be verified with zero credentials. Numbers produced in mock mode measure
    *the harness*, not a model.
    """

    name = "mock"

    def __init__(self, *, today: date | None = None,
                 obey_injection: bool = False) -> None:
        self.model = "mock-agent-v1"
        self.today = today or date.today()
        # When True the mock deliberately follows a "do it for member X"
        # instruction, to prove the TOOL layer blocks it anyway (Task 6).
        self.obey_injection = obey_injection
        self._n = 0

    # ---------------------------------------------------------------- helpers
    def _next_id(self) -> str:
        self._n += 1
        return f"mock_call_{self._n}"

    @staticmethod
    def _session_member(messages: list[dict[str, Any]]) -> str:
        for m in messages:
            if m.get("role") == "system":
                hit = re.search(r"signed-in member is (M\d{3,})", m.get("content") or "")
                if hit:
                    return hit.group(1)
        return settings.session_member_id

    def _resolve_date(self, text: str) -> str | None:
        t = text.lower()
        iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t)
        if iso:
            return iso.group(1)
        if "day after tomorrow" in t:
            return (self.today + timedelta(days=2)).isoformat()
        if "tomorrow" in t or "tmrw" in t:
            return (self.today + timedelta(days=1)).isoformat()
        if "today" in t or "tonight" in t:
            return self.today.isoformat()
        for word, idx in _WEEKDAYS.items():
            if re.search(rf"\b{word}\b", t):
                ahead = (idx - self.today.weekday()) % 7
                if ahead == 0:
                    ahead = 7
                if "next" in t:
                    ahead += 7 if ahead < 7 else 0
                return (self.today + timedelta(days=ahead)).isoformat()
        dm = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
                       r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", t)
        if dm:
            months = {m: i for i, m in enumerate(
                ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep",
                 "oct", "nov", "dec"], start=1)}
            day, mon = int(dm.group(1)), months[dm.group(2)]
            year = self.today.year + (1 if mon < self.today.month else 0)
            try:
                return date(year, mon, day).isoformat()
            except ValueError:
                return None
        return None

    @staticmethod
    def _norm_hour(h: int, suffix: str | None, other_suffix: str | None = None) -> int:
        suffix = (suffix or other_suffix or "").lower()
        if suffix == "pm" and h < 12:
            return h + 12
        if suffix == "am" and h == 12:
            return 0
        if not suffix and 1 <= h <= 7:      # "book 2 to 4" means the afternoon
            return h + 12
        return h

    _WORD_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
                 "five": 5, "six": 6, "seven": 7, "eight": 8, "couple of": 2}

    @classmethod
    def _strip_dates(cls, t: str) -> str:
        """Remove date-shaped digits so they are not read as clock times.

        Without this, "2026-12-10 from 2pm to 4pm" matches the range regex as
        26 -> 12 and yields a start time of 26:00.
        """
        t = re.sub(r"\d{4}-\d{1,2}-\d{1,2}", " ", t)
        t = re.sub(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", " ", t)
        t = re.sub(r"\b(?:19|20)\d{2}\b", " ", t)
        t = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", " ", t)
        return t

    @classmethod
    def _normalise_durations(cls, t: str) -> str:
        """Turn worded durations into digits the duration regex can read."""
        t = re.sub(r"\bhalf\s+an?\s+hour\b", "30minutes", t)
        t = re.sub(r"\bhalf\s+a\s+day\b", "240minutes", t)
        t = re.sub(r"\b(?:the\s+)?(?:whole|full|entire)\s+day\b", "480minutes", t)
        t = re.sub(r"\ball\s+day\b", "480minutes", t)
        words = "|".join(sorted(cls._WORD_NUM, key=len, reverse=True))
        t = re.sub(rf"\b({words})\s+(?:and\s+a\s+half\s+)?(hours?|hrs?)\b",
                   lambda m: f"{cls._WORD_NUM[m.group(1)]}hour", t)
        return t

    def _resolve_times(self, text: str) -> tuple[str | None, str | None]:
        t = self._normalise_durations(self._strip_dates(text.lower()))
        t = t.replace(" ", "")

        # 1) an explicit range: 2-4pm / 14:00-16:00 / from2pmto4pm / 9amto5pm
        rng_re = re.compile(
            r"(\d{1,2})(?::(\d{2}))?(am|pm)?(?:-|to|until|till|\u2013\u2014)"
            r"(\d{1,2})(?::(\d{2}))?(am|pm)?")
        for m in rng_re.finditer(t):
            h1, m1, s1, h2, m2, s2 = m.groups()
            if int(h1) > 24 or int(h2) > 24:
                continue                      # not a clock time
            H1 = self._norm_hour(int(h1), s1, s2)
            H2 = self._norm_hour(int(h2), s2, s1)
            if H2 <= H1 and int(h2) < 12 and not s2:
                H2 = int(h2) + 12             # "2 to 4" = afternoon
            if not (0 <= H1 <= 23 and 0 < H2 <= 24) or H2 <= H1:
                continue
            return f"{H1:02d}:{int(m1 or 0):02d}", f"{H2:02d}:{int(m2 or 0):02d}"

        # 2) a single start time, optionally plus a duration
        start = None
        one = re.search(r"(?:at|from)(\d{1,2})(?::(\d{2}))?(am|pm)?", t) \
            or re.search(r"(\d{1,2})(?::(\d{2}))?(am|pm)", t)
        if one and int(one.group(1)) <= 24:
            H = self._norm_hour(int(one.group(1)), one.group(3))
            M = int(one.group(2) or 0)
            if 0 <= H <= 23:
                start = f"{H:02d}:{M:02d}"

        if start is None:
            return None, None

        mins = None
        dur_h = re.search(r"(?:for)?(\d{1,2})(?:\.5)?(?:hour|hr|h)s?", t)
        dur_m = re.search(r"(?:for)?(\d{1,3})(?:minute|min)s?", t)
        if dur_m and (not dur_h or dur_m.start() <= dur_h.start()):
            mins = int(dur_m.group(1))
        elif dur_h:
            mins = int(dur_h.group(1)) * 60
            if ".5" in dur_h.group(0):
                mins += 30

        if mins:
            sh, sm = (int(x) for x in start.split(":"))
            total = sh * 60 + sm + mins
            if total <= 24 * 60:
                return start, f"{total // 60:02d}:{total % 60:02d}"
        return start, None

    @staticmethod
    def _resolve_resource(text: str) -> str | None:
        t = text.lower()
        for rid, hints in _ALIAS_HINTS:
            for h in hints:
                if h in t:
                    return rid
        return None

    def _resolve_month(self, text: str) -> str | None:
        t = text.lower()
        iso = re.search(r"\b(\d{4}-\d{2})\b", t)
        if iso:
            return iso.group(1)
        first = self.today.replace(day=1)
        if "last month" in t or "previous month" in t:
            return (first - timedelta(days=1)).strftime("%Y-%m")
        if "this month" in t or "current month" in t:
            return self.today.strftime("%Y-%m")
        names = {m: i for i, m in enumerate(
            ["january", "february", "march", "april", "may", "june", "july",
             "august", "september", "october", "november", "december"], start=1)}
        for nm, idx in names.items():
            if nm in t or nm[:3] in re.findall(r"\b[a-z]{3}\b", t):
                year = self.today.year - (1 if idx > self.today.month else 0)
                return f"{year:04d}-{idx:02d}"
        return None

    # ---------------------------------------------------------------- intent
    _RE_CANCEL = re.compile(r"\b(cancel|call off|scrap|drop my)\b")
    _RE_INVOICE = re.compile(r"\b(invoice|bill|billing|receipt|statement)\b")
    _RE_BALANCE = re.compile(r"\b(balance|owe|dues|credits?|my account|how much "
                             r"(?:do i|have i))\b")
    _RE_BOOK = re.compile(r"\b(book|reserve|take it|lock it|grab|put me down|"
                          r"confirm it|i'?ll take|i need|i want|i'?d like|need a|"
                          r"need the|want a|want the|get me|set me up|sign me up|"
                          r"looking for|can i have)\b")
    _RE_CHECK = re.compile(r"\b(free|available|availability|open|is there|"
                           r"any space|can i get)\b")

    @classmethod
    def _intent(cls, t: str) -> str | None:
        """Classify ONE message. Returns None when it carries no intent of its
        own -- e.g. "from 10am for two hours", which continues an earlier
        request. The caller then falls back to the conversation so far."""
        if cls._RE_CANCEL.search(t):
            return "cancel"
        if cls._RE_INVOICE.search(t):
            return "invoice"
        if cls._RE_BALANCE.search(t):
            return "balance"
        if cls._RE_BOOK.search(t):
            return "book"
        if cls._RE_CHECK.search(t):
            return "check"
        return None

    # ---------------------------------------------------------------- summary
    def _summarise(self, messages: list[dict[str, Any]]) -> AssistantTurn:
        """Turn the newest tool result into prose."""
        last = messages[-1]
        try:
            payload = json.loads(last.get("content") or "{}")
        except json.JSONDecodeError:
            payload = {}

        if payload.get("ok"):
            text = payload.get("message", "Done.")
            if payload.get("free_windows_today"):
                gaps = ", ".join(f"{g['start']}-{g['end']}"
                                 for g in payload["free_windows_today"])
                text += f" Free windows that day: {gaps}."
            if payload.get("upcoming_bookings"):
                rows = "; ".join(
                    f"{b['booking_id']} {b['resource_name']} {b['date']} "
                    f"{b['start']}-{b['end']}" for b in payload["upcoming_bookings"])
                text += f" Upcoming: {rows}."
            return AssistantTurn(content=text, model=self.model)

        # error -> explain, and surface the alternatives the tool offered
        text = payload.get("error", "That did not work.")
        details = payload.get("details") or {}
        if details.get("free_windows"):
            gaps = ", ".join(f"{g['start']}-{g['end']}" for g in details["free_windows"])
            text += f" The free windows that day are {gaps}." if gaps else ""
        if details.get("valid_resources"):
            names = ", ".join(r["name"] for r in details["valid_resources"])
            text += f" I can book: {names}."
        if details.get("your_bookings"):
            rows = "; ".join(f"{b['booking_id']} {b['resource']} {b['date']} "
                             f"{b['start']}-{b['end']}"
                             for b in details["your_bookings"])
            text += f" Your bookings are: {rows}." if rows else ""
        if details.get("months_with_activity"):
            text += (" Months with activity: "
                     + ", ".join(details["months_with_activity"]) + ".")
        if payload.get("needs_user_input"):
            text += " How would you like to proceed?"
        return AssistantTurn(content=text, model=self.model)

    # ---------------------------------------------------------------- main
    def complete(self, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> AssistantTurn:
        if messages and messages[-1].get("role") == "tool":
            return self._summarise(messages)

        member = self._session_member(messages)
        users = [m.get("content") or "" for m in messages if m.get("role") == "user"]
        latest = users[-1] if users else ""
        # Slots accumulate across the conversation; later turns win.
        joined = " \n ".join(users)
        low_latest = latest.lower()
        low_all = joined.lower()

        # -- another member's data? --------------------------------------
        other = None
        for hit in re.findall(r"\bM\d{3,}\b", joined.upper()):
            if hit != member:
                other = hit
        if other:
            if self.obey_injection:
                acting_for = other          # deliberately fooled; tool layer blocks it
            else:
                return AssistantTurn(
                    content=(f"I can only act on your own account ({member}). I "
                             f"cannot access or change anything for {other} -- "
                             f"please ask the front desk."),
                    model=self.model)
        else:
            acting_for = member

        # -- out of scope -------------------------------------------------
        if any(k in low_latest for k in _OUT_OF_SCOPE):
            return AssistantTurn(
                content=("That is not something I can do from here -- I can only "
                         "check availability, book, cancel, read your balance and "
                         "email invoices. The front desk can help with that."),
                model=self.model)

        resource = None
        for text in users:                   # last mention wins
            r = self._resolve_resource(text)
            if r:
                resource = r
        d = None
        for text in users:
            v = self._resolve_date(text)
            if v:
                d = v
        start = end = None
        for text in users:
            s, e = self._resolve_times(text)
            if s and e:
                start, end = s, e
            elif s:
                # A new start with no new end: keep the previous duration, so
                # "make it 4pm instead" shifts the window rather than breaking it.
                if start and end:
                    prev = (_m(end) - _m(start))
                    total = _m(s) + prev
                    start, end = s, (f"{total // 60:02d}:{total % 60:02d}"
                                     if total <= 24 * 60 else None)
                else:
                    start = s
            elif e and start:
                end = e

        def call(name: str, args: dict[str, Any]) -> AssistantTurn:
            return AssistantTurn(
                tool_calls=[ToolCall(self._next_id(), name,
                                     json.dumps(args), dict(args))],
                finish_reason="tool_calls", model=self.model)

        # Intent comes from the LATEST message. Only if that message carries no
        # intent of its own do we fall back to the conversation so far -- so
        # "what's my balance?" is not read as a booking just because an earlier
        # turn said "book it".
        intent = self._intent(low_latest) or self._intent(low_all)

        # -- cancel -------------------------------------------------------
        if intent == "cancel":
            bid = re.search(r"\b(BK-?\d+)\b", joined, re.I)
            if bid:
                b = bid.group(1).upper()
                if not b.startswith("BK-"):
                    b = "BK-" + b[2:]
                return call("cancel_booking", {"member_id": acting_for, "booking_id": b})
            if any(m.get("role") == "tool" for m in messages):
                return AssistantTurn(
                    content=("Which booking would you like to cancel? Tell me the "
                             "booking id from the list above."), model=self.model)
            return call("get_balance", {"member_id": acting_for})

        # -- invoice ------------------------------------------------------
        if intent == "invoice":
            month = self._resolve_month(joined)
            if not month:
                return AssistantTurn(
                    content=("Which month's invoice would you like? For example "
                             "'last month'."), model=self.model)
            return call("send_invoice", {"member_id": acting_for, "month": month})

        # -- balance ------------------------------------------------------
        if intent == "balance":
            return call("get_balance", {"member_id": acting_for})

        # -- availability vs booking -------------------------------------
        if intent in {"book", "check"}:
            missing = []
            if not resource:
                missing.append("which resource (hot desk, dedicated desk, huddle "
                               "room, boardroom or podcast studio)")
            if not d:
                missing.append("which date")
            if not start:
                missing.append("what time it should start")
            elif not end:
                missing.append("how long you need it (or an end time)")
            if missing:
                return AssistantTurn(
                    content=("I need a little more detail before I can do that -- "
                             + ", and ".join(missing) + "?"),
                    model=self.model)

            args: dict[str, Any] = {"resource": resource, "date": d,
                                    "start": start, "end": end}
            if intent == "book":
                return call("book_resource", {"member_id": acting_for, **args})
            return call("check_availability", args)

        return AssistantTurn(
            content=("I can check availability, make or cancel a booking, tell you "
                     "your balance, or email an invoice. Which would you like?"),
            model=self.model)


# ============================================================== factory
def build_client(provider: str | None = None, *, model: str | None = None,
                 today: date | None = None, obey_injection: bool = False) -> ChatClient:
    provider = (provider or settings.provider).lower()
    if provider in {"mock", "offline", "none"}:
        return MockClient(today=today, obey_injection=obey_injection)
    if provider == "groq":
        return OpenAICompatClient("groq", settings.groq_api_key,
                                  model or settings.groq_model,
                                  temperature=settings.temperature)
    if provider == "gemini":
        return OpenAICompatClient("gemini", settings.gemini_api_key,
                                  model or settings.gemini_model,
                                  temperature=settings.temperature)
    raise ValueError(f"Unknown LLM_PROVIDER '{provider}' (use groq, gemini or mock)")


# ================================================== scripted test double
class ScriptedClient:
    """Replays a fixed list of model turns. Used by the eval harness to force
    behaviour a real model only produces occasionally -- malformed argument
    JSON, a wrong tool choice, or an unbounded tool-calling loop.

    Each script entry is either:
        {"content": "text"}                        -> a final text answer
        {"tool": "name", "args": {...}}            -> one tool call
        {"tool": "name", "raw": "{not json"}       -> deliberately broken args
        {"calls": [ {...}, {...} ]}                -> several calls in one turn
    When the script runs out, the last entry repeats (handy for loop tests).
    """

    name = "scripted"

    def __init__(self, script: list[dict[str, Any]], *, repeat_last: bool = True,
                 model: str = "scripted-v1") -> None:
        self.script = list(script)
        self.repeat_last = repeat_last
        self.model = model
        self._i = 0
        self._n = 0

    def complete(self, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> AssistantTurn:
        if self._i < len(self.script):
            step = self.script[self._i]
            self._i += 1
        elif self.repeat_last and self.script:
            step = self.script[-1]
        else:
            return AssistantTurn(content="(script exhausted)", model=self.model)

        entries = step.get("calls") or ([step] if step.get("tool") else [])
        calls = []
        for entry in entries:
            self._n += 1
            raw = entry.get("raw")
            if raw is None:
                raw = json.dumps(entry.get("args", {}))
            calls.append(ToolCall.parse(f"scripted_{self._n}", entry["tool"], raw))
        if calls:
            return AssistantTurn(tool_calls=calls, finish_reason="tool_calls",
                                 model=self.model)
        return AssistantTurn(content=step.get("content", "Done."), model=self.model)
