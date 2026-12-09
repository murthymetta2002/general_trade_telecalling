"""Text-mode call with the agent (#24).

  python -m gtt.chat --retailer R003            # the agent calls R003 and speaks first
  python -m gtt.chat --contact TEST-0003        # dial by synthetic contact id
  python -m gtt.chat --retailer R003 --at 10:15 --override "retailer asked for a morning call"
  python -m gtt.chat --retailer R080 --no-answer  # simulate an unanswered call (schedules a retry)
Every call goes through the dialler (gtt/dialler.py): DNC, calling window and attempt limits are enforced.
Type the retailer's replies. Ctrl+C or an empty line twice ends the call.
"""
from __future__ import annotations

import argparse
import json
import sys

from gtt.agent.llm import LLMError, get_provider
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.data.load import connect
from gtt.data.repo import NotFound, Repo
from gtt.dialler import Dialler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--retailer")
    g.add_argument("--contact")
    ap.add_argument("--at", help="simulated clock time HH:MM for the calling-window check "
                                 "(default: start of the retailer's preferred window)")
    ap.add_argument("--override", metavar="REASON", help="dial outside the window / past the attempt limit (logged)")
    ap.add_argument("--no-answer", action="store_true", help="simulate an unanswered call")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    repo = Repo(conn=conn)
    try:
        contact = a.contact or repo.get_retailer(a.retailer).synthetic_contact_id
    except NotFound as e:
        sys.exit(str(e))
    at = a.at
    if at is None:
        try:
            at = repo.get_preferences(repo.get_retailer_by_contact(contact).retailer_id).preferred_calling_window[:5]
        except NotFound:
            at = "00:00"
    res = Dialler(conn).dial(contact, at, override_reason=a.override,
                             simulate="no_answer" if a.no_answer else "answer")
    print(f"[dial {res.dial_id} {contact} at {at}: {res.status} {res.code}] {res.message}")
    if not res.connected:
        sys.exit(0 if res.status == "NO_ANSWER" else 2)
    rid = res.retailer_id
    try:
        provider = get_provider()
    except LLMError as e:
        sys.exit(str(e))
    session = CallSession(rid)
    agent = Agent(session, provider)
    print(f"[call {session.call_id} -> {session.retailer.retailer_name} ({session.language})]\n")
    print("AGENT:", agent.start())
    empty = 0
    try:
        while not session.ended:
            text = input("YOU:   ").strip()
            if not text:
                empty += 1
                if empty >= 2:
                    break
                continue
            empty = 0
            print("AGENT:", agent.respond(text))
    except (KeyboardInterrupt, EOFError):
        pass
    if not session.ended:
        from gtt.agent.tools import end_call
        end_call(session, "HUNG_UP")
    print(f"\n[outcome: {session.outcome}]")
    if session.order:
        print(json.dumps(session.order.model_dump(exclude={"audit"}), indent=2, ensure_ascii=False))
    print(f"[usage: {session.usage}]")


if __name__ == "__main__":
    main()
