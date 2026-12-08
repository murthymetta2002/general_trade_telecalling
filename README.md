# general_trade_telecalling

An AI voice agent that calls General Trade retailers, recommends what to restock from their purchase history and their distributor's stock, and captures a validated, confirmed order as a structured OMS record. Built for the Marico AI-Powered General Trade Telecalling build challenge.

All data in `data/` is synthetic and illustrative. No real calls are placed: outbound calling is simulated in the browser.

- Plan and architecture: [docs/PLAN.md](docs/PLAN.md)
- Requirements traceability (every FR/NFR → design → issue → test): [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)
- Data-quality report (generated): [docs/data_quality.md](docs/data_quality.md)
- Architecture (components, diagram, why and fallback for each): [docs/architecture.md](docs/architecture.md)
- Scaling to 5 lakh outlets a day (capacity, cost per call and order, rollout): [docs/scale.md](docs/scale.md)
- Business impact (six dimensions, data vs assumptions, pilot KPIs): [docs/impact.md](docs/impact.md)
- Roadmap from prototype to production (phases, dependencies, risks): [docs/roadmap.md](docs/roadmap.md)
- Evaluation report (scenario results, metrics, how to reproduce): [docs/eval_report.md](docs/eval_report.md)
- Business logic (when to call, what, how much, cross-sell, escalation, with worked examples): [docs/business_logic.md](docs/business_logic.md)
- Decision log (choices, reasoning, trade-offs, rejected alternatives): [docs/DECISIONS.md](docs/DECISIONS.md)
- Work tracking: GitHub issues. Epics are parent issues with user stories as sub-issues.

## Quick start
```bash
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"
cp .env.example .env            # add GEMINI_API_KEY (LLM) and SARVAM_API_KEY (voice)
python -m gtt.data.load         # workbook -> SQLite (gtt.db)
python -m gtt.data.quality      # regenerate docs/data_quality.md

python -m gtt.brain.planner                      # today's call list (business date 2026-11-20)
python -m gtt.presets                            # pre-check the six surprise-scenario demo presets
python -m gtt.transcripts --list                 # recent calls; pass a call_id for its transcript
python -m gtt.chat --retailer R003               # text call; goes through the dialler checks
python -m gtt.chat --retailer R080 --no-answer   # simulate no answer -> retry in another window
python -m gtt.chat --retailer R003 --at 10:15 --override "asked for a morning call"

uvicorn gtt.api:app --reload    # console at http://127.0.0.1:8000/console ; API docs at /docs

pytest                          # offline tests (no API keys needed)
pytest -m live                  # scenario suite against the real LLM (needs GEMINI_API_KEY)
python -m gtt.eval.run --scenario CS01 --mode persona
python -m gtt.eval.metrics                       # metrics section of docs/eval_report.md from call logs
```

![Ops console](docs/img/console.png)

## Status
3-day sprint (Dec 9–11, 2026). Planning complete; Day 1 builds the text agent end-to-end.
