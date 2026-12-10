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

## Two modes: works with or without API keys
- **No key needed.** With no `GEMINI_API_KEY`, the agent runs in **rule-based mode** (D-30). A deterministic engine in `gtt/agent/rules/` handles the full sales call: identity, stock, recommendations, ordering, clarifications, cross-sell, read-back, confirmation, callbacks, complaints, objections and product questions, in all 10 dataset languages. The business rules are the same guarded tools as LLM mode, and all 31 scenario cards pass.
- **With a key**, `GTT_LLM_PROVIDER=auto` (the default) switches to **DeepSeek V4.1 Flash on OpenCode Zen** (`OPENCODE_API_KEY` in `.env`, D-39) for natural conversation. Set `GTT_LLM_PROVIDER=rules` to force rule mode.

## Quick start
```bash
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"
cp .env.example .env            # optional: GEMINI_API_KEY (LLM) and SARVAM_API_KEY (voice); no key = rule mode
python -m gtt.data.load         # workbook -> SQLite (gtt.db)
python -m gtt.data.quality      # regenerate docs/data_quality.md

python -m gtt.brain.planner                      # today's call list (business date 2026-11-20)
python -m gtt.presets                            # pre-check the six surprise-scenario demo presets
python -m gtt.transcripts --list                 # recent calls; pass a call_id for its transcript
python -m gtt.chat --retailer R003               # text call; goes through the dialler checks
python -m gtt.chat --retailer R080 --no-answer   # simulate no answer -> retry in another window
python -m gtt.chat --retailer R003 --at 10:15 --override "asked for a morning call"

uvicorn gtt.api:app --reload    # console at http://127.0.0.1:8000/console ; API docs at /docs

pytest                          # offline tests (no API keys needed), incl. every scenario in rule mode
python -m gtt.eval.run --scenario all --provider rules --report   # 31 cards, no key; updates docs/eval_report.md
python -m gtt.eval.sweep --report                # one ordering call per language, no key
pytest -m live                  # scenario suite against the real LLM (needs GEMINI_API_KEY)
python -m gtt.eval.run --scenario CS01 --mode persona
python -m gtt.eval.metrics                       # metrics section of docs/eval_report.md from call logs
```

## Voice
Tick **voice** in the console, then dial: the agent speaks first and listens, and you can interrupt it (barge-in).
- **With `SARVAM_API_KEY`:** Sarvam STT (`saaras:v3`) and TTS (`bulbul:v3`) in all 10 dataset languages. Assamese is spoken with the Bengali voice until Sarvam grants `as-IN` access (D-46). Per-turn latency is shown under the reply box and logged.
- **Without a key:** the browser's own speech recognition and voices (Chrome or Edge), using the same agent.
- `python -m gtt.voice --spike` re-checks language coverage ([docs/language_coverage.md](docs/language_coverage.md)). `python -m gtt.voice --bench` measures 10 voice calls end to end ([docs/latency.md](docs/latency.md)).
- `GTT_FAULT=stt`, `tts` or `llm` injects failures (D-47). Demo script and fallback plan: [docs/DEMO.md](docs/DEMO.md).

## Hosted demo (rule-based, no keys)
`render.yaml` deploys the console as a Render web service (D-33): Render dashboard → **New → Blueprint** → this repository.
- The host runs the rule-based agent (`GTT_LLM_PROVIDER=rules`) and holds no API keys.
- Opening the URL redirects to `/console`; `/health` reports the agent mode.
- The free tier sleeps when idle, so the first request takes 30–60 s.
- Data resets on every restart.

![Ops console](docs/img/console.png)

## Status
3-day sprint (Dec 9–11, 2026). Planning complete; Day 1 builds the text agent end-to-end.
