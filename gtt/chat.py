"""Text-mode call with the agent (#24).

  python -m gtt.chat --retailer R003            # the agent calls R003 and speaks first
  python -m gtt.chat --contact TEST-0003        # dial by synthetic contact id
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
from gtt.data.repo import Repo


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--retailer")
    g.add_argument("--contact")
    ap.add_argument("--allow-dnc", action="store_true", help="testing only")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    repo = Repo(conn=connect())
    rid = a.retailer or repo.get_retailer_by_contact(a.contact).retailer_id
    if repo.get_preferences(rid).do_not_call and not a.allow_dnc:
        sys.exit(f"{rid} is on the do-not-call list; not dialling.")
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
