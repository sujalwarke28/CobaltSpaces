#!/usr/bin/env python3
"""Terminal chat with the Cobalt Creek agent.

A dependency-free fallback for the Streamlit UI -- useful for demos over SSH,
for recording transcripts, and for checking the agent without a browser.

    python chat.py                      # offline mock provider
    python chat.py --provider groq
    python chat.py --provider gemini --member M002
    python chat.py --no-confirm         # show why the gate matters
    python chat.py --reset              # re-seed the database first

Commands inside the chat:  /balance  /bookings  /tools  /reset  /new  /quit
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cobalt.agent import Agent
from cobalt.config import settings
from cobalt.db import init_db
from cobalt.llm import MockClient, build_client
from cobalt.schemas import TOOL_SPECS
from cobalt.tools import SIDE_EFFECT_TOOLS, execute_tool

C = {"user": "\033[96m", "bot": "\033[92m", "tool": "\033[94m",
     "err": "\033[91m", "hold": "\033[95m", "dim": "\033[2m", "off": "\033[0m",
     "bold": "\033[1m"}


def paint(key: str, text: str, colour: bool = True) -> str:
    return f"{C[key]}{text}{C['off']}" if colour else text


def show_events(reply, colour: bool, raw: bool) -> None:
    for ev in reply.events:
        if ev.kind == "tool_call":
            args = ", ".join(f"{k}={v!r}" for k, v in ev.args.items())
            side = " [side effect]" if ev.tool in SIDE_EFFECT_TOOLS else ""
            print(paint("tool", f"    -> {ev.tool}({args}){side}", colour))
        elif ev.kind == "tool_result":
            ok = ev.result.get("ok")
            key = "tool" if ok else "err"
            tag = "ok" if ok else f"ERROR {ev.result.get('error_code')}"
            msg = ev.result.get("message") or ev.result.get("error") or ""
            print(paint(key, f"    <- {tag}: {msg}", colour))
            if raw:
                print(paint("dim", "       " + json.dumps(ev.result, default=str)[:600],
                            colour))
        elif ev.kind == "confirm_request":
            print(paint("hold", f"    !! held for confirmation: {ev.tool}", colour))
        elif ev.kind == "confirm_granted":
            print(paint("tool", f"    ++ user confirmed: {ev.tool}", colour))
        elif ev.kind == "confirm_declined":
            print(paint("dim", "    -- declined, nothing changed", colour))
        elif ev.kind == "confirm_dropped":
            print(paint("dim", "    -- held action dropped (reply was not a yes)",
                        colour))
        elif ev.kind == "malformed_args":
            print(paint("err", f"    !! malformed arguments from the model: {ev.text}",
                        colour))
        elif ev.kind == "limit_reached":
            print(paint("err", f"    !! {ev.text}", colour))
        elif ev.kind == "provider_error":
            print(paint("err", f"    !! provider error: {ev.text[:160]}", colour))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=settings.provider)
    ap.add_argument("--model", default=None)
    ap.add_argument("--member", default=settings.session_member_id)
    ap.add_argument("--max-iterations", type=int, default=settings.max_tool_iterations)
    ap.add_argument("--no-confirm", action="store_true",
                    help="disable the confirmation gate (demonstration only)")
    ap.add_argument("--reset", action="store_true", help="re-seed the database first")
    ap.add_argument("--raw", action="store_true", help="print full tool JSON")
    ap.add_argument("--no-colour", action="store_true")
    a = ap.parse_args()

    colour = not a.no_colour and sys.stdout.isatty()
    init_db(reset=a.reset)

    try:
        client = (MockClient(today=date.today()) if a.provider in {"mock", "offline"}
                  else build_client(a.provider, model=a.model))
    except Exception as exc:
        print(paint("err", f"Could not start provider '{a.provider}': {exc}", colour))
        print(paint("dim", "Falling back to the offline mock provider.", colour))
        client = MockClient(today=date.today())

    member = a.member.upper()
    agent = Agent(client, session_member_id=member,
                  max_iterations=a.max_iterations,
                  require_confirmation=not a.no_confirm)

    print(paint("bold", "\n  Cobalt Creek Front Desk", colour))
    print(paint("dim", f"  provider={client.name} model={client.model} "
                       f"member={member} ({agent.member_name})", colour))
    print(paint("dim", f"  confirmation={'OFF' if a.no_confirm else 'on'} "
                       f"max_iterations={a.max_iterations} today={date.today()}",
                colour))
    if a.no_confirm:
        print(paint("err", "  WARNING: side effects will execute without asking.",
                    colour))
    print(paint("dim", "  commands: /balance /bookings /tools /reset /new /quit\n",
                colour))

    while True:
        try:
            text = input(paint("user", "you > ", colour)).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nbye")
            return 0
        if not text:
            continue

        low = text.lower()
        if low in {"/quit", "/exit", "/q"}:
            print("bye")
            return 0
        if low == "/new":
            agent.reset()
            print(paint("dim", "  (new conversation)\n", colour))
            continue
        if low == "/reset":
            init_db(reset=True)
            agent.reset()
            print(paint("dim", "  (database re-seeded, new conversation)\n", colour))
            continue
        if low == "/tools":
            for spec in TOOL_SPECS:
                side = " [side effect]" if spec["name"] in SIDE_EFFECT_TOOLS else ""
                req = ", ".join(spec["parameters"]["required"])
                print(paint("tool", f"  {spec['name']}({req}){side}", colour))
            print()
            continue
        if low in {"/balance", "/bookings"}:
            r = execute_tool("get_balance", {"member_id": member},
                             session_member_id=member)
            if not r.get("ok"):
                print(paint("err", f"  {r.get('error')}\n", colour))
                continue
            if low == "/balance":
                print(paint("tool", f"  credits {r['credit_balance_formatted']} | "
                                    f"dues {r['dues_formatted']} | "
                                    f"spend this month {r['spend_this_month']}\n",
                            colour))
            else:
                if not r["upcoming_bookings"]:
                    print(paint("dim", "  no upcoming bookings\n", colour))
                for b in r["upcoming_bookings"]:
                    print(paint("tool", f"  {b['booking_id']}  {b['resource_name']}  "
                                        f"{b['date']} {b['start']}-{b['end']}  "
                                        f"{b['amount']}", colour))
                print()
            continue

        reply = agent.send(text)
        show_events(reply, colour, a.raw)
        print(paint("bot", f"bot > {reply.text}", colour))
        if reply.stop_reason == "awaiting_confirmation":
            print(paint("hold", "       (reply yes or no)", colour))
        print(paint("dim", f"       [stop={reply.stop_reason} "
                           f"iterations={reply.iterations}]\n", colour))


if __name__ == "__main__":
    raise SystemExit(main())
