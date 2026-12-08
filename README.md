# general_trade_telecalling

An AI voice agent that calls General Trade retailers, recommends what to restock from their purchase history and their distributor's stock, and captures a validated, confirmed order as a structured OMS record. Built for the Marico AI-Powered General Trade Telecalling build challenge.

All data in `data/` is synthetic and illustrative. No real calls are placed: outbound calling is simulated in the browser.

- Plan and architecture: [docs/PLAN.md](docs/PLAN.md)
- Requirements traceability (every FR/NFR → design → issue → test): [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)
- Data-quality report (generated): [docs/data_quality.md](docs/data_quality.md)
- Business logic (when to call, what, how much, cross-sell, escalation, with worked examples): [docs/business_logic.md](docs/business_logic.md)
- Decision log (choices, reasoning, trade-offs, rejected alternatives): [docs/DECISIONS.md](docs/DECISIONS.md)
- Work tracking: GitHub issues. Epics are parent issues with user stories as sub-issues.

## Status
3-day sprint (Dec 9–11, 2026). Planning complete; Day 1 builds the text agent end-to-end.
