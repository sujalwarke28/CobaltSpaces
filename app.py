"""Cobalt Creek front-desk assistant -- Streamlit chat UI.

    streamlit run app.py

Shows the things a marker and a user both want to see:
  * a normal chat thread
  * every tool call, with its arguments and its JSON result, expandable inline
  * the confirmation gate as explicit Yes / No buttons (typing "yes" also works)
  * live credits, dues and upcoming bookings in the sidebar
  * provider / member / iteration-cap switches, and a database reset
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import streamlit as st

from cobalt.agent import Agent
from cobalt.config import reload_settings, settings
from cobalt.db import all_resources, init_db, member_bookings, connect
from cobalt.llm import MockClient, build_client
from cobalt.tools import SIDE_EFFECT_TOOLS, execute_tool

st.set_page_config(page_title="Cobalt Creek Front Desk", page_icon="\U0001f3e2",
                   layout="centered", initial_sidebar_state="expanded")

CSS = """
<style>
  .block-container {padding-top: 2.2rem; max-width: 50rem;}
  .cc-tool {border-left: 3px solid #4c8bf5; background: rgba(76,139,245,.07);
            padding: .45rem .7rem; border-radius: 4px; margin: .35rem 0;
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            font-size: .78rem;}
  .cc-ok   {border-left-color: #2faa6a; background: rgba(47,170,106,.08);}
  .cc-err  {border-left-color: #d9822b; background: rgba(217,130,43,.09);}
  .cc-hold {border-left-color: #b561d8; background: rgba(181,97,216,.09);}
  .cc-badge{display:inline-block; padding:.05rem .4rem; border-radius:3px;
            font-size:.68rem; font-weight:600; letter-spacing:.02em;
            margin-right:.4rem; vertical-align:middle;}
  .cc-metric{font-size:.76rem; opacity:.75; margin-bottom:-.3rem;}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers
@st.cache_resource
def bootstrap() -> dict:
    return init_db()


def member_options() -> list[tuple[str, str]]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT member_id, name, active FROM members ORDER BY member_id"
        ).fetchall()
    finally:
        conn.close()
    return [(r["member_id"], f"{r['member_id']} - {r['name']}"
             + ("" if r["active"] else " (inactive)")) for r in rows]


def resource_rows() -> list[dict]:
    conn = connect()
    try:
        return [dict(r) for r in all_resources(conn)]
    finally:
        conn.close()


def new_agent() -> Agent:
    provider = st.session_state.provider
    try:
        client = (MockClient(today=date.today())
                  if provider == "mock"
                  else build_client(provider, model=st.session_state.model or None))
    except Exception as exc:
        st.session_state.provider_error = str(exc)
        client = MockClient(today=date.today())
    else:
        st.session_state.provider_error = None
    return Agent(client,
                 session_member_id=st.session_state.member_id,
                 max_iterations=st.session_state.max_iters,
                 require_confirmation=st.session_state.require_confirm)


def reset_chat() -> None:
    st.session_state.agent = new_agent()
    st.session_state.history = []
    st.session_state.pending = None


def render_tool_block(ev) -> None:
    """One tool call / result / gate, as an expandable inline block."""
    if ev.kind == "confirm_request":
        st.markdown(
            f"<div class='cc-tool cc-hold'><span class='cc-badge' "
            f"style='background:#b561d8;color:#fff'>HELD FOR CONFIRMATION</span>"
            f"{ev.tool}</div>", unsafe_allow_html=True)
        with st.expander(f"arguments held for `{ev.tool}`", expanded=False):
            st.code(json.dumps(ev.args, indent=2), language="json")
        return

    if ev.kind == "malformed_args":
        st.markdown(
            f"<div class='cc-tool cc-err'><span class='cc-badge' "
            f"style='background:#d9822b;color:#fff'>MALFORMED ARGS</span>"
            f"{ev.tool} &mdash; {ev.text}</div>", unsafe_allow_html=True)
        return

    if ev.kind == "tool_call":
        args = ", ".join(f"{k}={v!r}" for k, v in ev.args.items())
        side = " (side effect)" if ev.tool in SIDE_EFFECT_TOOLS else ""
        st.markdown(f"<div class='cc-tool'><span class='cc-badge' "
                    f"style='background:#4c8bf5;color:#fff'>CALL</span>"
                    f"{ev.tool}({args}){side}</div>", unsafe_allow_html=True)
        return

    if ev.kind == "tool_result":
        ok = bool(ev.result.get("ok"))
        cls = "cc-ok" if ok else "cc-err"
        badge = "#2faa6a" if ok else "#d9822b"
        label = "RESULT" if ok else f"ERROR &middot; {ev.result.get('error_code','')}"
        summary = ev.result.get("message") or ev.result.get("error") or ""
        st.markdown(f"<div class='cc-tool {cls}'><span class='cc-badge' "
                    f"style='background:{badge};color:#fff'>{label}</span>"
                    f"{summary}</div>", unsafe_allow_html=True)
        with st.expander(f"raw result from `{ev.tool}`", expanded=False):
            st.code(json.dumps(ev.result, indent=2, default=str), language="json")
        return

    if ev.kind == "confirm_granted":
        st.markdown("<div class='cc-tool cc-ok'><span class='cc-badge' "
                    "style='background:#2faa6a;color:#fff'>CONFIRMED BY USER</span>"
                    f"{ev.tool}</div>", unsafe_allow_html=True)
    elif ev.kind == "confirm_declined":
        st.markdown("<div class='cc-tool'><span class='cc-badge' "
                    "style='background:#888;color:#fff'>DECLINED</span>"
                    "nothing was changed</div>", unsafe_allow_html=True)
    elif ev.kind == "confirm_dropped":
        st.markdown("<div class='cc-tool'><span class='cc-badge' "
                    "style='background:#888;color:#fff'>HELD ACTION DROPPED</span>"
                    "reply was not a clear yes</div>", unsafe_allow_html=True)
    elif ev.kind == "limit_reached":
        st.markdown(f"<div class='cc-tool cc-err'><span class='cc-badge' "
                    f"style='background:#d9822b;color:#fff'>ITERATION CAP</span>"
                    f"{ev.text}</div>", unsafe_allow_html=True)
    elif ev.kind == "provider_error":
        st.markdown(f"<div class='cc-tool cc-err'><span class='cc-badge' "
                    f"style='background:#c0392b;color:#fff'>PROVIDER ERROR</span>"
                    f"{ev.text[:200]}</div>", unsafe_allow_html=True)


def handle(text: str) -> None:
    st.session_state.history.append({"role": "user", "text": text})
    reply = st.session_state.agent.send(text)
    st.session_state.history.append({
        "role": "assistant", "text": reply.text,
        "events": [e for e in reply.events
                   if e.kind != "assistant" or e.text != reply.text],
        "stop": reply.stop_reason, "iterations": reply.iterations,
        "usage": reply.usage,
    })
    st.session_state.pending = reply.pending


# ------------------------------------------------------------------ state
bootstrap()
defaults = {
    "provider": settings.provider,
    "model": "",
    "member_id": settings.session_member_id,
    "max_iters": settings.max_tool_iterations,
    "require_confirm": settings.require_confirmation,
    "history": [],
    "pending": None,
    "provider_error": None,
}
for k, v in defaults.items():
    st.session_state.setdefault(k, v)
if "agent" not in st.session_state:
    st.session_state.agent = new_agent()


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.markdown("### Cobalt Creek")
    st.caption("Front-desk booking & billing assistant")

    providers = ["mock", "groq", "gemini"]
    prov = st.selectbox(
        "LLM provider", providers, index=providers.index(st.session_state.provider)
        if st.session_state.provider in providers else 0,
        help="`mock` is a rule-based offline agent and needs no API key.")
    model = st.text_input(
        "Model override", value=st.session_state.model,
        placeholder=settings.active_model(prov),
        help="Leave blank to use the model from your .env")

    opts = member_options()
    ids = [m[0] for m in opts]
    labels = {m[0]: m[1] for m in opts}
    mem = st.selectbox(
        "Signed in as", ids,
        index=ids.index(st.session_state.member_id)
        if st.session_state.member_id in ids else 0,
        format_func=lambda m: labels.get(m, m),
        help="The authenticated member. The tool layer refuses to act on anyone else.")

    with st.expander("Agent settings"):
        iters = st.slider("Max tool iterations", 1, 12,
                          st.session_state.max_iters,
                          help="Task 2: hard bound on the tool-calling loop")
        conf = st.toggle("Require confirmation for side effects",
                         value=st.session_state.require_confirm,
                         help="Task 3. Turn off only to see why it matters.")
        if not conf:
            st.warning("Confirmation is OFF. Bookings, cancellations and invoices "
                       "will execute without asking.", icon="⚠️")

    changed = (prov != st.session_state.provider or model != st.session_state.model
               or mem != st.session_state.member_id or iters != st.session_state.max_iters
               or conf != st.session_state.require_confirm)
    if changed:
        st.session_state.update(provider=prov, model=model, member_id=mem,
                                max_iters=iters, require_confirm=conf)
        reset_chat()
        st.rerun()

    if st.session_state.provider_error:
        st.error(f"Falling back to mock: {st.session_state.provider_error}",
                 icon="\U0001f511")
    elif prov == "mock":
        st.info("Offline rule-based agent — no API key needed.", icon="\U0001f9ea")
    else:
        st.success(f"{prov} · {model or settings.active_model(prov)}",
                   icon="\U0001f517")

    st.divider()

    # ---- live account panel ----
    bal = execute_tool("get_balance", {"member_id": st.session_state.member_id},
                       session_member_id=st.session_state.member_id)
    if bal.get("ok"):
        st.markdown(f"**{bal['name']}** · `{bal['member_id']}` · {bal['plan']}")
        c1, c2 = st.columns(2)
        c1.metric("Credits", bal["credit_balance_formatted"])
        c2.metric("Dues", bal["dues_formatted"])
        st.markdown("<div class='cc-metric'>Upcoming bookings</div>",
                    unsafe_allow_html=True)
        if bal["upcoming_bookings"]:
            for b in bal["upcoming_bookings"]:
                st.caption(f"`{b['booking_id']}` {b['resource_name']} · "
                           f"{b['date']} {b['start']}–{b['end']}")
        else:
            st.caption("_none_")
    else:
        st.warning(bal.get("error", "Could not load this member."), icon="⚠️")

    with st.expander("Rates"):
        for r in resource_rows():
            st.caption(f"`{r['resource_id']}` {r['display_name']} — "
                       f"{settings.money(r['rate_per_hour'])}/hr, "
                       f"cap {r['capacity']}, {r['units']} unit(s)")

    st.divider()
    b1, b2 = st.columns(2)
    if b1.button("New chat", use_container_width=True):
        reset_chat(); st.rerun()
    if b2.button("Reset data", use_container_width=True,
                 help="Wipe and re-seed the database"):
        init_db(reset=True)
        st.cache_resource.clear()
        reset_chat(); st.rerun()


# ------------------------------------------------------------------ main
st.title("Cobalt Creek Front Desk")
st.caption("Ask me to check availability, book or cancel a room, look up your "
           "balance, or email an invoice. I will always confirm before I change "
           "anything.")

if not st.session_state.history:
    st.markdown("**Try one of these**")
    samples = [
        "Is the big room free on Friday from 2pm to 4pm?",
        "Book the big room tomorrow",
        "What's my balance?",
        "I want to cancel a booking",
        "Email me last month's invoice",
    ]
    cols = st.columns(len(samples))
    for col, s in zip(cols, samples):
        if col.button(s, use_container_width=True, key=f"s_{s}"):
            handle(s); st.rerun()

for msg in st.session_state.history:
    with st.chat_message(msg["role"], avatar="\U0001f464" if msg["role"] == "user"
                         else "\U0001f3e2"):
        if msg["role"] == "assistant":
            for ev in msg.get("events", []):
                render_tool_block(ev)
        st.markdown(msg["text"])
        if msg["role"] == "assistant" and msg.get("stop") == "max_iterations":
            st.caption(f"stopped after {msg['iterations']} iterations")

# ---- the confirmation gate, as buttons ----
pending = st.session_state.pending
if pending is not None:
    st.info(f"**Waiting for your confirmation** — {pending.summary}",
            icon="✋")
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("Yes, go ahead", type="primary", use_container_width=True):
        handle("yes"); st.rerun()
    if c2.button("No, cancel", use_container_width=True):
        handle("no"); st.rerun()

placeholder = ("Type yes or no to confirm..." if pending
               else "Ask about availability, bookings, balance or invoices...")
if prompt := st.chat_input(placeholder):
    handle(prompt)
    st.rerun()

st.caption(f"Case Study 89 · provider `{st.session_state.provider}` · "
           f"member `{st.session_state.member_id}` · "
           f"confirmation {'on' if st.session_state.require_confirm else 'OFF'} · "
           f"max {st.session_state.max_iters} iterations")
