# Decision Log

Every significant decision in this project goes here: what we chose, why, what it costs us, and what we rejected. Newest decisions are added at the bottom. A decision is never deleted; if it changes, mark it **Superseded by D-xx** and add a new entry.

**Status values:** Accepted · Superseded · Proposed (not yet confirmed)

## Constraints (the fixed boundaries every decision works within)

| # | Constraint | Source |
|---|---|---|
| C1 | **3-day sprint** (Dec 9–11, 2026), one developer | User |
| C2 | Real outbound calling must be **simulated** or consent-based; contact details are synthetic | Brief, Part F |
| C3 | Never accept or recommend a quantity above `Available_Stock_Units`, checked at the retailer's **mapped** distributor | Brief Part C / README |
| C4 | Order value uses `Distributor_Billing_Price_INR`; MRP is reference only | Brief Part C / README |
| C5 | Explicit retailer confirmation before an order is created | Brief §3 / README |
| C6 | 10 languages in the data, including Assamese and Odia | Dataset |
| C7 | Scoring: working prototype 25%, conversation 20%, business logic 20%, architecture 15%, exceptions 10%, commercial 10%. "A visually impressive interface should not compensate for a non-functional agent." | Brief §7 |
| C8 | 3 surprise scenarios are tested live, without preparation | Brief Part E |
| C9 | Available keys: **Sarvam** (STT/TTS) and **Google AI Studio free tier** (LLM). No paid LLM budget assumed | User |
| C10 | Development machine: Windows 11, Python 3.13 | Environment |

---

## D-01 · Track work as GitHub epics, sub-issue stories and a Projects board
**Status:** Accepted · 2026-12-08

- **Decision:** 8 epics as parent issues, 40 user stories as sub-issues with acceptance criteria, linked dataset scenarios (CSxx), native "blocked by" links, milestones by sprint day, and a Projects board with Priority, Size and Sprint day fields.
- **Why:** It gives a clear order of work under time pressure and shows evaluators how the work was run. Linking each story to CSxx scenarios makes "done" testable.
- **Trade-offs:** Setting it up and keeping it current costs time in a 3-day sprint. Some stories will be closed in groups rather than one PR each.
- **Rejected:** A plain to-do list in the README (no dependencies, no visible progress). Jira or Linear (another tool, and evaluators may not have access).

## D-02 · "The LLM talks, code decides": business rules live in tools, not prompts
**Status:** Accepted · 2026-12-08

- **Decision:** The LLM only understands the retailer and writes replies. It changes state only by calling tools. Stock caps, pricing, read-back plus explicit yes, do-not-call, no discounts and identity gating are enforced in Python.
- **Why:** Prompts are probabilistic, and a single slip (an order above stock, a promised discount) fails a scenario. Code guards hold every time, are unit-testable, and make the business logic explainable (C3, C4, C5, C7).
- **Trade-offs:** More code and tool schemas to build. The agent is slightly less flexible because it cannot improvise outside its tools. Tool calls add some latency.
- **Rejected:** A single big prompt with all rules and data pasted in (simplest, but unreliable and hard to defend in a demo). A fully scripted decision-tree IVR (reliable, but the brief explicitly asks for something better than an IVR).

## D-03 · Build text mode first, then add voice on the same orchestrator
**Status:** Accepted · 2026-12-08

- **Decision:** Day 1 delivers a working text CLI agent. Voice (Day 2) wraps the same orchestrator, tools and services.
- **Why:** Text is fast to debug and easy to test automatically. It also gives a fallback if voice APIs fail during the live demo. The working prototype is the largest weight (25%).
- **Trade-offs:** Voice-specific problems (latency, misheard numbers) surface only on Day 2, leaving less time to fix them.
- **Rejected:** Voice-first using a hosted voice-agent platform (Vapi, Retell, Bolna). It would be faster to a first demo, but business logic would sit in a vendor's config, Indic language control would be weaker, and it would be harder to test.

## D-04 · Voice framework: Pipecat with browser WebRTC, calls simulated
**Status:** Accepted · 2026-12-08

- **Decision:** Pipecat (open-source Python) with its small WebRTC browser transport, Silero VAD and barge-in. The "outbound call" is simulated in the browser.
- **Why:** Satisfies C2 without telephony setup. It is in Python like the rest of the stack, so there's no second language. It has built-in streaming, interruption handling and service integrations, including Sarvam.
- **Trade-offs:** Not a real phone line, so it can't show PSTN quality or call-connect behaviour. We depend on the framework's maturity.
- **Rejected:** LiveKit Agents (good, but needs a LiveKit server or cloud; kept as fallback). Twilio or Exotel telephony from day one (consent, number setup and cost; moved to stretch, #37). Hand-rolled WebSocket audio (too much plumbing for 3 days).

## D-05 · Speech-to-text and text-to-speech: Sarvam (Saarika STT, Bulbul TTS)
**Status:** Accepted, model detail superseded by D-19 · 2026-12-08

- **Decision:** Sarvam for both directions, with voice and language set per retailer and switched mid-call.
- **Why:** Built for Indian languages and code-mixed Hinglish speech, which a kirana retailer uses (C6). The user already has a key (C9).
- **Trade-offs:** A single vendor for audio. Assamese coverage is unverified and may need a fallback. Latency depends on Sarvam's servers.
- **Rejected:** Whisper or Deepgram (weaker on Indic code-mix; Whisper self-hosted is slow on a laptop). Google Cloud STT/TTS (wide coverage, kept as fallback for Assamese, but needs billing setup).

## D-06 · LLM: Google Gemini via the AI Studio free-tier key, behind a provider interface
**Status:** Accepted · 2026-12-08 · *Supersedes the initial plan of Claude Sonnet 5.5*

- **Decision:** Gemini through the `google-genai` SDK, using function calling and streaming. A Flash-class model, chosen on Day 1 by testing tool-calling reliability and latency. All model calls go through one provider interface.
- **Why:** The key is available now at no cost (C9). Flash-class models have low latency, which matters for voice. The interface keeps us free to switch.
- **Trade-offs:** Free-tier rate limits (per minute and per day) constrain the automated test suite, so we throttle, retry and run fewer repeats. Free-tier data may be used by Google, which is acceptable only because all data is synthetic. Tool-calling quality must be checked on Day 1.
- **Rejected:** Claude Sonnet 5.5 (the original choice; no key available). Sarvam's chat model (one vendor, but its tool-calling reliability is unknown; kept as fallback). A local open model (too slow on a laptop for voice).

## D-07 · Backend: Python + FastAPI + SQLite loaded from the workbook
**Status:** Accepted · 2026-12-08

- **Decision:** A one-command loader turns `Marico_Synthetic_Data.xlsx` into SQLite. FastAPI serves the order API (`POST/GET /orders`), events and the console.
- **Why:** One language end to end. SQLite needs no setup and enforces keys. FastAPI gives a free OpenAPI page, which shows the order-system integration (deliverable B).
- **Trade-offs:** SQLite isn't for concurrent production load. The scale plan names Postgres/Redis instead.
- **Rejected:** Reading Excel directly with pandas on every request (no integrity checks, slow). Postgres now (setup cost with no benefit for the demo).

## D-08 · Minimal ops console, not a polished front end
**Status:** Accepted · 2026-12-08

- **Decision:** A single page served by FastAPI (vanilla JS or HTMX) showing the call queue, live transcript, cart, orders and events.
- **Why:** C7 says UI does not compensate for function. Evaluators need to see the logic (cart updating, order JSON) rather than visuals.
- **Trade-offs:** Looks plain next to competitors who invest in UI.
- **Rejected:** React/Vite single-page app (build tooling and a second stack in a 3-day sprint).

## D-09 · Orders held in a versioned cart state machine
**Status:** Accepted · 2026-12-08

- **Decision:** Cart with add, update, replace and remove. Every change bumps a version. Status moves DRAFT → READ_BACK(version) → CONFIRMED/CANCELLED. Any edit after a read-back returns to DRAFT and needs a new read-back.
- **Why:** Directly passes "quantity changed midway" (CS04 and a surprise scenario) and "summary correction" (CS17). Confirmation can be proven: the read-back version and the retailer's "yes" are stored.
- **Trade-offs:** More states to test. The agent must remember to call read-back before confirm; the tools enforce this.
- **Rejected:** Letting the LLM keep the order in conversation memory and output JSON at the end (it drifts after changes and can't be audited).

## D-10 · Ask, don't guess, on ambiguity
**Status:** Accepted · 2026-12-08

- **Decision:** Boxes or cartons (no conversion exists in the data), vague amounts ("a few more"), ambiguous products ("small bottle") and low-confidence speech recognition all trigger one short clarifying question. After 2 failed clarifications, the item is escalated or skipped.
- **Why:** The dataset's pass criteria demand it (CS07, CS11, CS12, CS18), and a wrong order costs more than an extra question.
- **Trade-offs:** Slightly longer calls. Over-asking could annoy the retailer, so it's limited to genuinely ambiguous cases.
- **Rejected:** Assuming a box size such as 12 or 24 pieces (the data doesn't support it and the scenario fails). Picking the most-bought pack size automatically.

## D-11 · Verify identity before revealing any purchase history
**Status:** Accepted · 2026-12-08

- **Decision:** The pre-call brief has two views. The public view has only the name and is used before identity is confirmed; the full view comes after `verify_identity` succeeds.
- **Why:** CS15 (wrong person answers) fails if history is disclosed. It's also basic privacy for a production system.
- **Trade-offs:** One extra turn at the start of each call.
- **Rejected:** Putting the full brief in the prompt from the start (one slip by the model leaks data).

## D-12 · Business logic is rule-based and explainable, not ML
**Status:** Accepted · 2026-12-08

- **Decision:** Formulas for when to call (due ratio × value × stock availability), what to recommend (replenishment need, in stock only), how much (monthly rate × purchase cycle, capped by stock), when to cross-sell (once, after the core order, not after a complaint or refusal) and when to escalate (a rule table).
- **Why:** Deliverable C asks us to *explain* these decisions. The data is a snapshot (one summary row per retailer × SKU), not a time series to train on. Rules are testable and tunable.
- **Trade-offs:** Less adaptive than learned models; weights are hand-picked.
- **Rejected:** Training a recommender or propensity model (not enough data; can't be explained in time). Letting the LLM decide what to recommend freely (not explainable, can suggest out-of-stock items).

## D-13 · Reference date = 2026-11-20 (inventory snapshot date)
**Status:** Accepted · 2026-12-08

- **Decision:** All "days since" and due calculations use 2026-11-20, not today's date.
- **Why:** `Days_Since_Last_Order` matches 2026-11-20 exactly for all 1,000 rows, and inventory is dated that day. Using today's date would make every retailer overdue.
- **Trade-offs:** The demo is set on a fixed "business date". This is stated in the docs.
- **Rejected:** Using the system date.

## D-14 · Treat data inconsistencies explicitly; don't demo with R001
**Status:** Accepted · 2026-12-08

- **Decision:** Publish a data-quality report (#10) with a handling decision for each finding. The demo uses a callable Hindi retailer instead of R001 Sharma Traders.
- **Why:** R001, the brief's own example, is Do-Not-Call and doesn't match the sample dialogue (never bought Parachute 500 ml; buys Saffola Gold 5 L, not 1 L). Part G explicitly tests working with imperfect data, so pointing this out is a strength.
- **Trade-offs:** The demo won't mirror the brief's script word for word.
- **Rejected:** Ignoring the DNC flag to match the script (breaks the rule). Editing the data to fit the script.

## D-15 · Evaluation judged from final state, with scripted and LLM-played retailers
**Status:** Accepted · 2026-12-08

- **Decision:** Each scenario passes or fails on the final order JSON and the events log (e.g. "final quantity = 15", "no line above stock"), not on transcript wording. Scripted retailers keep tests deterministic; LLM-played personas test natural variation.
- **Why:** Final state is objective and matches the dataset's pass criteria. Transcript-based judging is flaky.
- **Trade-offs:** Doesn't measure tone or naturalness, which is checked by reviewing a few golden transcripts by hand.
- **Rejected:** Manual testing only (can't repeat it in 3 days). An LLM judge as the main pass signal (costly under free-tier limits, and non-deterministic).

## D-16 · Scope cuts for the 3-day sprint
**Status:** Partly superseded by D-18 (10-language sweep back in scope) · 2026-12-08

- **Decision:** Real telephony (#37) moved to Post-hackathon. The full 10-language sweep (#41) became a stretch goal; 4 languages are covered by voice. Deliverable docs are written on Day 3 PM from the existing plan. A backup demo video is recorded at the end of Day 2. Checkpoint: if the text agent isn't working by the end of Day 1, Day 2 morning goes to fixing it.
- **Why:** C1 and C7: a working core agent beats breadth.
- **Trade-offs:** Weaker claims on telephony and full language coverage; these are covered in the roadmap instead.
- **Rejected:** Keeping the original 10-day scope.

## D-17 · Private repo; commit the synthetic workbook, not the brief
**Status:** Accepted · 2026-12-08

- **Decision:** `general_trade_telecalling` is private. The synthetic `.xlsx` is in `data/`. The brief PDF/DOCX is not committed. Keys go in `.env`, which git ignores.
- **Why:** The code needs the data. The brief is the company's document. Keys must never be committed.
- **Trade-offs:** Evaluators need access granted, or the repo made public at submission time.
- **Rejected:** A public repo from day one.

## D-18 · Requirements baseline: full traceability, no functional cuts
**Status:** Accepted · 2026-12-09

- **Decision:** Every functional requirement in the brief and 17 derived non-functional requirements are mapped to design, issues and a verification method in [REQUIREMENTS.md](REQUIREMENTS.md). The audit found 13 gaps; all were closed by adding acceptance criteria to 13 stories and creating #49 (product Q&A), #50 (objections), #51 (graceful degradation) and #52 (language-coverage spike). The 10-language sweep (#41) is back in scope.
- **Why:** The user asked for no compromise on requirements. Language adaptation and objection handling are explicitly in the brief's functional table, so they can't be stretch goals.
- **Trade-offs:** About 1.5 extra days of story points in a 3-day sprint. Absorbed by keeping the console minimal (D-08), writing docs from the plan (D-16) and cutting only non-requirements (real telephony).
- **Rejected:** Keeping #41 as a stretch goal; leaving objection handling implicit in the exception flows.

## D-19 · STT model: Sarvam Saaras with explicit language codes
**Status:** Accepted · 2026-12-09 · *Supersedes the Saarika detail in D-05*

- **Decision:** Use Sarvam's current STT model (Saaras), passing the language code from `Preferred_Language` and allowing auto-detect only for switches to English or Hindi. TTS stays Bulbul; the Assamese TTS fallback is decided in #52.
- **Why:** Sarvam's docs list Saarika v2.5 as legacy and Saaras as covering 23 languages including Assamese. Sarvam's changelog warns that short Assamese is often detected as Bengali.
- **Trade-offs:** Explicit codes make unexpected switches to a third language less smooth. That's acceptable: the brief's switching scenario is Hindi → English.
- **Rejected:** Pure auto-detect (misdetects Assamese); Saarika (legacy).

## D-20 · The LLM passes the retailer's words; code resolves products and quantities
**Status:** Accepted · 2026-12-09

- **Decision:** `add_item` takes the retailer's own words (product='Parachute 500 ml', quantity='pandrah'). A deterministic resolver (`gtt/orders/understand.py`) maps them to a SKU and quantity, or returns a clarification question. The LLM never picks a SKU ID or converts units on its own.
- **Why:** CS07, CS11, CS12 and CS18 require "don't guess". A tested resolver (45-case table) is predictable; LLM unit conversion isn't.
- **Trade-offs:** The alias tables must cover how retailers speak, including regional words. Phrasing they don't cover produces a clarifying question rather than an error, so the failure mode is safe.
- **Rejected:** Letting the LLM output SKU IDs directly (it can hallucinate a SKU or convert "box" silently).

## D-21 · Order confirmation must quote the retailer's last words, without negation
**Status:** Accepted · 2026-12-09

- **Decision:** `confirm_order(retailer_words)` succeeds only if the cart was read back at its current version, the quoted words appear in the retailer's last utterance, and that utterance has no negation word (nahi, no, mat, illa, nako, kaadu, ...).
- **Why:** C5 (explicit confirmation). It stops the LLM from confirming on its own initiative or on a "haan... nahi ruko" reply. It works across languages without a "yes" dictionary per language.
- **Trade-offs:** A retailer who says "no problem, confirm" is blocked because of "no" and gets asked again. That's the safe direction.
- **Rejected:** Trusting the LLM's judgement of "yes"; a per-language affirmative word list (incomplete for 10 languages).

## D-22 · Order IDs allocated optimistically with retry
**Status:** Accepted · 2026-12-09

- **Decision:** `ORD-<business date>-<n>` with n = count + 1, retried on a UNIQUE conflict.
- **Why:** The concurrent-session test (NFR-10) found two parallel calls producing the same ID. Retrying on the database's UNIQUE key is the smallest correct fix for SQLite.
- **Trade-offs:** IDs are sequential per database, not globally unique across distributors. At scale the OMS or a sequence service assigns IDs (#44).
- **Rejected:** Random UUID order IDs (harder for distributors to read out on the phone).

## D-23 · Default LLM model is a placeholder until the Day-1 spike
**Status:** Superseded by D-36 · 2026-12-09

- **Decision:** `GTT_LLM_MODEL` defaults to `gemini-2.5-flash` in `.env.example`. The real choice is made when the Gemini key is available, by running the scenario suite and measuring latency (#24 spike).
- **Why:** No key was available during the autonomous build session, so the Gemini adapter is exercised only through a scripted stand-in.
- **Trade-offs:** The adapter's live behaviour (function-call round trips, thought signatures) is unverified until the spike.

---

## D-24 · One dial gate for every call; DNC is absolute, the window can be overridden with a logged reason
**Status:** Accepted · 2026-12-09

- **Decision:** Every call (text CLI, API, and the voice session once #32 lands) starts with `Dialler.dial()` in `gtt/dialler.py`. In order, it:
  1. resolves `Synthetic_Contact_ID` to the retailer and refuses unknown IDs;
  2. re-checks do-not-call (dataset flag plus the runtime flag set during calls), with **no override**;
  3. checks the clock against the preferred window plus the window the planner assigned today (callback or retry window). Outside these, dialling needs a non-empty override reason;
  4. stops after `planner.max_attempts` unanswered attempts unless overridden;
  5. simulates the ring. A no-answer writes a `NO_ANSWER` event that the planner turns into a retry in the next window.

  Every attempt, refusals included, goes to a `dial_log` table, which `GET /dial/log` exposes.
- **Why:** NFR-07 requires DNC at planning *and* at dial time; a retailer can opt out between planning and dialling (CS17). FR-02 needs identification from the supplied data. Overrides exist because a retailer may ask to be called outside their usual window. A reason plus an audit row keeps this accountable.
- **Trade-offs:** Time is a simulated clock (`at`, HH:MM), not wall-clock time. Demos and tests stay deterministic, and the CLI defaults to the start of the retailer's window. A real deployment would pass the current local time. Windows are half-open (17:00 belongs to the 17:00–19:00 window). `POST /dial` returns 200 with `status: REFUSED` and a code rather than 4xx, so the console can show the message; only malformed input gets 422.
- **Rejected:** Letting the DNC check be overridden "for testing" (the old `--allow-dnc` CLI flag was removed; tests use non-DNC retailers). Checking the window only in the planner (a manual dial would bypass it). Logging overrides only in app logs (not queryable for audit).

---

## D-25 · Scale plan is a reproducible model; provision 2× computed peak; judge on cost per order
**Status:** Accepted · 2026-12-09

- **Decision:** All capacity and cost numbers in [scale.md](scale.md) come from `scripts/cost_model.py`, and a test fails if the doc drifts from the script. Capacity is provisioned at about 2× the computed peak (7,000 concurrent calls). The headline metric is **cost per confirmed order**, compared with a human telecaller baseline. At scale: model routing, prompt caching, and stock reserved at confirmation.
- **Why:** Vendor prices and behaviour (connect rate, call length, order rate) are uncertain. A script lets Marico replace each assumption with pilot measurements in one place. The evening window holds 40% of retailers, so peak capacity, not the daily average, sets the cost of the infrastructure.
- **Trade-offs:** Base case uses public list prices (STT ₹30/h, Bulbul v3 ₹30/10K, Gemini 2.5 Flash $0.30/$2.50 per M tokens, telephony ₹0.90/min estimate), which overstates cost at volume. At list prices, AI cost per call is close to a human's (₹13.6 vs ₹15.6); the case for scale rests on the levers (₹6.7 per call) and on elastic, consistent capacity, and the doc says so plainly.
- **Rejected:** A single headline "cost per call" without sensitivity (hides that order rate dominates). Sizing from the daily average (2,188 concurrent), which would fail every evening.

---

## D-26 · Doubtful quantities need the retailer to repeat them in a later, clearly heard turn
**Status:** Accepted · 2026-12-09

- **Decision:** `add_item` and `update_item` share one gate. A quantity is held back, and the agent must repeat it and ask, when any of these holds:
  - it is more than 5× the last order (spike);
  - the turn's STT confidence is below `asr.low_confidence_threshold` (0.6);
  - it is one of the teen/-ty pairs (13/30 … 19/90) and its partner fits the order history much better.

  The quantity is accepted only when the retailer gives it again in a **later** turn that was heard clearly. The `confirm_large_quantity` flag no longer bypasses this. In text mode, `[unclear]` in a turn simulates low confidence (0.3); the voice pipeline passes the real STT confidence to `Agent.respond(text, asr_confidence)`.
- **Why:** CS18 and the brief's "unclear speech" exception. Before this change, the model could "confirm" a spike by itself in the same turn (calling the tool twice, or setting the flag), and `update_item` skipped the spike check entirely, so "make it 150" went straight in. A misheard number is the most likely way a voice agent creates a wrong order.
- **Trade-offs:** One extra question when a retailer genuinely orders a lot or when audio is noisy. If the retailer changes the number instead of repeating it, the new number is checked afresh. The confusable-pair rule fires only when the history makes the partner clearly more likely, to avoid questioning normal orders.
- **Rejected:** Trusting the model to ask (prompt-only). Auto-correcting 50 → 15 from history (guessing; violates D-10). Asking about every number on every call (slow, annoying).

---

## D-27 · Console: in-memory live calls, one WebSocket pushing change-detected snapshots
**Status:** Accepted · 2026-12-09 · the per-tick full snapshot is superseded by D-34

- **Decision:** `gtt/console.py` keeps live calls in an in-process `CallManager`, one lock per call so turns never interleave. Every call starts through the dialler gate (D-24). One WebSocket (`/ws?call_id=`) rebuilds a snapshot every 250 ms (call list, selected call, events, orders) and sends it only when its hash changes. The page is a single static HTML file with vanilla JS. The operator types the retailer's side; an "unclear audio" tick sends `asr_confidence=0.3` (D-26).
- **Why:** Meets "cart reflects changes within 1 s" and "events appear as created" with no event bus: tool calls change session state in place, and the next 250 ms tick picks it up, including mid-turn changes. Minimal by design (D-08); voice (#32) will register its sessions in the same manager, so the same panels show voice calls.
- **Trade-offs:** Polling the DB every 250 ms per open tab is wasteful at scale but trivial for a demo with one or two tabs. Live calls are lost on server restart; orders and events are not, because they are in SQLite. No authentication: local demo only.
- **Rejected:** A front-end framework build (time, and the brief says UI polish doesn't matter). Server-sent events plus REST polling (two mechanisms instead of one). Pushing from inside tools (couples business code to the UI).

## D-28 · Metrics come from call logs alone; text-mode duration and speech cost are estimated and labelled
**Status:** Accepted · 2026-12-09

- **Decision:** `gtt/eval/metrics.py` computes every metric from the per-call JSONL logs. `order_placed` now logs its lines, events are logged with their type, and a final `usage` entry is written after the goodbye turn. The DB is read only for reference data such as typical order value. `python -m gtt.eval.run --scenario all --report` runs every card into `runs/<timestamp>/` and writes both the scenario table and the metrics into `docs/eval_report.md` between markers. Tool errors are split into **failures** (bugs or model misuse: INTERNAL_ERROR, BAD_ARGUMENTS, UNKNOWN_*) and **guardrail refusals** (everything else). In text mode, call duration is estimated (words ÷ 2.5 words/s + 0.6 s per turn + LLM latency) and STT/TTS cost is derived from it; voice calls log real audio seconds (`session.speech`), which take precedence. Costs use the `scripts/cost_model.py` prices.
- **Why:** Eval runs use throwaway DBs (clean data per scenario), so a DB-based report would see nothing. One code path measures scripted, persona, console and voice calls. Separating failures from refusals stops "the agent asked about boxes" being counted as an error. NFR-12 (≤ 3 min) and NFR-13 (cost per call and per order) need numbers before voice exists, so the estimate is used and labelled as such in the report.
- **Trade-offs:** Text-mode duration is a model of speech, not a measurement; it will be replaced by audio seconds once voice runs. The report shows *pending* until live runs exist, never placeholder numbers.
- **Rejected:** Hand-filled metrics tables (drift, and invites optimism). Copying each eval DB into a shared one (more moving parts than logging two extra fields).

## D-29 · Review fixes: a yes only counts after the read-back is heard, and failures never lose or flip an order
**Status:** Accepted · 2026-12-09

- **Decision:** (1) `confirm_order` needs a retailer turn *after* the one in which `read_back_order` ran (`s.read_back_turn`), and the quoted words must contain an affirmative token and no negation; matching keeps Indic combining marks so "नहीं" is seen. (2) A failed `orders.place` reopens the cart to READ_BACK and returns a retryable `ORDER_SAVE_FAILED`. (3) `_degrade` leaves a placed order as ORDER_PLACED (no TECH_FAILURE, no callback). (4) `bought_before` is only returned once identity is verified. (5) Product context is inherited only by segments that name no product ("20", "200 ml ke 10"); "Colgate 2" is PRODUCT_NOT_FOUND. (6) A connected dial closes the retailer's open callbacks; a DNC event cancels them. (7) A callback time no window covers gets an exact window of +/- `callback_tolerance_min` (30) so the dialler honours it. (8) Console snapshots copy live lists and retry; the WebSocket logs snapshot failures instead of exiting. (9) `--report` labels runs without raising for relative or outside paths.
- **Why:** Found in the PR #54 review. (1) keeps C5/CS17 true even if the model calls read_back and confirm in one turn; (2)-(3) stop silent order loss and a false failure for a retailer who already ordered.
- **Trade-offs:** The affirmative list is a closed word list across languages; an unlisted "yes" gets one extra ask, which is safer than a wrong order. Same-turn read-back plus confirm is now refused even when the retailer really did say yes before.
- **Rejected:** Persisting before confirming (needs a second state in the order store). Locking the call for console snapshots (would stall the live view for a whole LLM turn).

## D-30 · Rule-based mode: every functional requirement works with no API key; the LLM is an upgrade
**Status:** Accepted · 2026-12-09

- **Decision:** Add a deterministic, rule-based conversation engine (`gtt/agent/rules/`), with these parts and settings:
  - **`RuleBasedProvider`:** implements the existing `LLMProvider` interface, so the Agent, the guarded tools, logging, metrics, the console, the CLI, the eval harness and the voice pipeline need no changes. It has three parts: a keyword and pattern NLU (`nlu.py`), a state-machine dialogue manager whose turns are generators that yield tool calls (`manager.py`), and one template set per language for 11 languages (`nlg.py`).
  - **Provider selection:** `GTT_LLM_PROVIDER=auto` is now the default. It uses Gemini when `GEMINI_API_KEY` is set and rules otherwise; `rules` or `gemini` forces one.
  - **Per-call state:** each call gets its own provider instance (`for_session`), so a shared provider object never mixes up calls.
  - **Report sections:** rule-mode eval results go in their own report sections (`scenarios-rules`, `metrics-rules`, `sweep-rules`), so LLM results can sit beside them later.
  - **Safety rule in the engine:** an order is confirmed only when the agent's last question was the read-back (or "shall I confirm?"). A "haan" to any other question (stock cap, which size, alternative) never confirms; the order is read back again first.
  - **Language mirroring:** an explicit request ("English mein", "let's talk in Tamil"), a change of script, or two plain-English turns with no Hindi/Indic words switch the language.
- **Why:** The user asked for the complete functional requirements in rule mode before LLM work (2026-12-09). No key is set on the dev machine, so the agent, eval and demo were blocked. A deterministic agent is also:
  - a reliable demo fallback when the free tier returns 429s (NFR-05, NFR-17);
  - a regression oracle for the tool layer.

  Keeping the business rules in the tools (D-02) is what makes this cheap: the rule engine only decides *which tool to call and what to say*. Stock caps, pricing, read-back with a later yes, identity gating and DNC are enforced exactly as in LLM mode. Result: 31/31 scenario cards and an 11-language sweep pass with no key, in CI on 3 OSes.
- **Trade-offs:**
  - **Understanding:** it understands only phrasings in its lexicons. Unusual wording gets "sorry, I didn't get that", and after 3 misses the agent books a callback instead of looping.
  - **Fixed wording:** the replies are template-fixed rather than natural.
  - **Translation quality:** the non-Hindi templates and lexicons are romanised and machine-written, so they need a native-speaker review (follow-up).
  - **Spoken numbers:** in the 8 other languages, only digits and English/Hindi number words are understood, not each language's own number words. Indic STT normally emits digits.
  - **Coverage:** the 31 cards are scripted, so they test the phrasings in the cards. The NLU table test (90+ utterances) and the sweep widen that, but an LLM still generalises better.
- **Rejected:**
  - A separate rule-based Agent class (it would duplicate the orchestrator, logging and degradation paths).
  - An intent-classifier model such as a small local transformer (a new dependency, a model download, and not deterministic across platforms).
  - Making rules the default even when a key exists (the brief asks for something better than an IVR; the LLM stays the primary experience).
  - Letting rule mode bypass the tools for speed (it would create a second place where business rules live).

## D-31 · Rule NLU errs toward asking again: opt-outs, rejections and complaints need explicit evidence
**Status:** Accepted · 2026-12-09

- **Decision:** These changes come from the PR #62 review.
  1. **Do-not-call** needs an explicit phrase ("don't call me again") or a negation that governs the call itself ("dobara call **mat** karna"). A "no" next to a time, a date, or a busy/later cue is a callback request.
  2. **Confirming an order** needs a standalone yes. A negated positive ("sahi **nahi** hai", "theek hai, lekin galat hai") or any mixed yes/no never confirms; the agent asks again or asks what to change.
  3. **English "no"/"not"** count only at the start of a clause ("No, that's all"). "No problem", "not bad" and "not at all" are not refusals.
  4. **Complaints** are logged only when the retailer describes a past problem (a past-tense cue and no order verb in that clause). "Send Nihar instead of Parachute" is an order.
  5. **At the greeting**, busy, callback, a request for a person, or "not now" go to the callback flow before identity is decided; only a bare "no" or "wrong number" means wrong person.
  6. **Devanagari "दो"** is the verb "give" only after a verb stem or before ना/जी; otherwise it is the number two.
  7. **`.env.example`** never puts a comment on a value line, because python-dotenv reads it as the value. A bogus key would silently switch `auto` to Gemini.
  8. **Eval and sweep** runs use self-deleting temp directories and close their DB connections.
- **Why:**
  - Each original behaviour turned an ordinary call into an irreversible or wrong outcome. A callback request became a permanent opt-out; a rejection became a placed order; an instruction became an escalated complaint; a busy owner was logged as a wrong number.
  - Asking one more question costs a few seconds. These mistakes cost the retailer relationship (C5, CS16, CS17).
- **Trade-offs:**
  - Some genuine yeses phrased with a negation ("haan, kuch nahi badalna") get one extra confirmation question.
  - A complaint said in the present tense with no past cue is not logged by the rules; the retailer has to say it again or ask for a person.
- **Rejected:**
  - Keeping first-word polarity for confirmation: Hindi puts the negation after the word it negates, so this fails for exactly the phrases that matter.
  - A confidence score across intents: harder to explain and test than explicit evidence rules.

## D-32 · Browser tests for the console: Playwright (Python), headless Chromium, rule-based agent, ubuntu-only in CI
**Status:** Accepted · 2026-12-10 (built in #63: `tests/test_browser.py`, CI job `browser`)

- **Decision:** End-to-end tests of `/console` use Playwright for Python with headless Chromium.
  - **Setup:** a pytest fixture starts uvicorn on a throwaway database copy, and the tests run against the rule-based agent (D-30), so every flow is deterministic and needs no key.
  - **Gating:** the tests are marked `browser`, so plain `pytest` still passes on machines without a browser.
  - **CI:** they run in one CI job on ubuntu, with failure screenshots uploaded as artifacts.
- **Why:** The console's server side is tested, but nothing proves the page works for the operator on demo day: download button, preset buttons, live panels, layout at laptop resolution (FR-27, NFR-16).
  - Playwright is Python, like the rest of the stack, so it needs no Node test toolchain.
  - It auto-waits for elements, which suits a page that updates over a WebSocket.
  - It captures downloads and console errors natively.
- **Trade-offs:**
  - The Chromium download (~150 MB) adds about 1 minute to that CI job.
  - Only one OS and one browser are covered, because the page has no OS-specific code.
  - Selector-based tests break when the markup changes.
- **Rejected:**
  - Selenium (needs a separate driver and more flaky waits).
  - Cypress or Playwright for Node (a second language and toolchain for one page).
  - Screenshot-diff visual testing (brittle for a page whose content changes on every run).
  - Running on all three OSes (macOS minutes cost 10× on a private repo, for no extra coverage).
- **Addendum (PR #73 review):** browser tests are **deselected by default** (`-m 'not live and not browser'`), so plain `pytest` never starts Chromium or uvicorn; `pytest -m browser` runs them. In CI `GTT_REQUIRE_BROWSER=1` turns a missing Playwright or Chromium into a failure rather than a skip, and the job checks that at least 10 browser tests passed. Each test gets a fresh database copy and call manager. The failure-screenshot hook lives in `tests/conftest.py`, the only place pytest loads hooks from. The 1 s cart budget is timed in the page (`performance.now()` from the `/say` response to a MutationObserver seeing the cart change), so runner speed and Playwright polling don't count. CI requires every *collected* browser test to pass, rather than a fixed count.

## D-33 · Host the rule-based demo on Render (one long-running web service), not Vercel
**Status:** Accepted · 2026-12-09

- **Decision:** `render.yaml` defines one free Render web service with these settings:
  - **Build:** `pip install -e .`, editable, because `gtt/config.py` locates `data/`, `config/` and `schemas/` relative to the source checkout.
  - **Start:** `python -m gtt.data.load`, then `uvicorn` on `$PORT`.
  - **Health check:** `/health`.
  - **Agent mode:** `GTT_LLM_PROVIDER=rules`, and no API keys are set on the host.
  - **Landing page:** `/` redirects to `/console`.
- **Why:** The user asked to host the app to check the rule-based agent before any work that calls external APIs (2026-12-09). The console needs three things a long-running server provides and Vercel's Python functions don't:
  - a WebSocket for its live panels;
  - live calls held in one process's memory (`CallManager`);
  - a writable SQLite file.

  Render runs the app unchanged.
- **Trade-offs:**
  - **Wake-up delay:** the free tier sleeps after 15 minutes idle, so the first request takes about 30–60 seconds.
  - **Ephemeral disk:** orders, events and live calls disappear on each restart or deploy, which suits a demo with synthetic data. The database is rebuilt from the tracked workbook every time.
  - **Public access:** the URL is public and the API has no authentication. That is acceptable only because the data is synthetic and no keys are present.
- **Rejected:**
  - Vercel, which would need a polling console, a hosted database and serialised call state: about half a day of work and new failure modes.
  - Hugging Face Spaces (a Docker build, slower to iterate).
  - Deploying the LLM mode publicly (it would spend the free-tier key's quota for anyone who visits).

## D-34 · Console feed: stop on disconnect, and build snapshots only when a cheap signature changes
**Status:** Accepted · 2026-12-10 (supersedes D-27's "full snapshot every 250 ms")

- **Decision:** Each WebSocket feed now does three things:
  - It runs a reader task, so a closed tab ends its loop immediately.
  - Every 250 ms it computes a cheap signature: event count, latest event and open-event count; order count; and per call its cart version and status, transcript length, busy, ended, identity and language.
  - It builds and sends the full snapshot only when that signature changes.

  `ACTIVE_FEEDS` counts the open feeds so a test can prove none leak. The page also gets an inline favicon, so it logs no 404.
- **Why:** The first end-to-end test on the Render host (D-33) found the console unusable:
  - a call-state read took 5 s and a dial took 3 s;
  - the WebSocket died on a keep-alive timeout;
  - the reply box stayed disabled for more than 30 s.

  **Cause:** the server never read from the socket, so it only noticed a closed tab when it next sent. With nothing changing, every closed tab left a loop building a full snapshot 4 times a second, forever. On the free tier's ~0.1 CPU, a handful of those starved the server. D-27 had accepted "polling every 250 ms per tab" as fine for a demo; it is, but only for live tabs and cheap checks.
- **Trade-offs:**
  - **Missed changes:** a change the signature doesn't cover would not be pushed until something else changes. The signature covers every field the page renders from (calls, cart, transcript, events, orders), and a test checks pushes for add, update, remove and events.
  - **Short busy flicker:** the "busy" flag can flip and flip back within one tick, so the "agent thinking…" tag may not show for very fast rule-mode turns. The reply box is still re-enabled by the request's own completion.
- **Rejected:**
  - A paid instance (it hides the leak instead of fixing it).
  - An event bus or pushing directly from the tools (couples the agent to the UI; D-27 rejected it too).
  - A longer push interval (slower updates; it doesn't stop the leak).

## D-35 · A SQLite connection belongs to one thread of work: the console renders with its own connection
**Status:** Accepted · 2026-12-10

- **Decision:**
  - `LiveCall.state()`, which the WebSocket feed and `GET /calls/{id}` call from their own threads, opens a short-lived connection to the call's database for the retailer brief and cart pricing. It never touches `session.conn`.
  - `tools.cart_view(repo, cart)` prices a *copy* of the cart lines through any repository.
  - General rule: a session's connection, repository and store are used by **one thread at a time, serialised by the call's lock**. FastAPI runs each `/say` on whichever pool thread is free, so it is not one fixed thread. Any other path (the WebSocket feed, `GET /calls/{id}`, a future endpoint) must not touch `session.conn`, `session.repo` or `session.store`. It opens its own connection to `session.db_path`, which the session pins at creation so a later change of `config.DB_PATH` can't redirect it.
  - A locked database ("database is locked" while the agent commits) is retried briefly. If it stays locked, the last good snapshot is served rather than failing the feed or the request.
  - `Cart.snapshot()` returns status, version and lines from one moment, so the view never shows old lines under a new version.
- **Why:**
  - The hosted demo's browser test (D-33) saw a call end with the agent's technical-failure apology. Cause: `NotFound: Retailer 'R003' not found`, for a retailer that had answered two turns earlier.
  - The feed rendered the call on the agent's connection while the agent was mid-turn. Interleaved queries on one SQLite connection returned other queries' rows, or none.
  - The bug reproduced locally in 15 of 15 calls with two pollers running; 0 of 15 after the fix.
  - It existed since the console was built (#39). The fast laptop and the API-level tests never overlapped a snapshot with a turn closely enough to see it.
- **Trade-offs:**
  - One extra connection per rendered snapshot; an open/close costs well under a millisecond with SQLite.
  - The regression test checks the invariant directly: the session's connection, repo and store are replaced by objects that fail on any use. It doesn't try to provoke the race, which was slow and could pass by luck on a fast machine.
  - The view may show the state a few milliseconds behind the agent, which the next push corrects.
- **Rejected:**
  - Holding the call's lock while rendering: it would freeze the live view for a whole agent turn, which can be seconds with an LLM.
  - Making the session connection thread-safe with a lock around every query: it touches every tool and the repository for no gain.

## D-36 · Gemini on a new free-tier key: gemini-3.1-flash-lite by default, throttled, with real retries
**Status:** Model choice superseded by D-39; the limiter, retries and prompt fix still apply · 2026-12-10

- **Decision:**
  - **Default model:** `GTT_LLM_MODEL` defaults to `gemini-3.1-flash-lite`.
  - **Rate limiter:** `GTT_LLM_RPM` (off by default) spaces requests for free-tier keys.
  - **Rate-limit waits:** on a 429, the provider waits as long as Google asks ("retry in N s"), up to `GTT_LLM_MAX_RETRY_WAIT`. That is 8 s by default, so a live call degrades instead of sitting silent; eval runs set it high.
  - **Network blips:** DNS failures, reset connections and timeouts are retried. 400/401/403/404 are not.
  - **Prompt** (`PROMPT_VERSION` 2026-12-10.1): the read-back is the confirmation question, so the agent never asks "shall I confirm?" first, and "dhanyavaad" is not a yes.
- **Why:** The spike with the user's AI Studio key (2026-12-10) found:
  - **D-23's model is gone:** `gemini-2.5-flash` and `-flash-lite` return 404 "no longer available to new users". The key is valid and lists the 3.x models.
  - **Speed:** `gemini-3.1-flash-lite` answered in about 1 s and drives the tools correctly. CS01 completed end to end in Hindi: verify, stock, history-based suggestion, add, read-back, the retailer's yes, confirm, close.
  - **Daily quota:** `gemini-3.5-flash` hit its free daily quota after a few minutes of testing.
  - **Per-minute limit:** the free tier allows 5 requests per minute. With 2–3 requests per call turn, a turn takes 20–45 s when throttled.
  - **Unretried blip:** a DNS failure ended a good call, because network errors weren't retryable.
- **Trade-offs:**
  - **Flaky pass rate:** the model is not yet reliable on the scripted cards. CS01, CS04 and CS17 failed in one throttled run, then CS01 passed fully minutes later. A proper pass-rate measurement (31 cards × several runs) needs far more quota than the free tier gives, so the model choice stays provisional.
  - **Free-tier latency:** 20–45 s per throttled turn is unusable for a live or voice call. Rule mode (D-30) remains the dependable demo path until billing is enabled or a faster tier is available.
- **Rejected:**
  - `gemini-3.5-flash` as default (better on paper, but its free daily quota ran out almost immediately).
  - Waiting out 60 s rate limits during a live call (a retailer won't hold the line in silence).
  - Treating every exception as retryable (an auth or bad-request error would just repeat).

## D-37 · Cancelling an already-cancelled order is a harmless no-op
**Status:** Accepted · 2026-12-10

- **Decision:** `Cart.cancel()` returns `False` and changes nothing when the cart is already cancelled. `cancel_order` then answers `ok` with `already_cancelled: true` and writes no second log entry. Cancelling a confirmed order is still refused with `ORDER_CLOSED`.
- **Why:** The PR #67 review found that a repeat cancel silently succeeded and appended a duplicate history entry. In a real call the retailer, or the LLM, can easily say "cancel it" twice. Refusing the second time would make the agent apologise for nothing; recording it twice would muddle the audit trail (NFR-08).
- **Trade-offs:** The caller can't tell a first cancel from a repeat by `ok` alone; it must read `already_cancelled`.
- **Rejected:** Raising an error on a repeat cancel (the agent would read a refusal aloud for something the retailer wanted).

## D-38 · The console never shows the previous call while switching to a new one
**Status:** Accepted · 2026-12-10

- **Decision:**
  - When a dial (or a preset button) opens a call, the page renders the new call at once from the `POST /calls` response, which already carries its full state, and then connects that call's live feed.
  - Switching calls from the dropdown clears the panel to "connecting…" with the reply box disabled until the first snapshot arrives.
  - Snapshots that arrive late from the previous call's feed are ignored.
  - The preset toast says "call opened" only when a call actually opened; a refusal shows the dialler's reason.
- **Why:** The hosted browser test found that for 2.4–3 s after a preset click, the panel still showed the *previous* call with its reply box enabled. An operator could type a retailer's words into the wrong call. The toast also said "SS2 call opened" whatever the dial returned. With the fix the panel switches in 0.26 s (local browser test).
- **Trade-offs:** The panel briefly shows the dial response's state, which the first live snapshot then replaces. They are the same data, a moment apart.
- **Rejected:** Waiting for the WebSocket before switching (that delay was the bug). Keeping the old call on screen with the input disabled (it still invites confusion about which call is live).

## D-39 · The agent's LLM is DeepSeek V4.1 Flash on OpenCode Zen, strictly
**Status:** Accepted · 2026-12-10

- **Decision:**
  - A new `OpenCodeProvider` calls OpenCode Zen's OpenAI-compatible chat-completions API with the model **pinned to `deepseek-v4.1-flash`**. Any other model name is refused, even one set through `GTT_LLM_MODEL`.
  - `GTT_LLM_PROVIDER=auto` selects it when `OPENCODE_API_KEY` is set, and rules (D-30) otherwise. Gemini stays in the code but runs only when `GTT_LLM_PROVIDER=gemini` is set explicitly.
  - Base URL: `https://opencode.ai/inference/openai/v1` (from the OpenCode Zen docs), overridable with `OPENCODE_BASE_URL`.
  - The provider replays assistant messages exactly as returned, including `reasoning_content`, so a thinking model keeps its context across tool rounds.
  - Unparseable tool arguments become a `BAD_ARGUMENTS` tool error rather than a crash.
  - It reuses the D-36 limiter and retry rules: 429 waits honour Retry-After up to the cap, network blips are retried, 401/403/404 are not.
- **Why:** The user directed (2026-12-10) "use strictly the DeepSeek V4.1 Flash only", with an OpenCode key. The Gemini free tier (D-36) allowed only 5 requests per minute and a small daily cap, which made live calls and a full evaluation impractical. Pinning the model keeps the eval results, the cost model and the demo all about the same model.
- **Trade-offs:**
  - **Model provenance:** a third-party gateway (OpenCode) sits between us and the model. Its availability and pricing for this model can change (some listings describe time-limited free access).
  - **Untested key:** the endpoint and model ID come from the official docs, but until the user's key is tried live, only the offline tests (a fake transport playing the API) cover the provider.
- **Rejected:**
  - Calling DeepSeek's own API (not the key the user has).
  - Letting `auto` fall back to Gemini when the OpenCode key is missing (the user asked for DeepSeek only; rule mode is the no-key fallback).
  - Adding the `openai` SDK (httpx is already a dependency and the API surface used is two fields).

## D-40 · DeepSeek V4.1 Flash through the user's OpenCode Go subscription, with a session id per call
**Status:** Accepted, with a usage-policy risk accepted by the user · 2026-12-10

- **Decision:** The agent reaches DeepSeek V4.1 Flash (still pinned, D-39) through the **OpenCode Go** endpoint, `https://opencode.ai/inference/go/v1`. This is now the default `OPENCODE_BASE_URL`; a pay-as-you-go setup overrides it with `/inference/openai/v1`. As OpenCode's client guidance asks, every request carries:
  - one stable `x-opencode-session` per call (our `call_id`; each call gets its own provider instance);
  - a User-Agent that names this application. We do not pose as a coding tool.
- **Why:**
  - The user's OpenCode key is a Go-subscription key. On the pay-as-you-go endpoint the model returned 402 (empty balance), and the free variant hit its usage limit at once.
  - The Go endpoint refused requests without the session header, and answered with it ("OK" in 2.1 s). A full card then ran at about 4–7 s per turn, against 20–45 s throttled on the Gemini free tier (D-36).
  - The user chose this route (2026-12-10) after being told the policy caveat below.
- **Trade-offs:**
  - **Policy risk:** OpenCode's docs say Go "is designed for OpenCode and other coding agents… Traffic is monitored for abuse", and list "send typical coding agent traffic" as a client requirement. A sales-call agent is not coding-agent traffic, so the subscription could be throttled or flagged. If that happens, the agent degrades to its callback apology per call and rule mode (D-30) remains the fallback. The durable fix is a pay-as-you-go balance, which needs only the base URL changed.
  - **Usage limits:** Go has limits of its own (not published per model), so large evaluation runs share the user's coding allowance.
- **Rejected:**
  - Faking a coding tool's identity, or omitting the session header (dishonest, and the header is what OpenCode asks clients to send).
  - The `-free` model variant (it hit its limit immediately).


## D-41 · Fixes from the first full DeepSeek run (28/31): two harness bugs, two agent bugs
**Status:** Accepted · 2026-12-10

- **Decision:**
  - **Hallucination guard:** it now knows every line value shown to the agent in any cart view, not only order totals. A read-back line from before a correction (6 × ₹76 = ₹456) is a real figure, not an invented one.
  - **CS13 check (stock cap):** it accepts either route that meets the dataset's criterion. The agent can try the asked quantity and get `EXCEEDS_STOCK`, or check stock first and offer the available quantity, *said aloud before it enters the cart*. It still fails when more than the stock goes in, or the available quantity is never stated.
  - **Fallback after a do-not-call or wrong-person outcome:** when the LLM fails after one, the agent closes with "noted, thank you" in the retailer's language. It books no CALLBACK and never says "we will call you again".
  - **Retries:** `httpx.TransportError` (read or connection errors such as "forcibly closed") is retried.
  - **Prompt 2026-12-10.4:** after answering an objection about a product, ask how many of *that* product; don't switch products in the same reply.
- **Why:** The first full run of the 31 cards on DeepSeek V4.1 Flash (D-39, D-40) passed 28. Of the failures:
  - CS17 was a guard bug: the agent's ₹456 was correct.
  - CS13 failed a check narrower than its criterion: the agent capped at 7 and said so.
  - OB1 was a real agent weakness: it moved to another product after the objection, so "6 bhej do" became ambiguous.
  - CS16 passed, but a dropped connection made the fallback promise a call back to a retailer who had just opted out. That is a real compliance bug (NFR-07).

  After the fixes, all four pass live.
- **Trade-offs:** Widening the CS13 check could hide a regression where the agent silently caps a quantity. Requiring the available quantity to be spoken *before* it enters the cart keeps the retailer informed, which is what the criterion protects.
- **Rejected:**
  - Rewriting the CS13 scripted lines to fit one agent route (the check should judge outcomes, not wording, D-15).
  - Dropping the line-value guard (it still catches invented prices).

## D-42 · "Ask, never guess" checks accept an agent that asks about the ambiguity itself; three kinds of "no"
**Status:** Accepted · 2026-12-10 (revised after the PR #72 review)

- **Decision:**
  - **The check, `asked_before_adding(code, after, sku)`** (CS07, CS11, CS12, SS2, SS5), passes on either of two routes:
    1. The tool refuses with its clarification code and the agent relays the question.
    2. The agent asks on its own. This needs a reply that is a question **about the ambiguity**: it must contain a question marker (`?`, "kitne", "kaunsa", "कितने", "भेज दूँ"…) *and* a topic word for that code (quantity, unit, pack size or stock; `TOPIC_WORDS`), with the product added nothing before it. "Aur kuch chahiye?" doesn't count.
  - **Where route 2 looks:** in scripted mode, the turn after the retailer's ambiguous words (`after`). With an LLM-played retailer those words won't match, so it falls back to the span from identity until the SKU first enters the cart. A test checks that every `after` phrase is still in its card's script.
  - **Prompt history:** `2026-12-10.5` (commit `ed60250`) made the "two minutes?" question stand alone. `.6` added pack counts ("5 litre wala 10" = ten 5-litre packs), stating the stock cap before adding, and never claiming at the greeting that the retailer can't be heard. `.7` scoped that greeting rule (LOW_ASR_CONFIDENCE still governs unclear words later) and separated three kinds of "no":
    1. **Refusing a product** removes exactly the lines the words refer to, and asks if the pack size is unclear.
    2. **Declining today's order** gets one offer of a call another day; a second no closes.
    3. **Clearly not interested** is respected at once, with no callback push.
- **Why:** Full DeepSeek runs scored 28/31 twice, with different failures, then 31/31 twice (runs 3 and 4), then 29/31 (run 5). CS11 and CS12 failed a check narrower than its criterion: the agent had rightly asked first. OB3, CS13 and SS6 were real agent bugs (a refused product kept in the cart, pack count misread, no callback offered). The review then showed the first version of route 2 was too loose: any "?" passed, so an agent ignoring an out-of-stock request with "Aur kuch chahiye?" would have passed. It also only worked for scripted retailers, and the decline and remove rules overlapped. After `.7`, CS07, CS11, CS12, SS2, SS5, CS09, OB2, SS6 and OB3 all pass live.
- **Trade-offs:**
  - **Word lists:** `TOPIC_WORDS` and `QUESTION_MARKERS` can miss an unusual phrasing, which would fail a correct agent. That's the safe direction for a check that guards against guessing.
  - **Parser vs. model:** the quantity parser was already right about "5 litre wala 10" (P007 × 10, now pinned by a test); the CS13 misread was the model's own reply, which the prompt addresses.
- **Rejected:**
  - Forcing the LLM through `add_item` so the tool raises every clarification (an extra round-trip, and it penalises an agent that sees the ambiguity itself).
  - Matching the persona retailer's words with fuzzy text (brittle).
- **Addendum (PR #72 re-review):**
  - **Open-choice signals:** route 2 now needs signals that *open the choice* (`CLARIFY_SIGNALS`): "kitne", "kaunsa", "200 ml ya 500 ml", "box mein kitne", "stock mein nahi". Bare sizes or units are no longer enough, so a confirm-by-guess ("500 ml ke 10 bhej doon?") fails.
  - **Window:** it starts at the retailer's request: the `after` words, or in persona mode the first turn naming the product. A stock question asked earlier no longer counts.
  - **Readability:** failure messages name the ambiguity (quantity, unit, pack size, stock).
  - **Prompt `2026-12-10.10`:** a stated precedence; a not-interested or stocked-up reason (c) wins over "not today" (b).
  - **New general check:** every card except CS15 fails if the real retailer is recorded as a WRONG_PERSON. This was seen once in SS5 on DeepSeek, which still passed; it didn't recur in 8 retries.

## D-43 · A wrong-person call is always recorded, in code; the price guard never reads an order id as rupees
**Status:** Accepted · 2026-12-10

- **Decision:**
  - **Safety net in `end_call`:** if the call is ending unverified, with no outcome yet, and the model's outcome text says wrong person, wrong number, not the owner, padosi or neighbour, the tool records a WRONG_PERSON event itself and sets the outcome. It never overrides a verified identity or another outcome.
  - **Prompt `2026-12-10.8`:** the first reply is only the identity question, and a non-retailer must get `verify_identity(is_retailer=false)` before goodbye.
  - **Hallucination guard:** "₹" is only a prefix. A number counts as rupees after "rupaye / rupees / rs", and a number that is part of an id (`ORD-…-0001`) never does.
- **Why:** Three more full DeepSeek runs on prompt `.7` scored 31/31, 30/31, 30/31.
  - **CS15 (run 7):** a neighbour answered. The agent apologised and closed correctly but never called `verify_identity(false)`, so no WRONG_PERSON event was recorded. That record is what tells ops that a number doesn't reach the retailer (FR-24). It had also asked a stock question before identity.
  - **CS17 (run 8):** the guard read "0001, ₹" in "ORD-20261120-0001, ₹2720" as a rupee amount. It was a false alarm; the agent's figures were right.

  The prompt can make a skip rarer but not impossible, so the record that matters for operations is guaranteed in code (D-02).
- **Trade-offs:** The safety net matches outcome *text* the model writes, so a model that closes a wrong-person call with an unrelated label would still slip through. It catches the observed failure and its common phrasings without ever firing on a verified call.
- **Rejected:** Recording WRONG_PERSON for every unverified call that ends (a busy owner who hung up before confirming would be mislabelled).
- **Addendum (prompt `2026-12-10.9`):** Runs 9–11 scored 31/31, 29/31 and 31/31. Across runs 6–11, 4 of 186 card runs failed, each a different card (model variance).
  - **CS13:** the agent stopped to confirm an already-clear "10", so the tool never reported the stock cap.
  - **OB6:** a competitor's "1+1 free" was escalated but not logged as market insight.

  New rules: a clear product and quantity go straight to `add_item` (the tool reports limits); any competitor offer or stocked-up remark is logged with `log_market_insight` first, in that turn. CS13, OB6, CS19, CS09 and CS12 pass live.
- **Addendum (PR #72 re-review):**
  - **Safety net:** it no longer needs an empty outcome, because a neighbour asked "when is the owner in?" gets a CALLBACK first. It fires on an unverified call whose outcome text says wrong person, unless a WRONG_PERSON event already exists, and replaces CALLBACK as the outcome.
  - **Price guard:** order ids are removed before matching, so "450 ₹" and both ends of "10-12 rupaye" are checked again, and "rs" inside a word ("orders 3") no longer reads as rupees.

## D-44 · The LLM works in all 10 languages: native-script yes/no, a script-aware sweep, two false alarms removed
**Status:** Accepted · 2026-12-10

- **Decision:**
  - **Native-script yes/no for `confirm_order`** in all 10 dataset languages. In Tamil, Telugu, Kannada and Malayalam, a word that *starts* with a yes/no stem counts ("ஆமாங்க", "சரிதாங்க", "అవునండి", "இல்லைங்க"), because those languages glue polite endings onto the word. Hindi and Marathi stay whole-word ("हो" must not match "होगा").
  - **LLM multilingual sweep** (`python -m gtt.eval.sweep --provider opencode`): CS01 in persona mode for one retailer per language. The checks are:
    - the opening, read-back and closing are in the language's own script;
    - no letters from a foreign script appear (modifier letters such as the Assamese ʼ are allowed);
    - markers separate the sister languages: Assamese ৰ/ৱ vs Bengali র, Marathi आहे/मी vs Hindi है/मैं.
  - **Prompt `2026-12-10.11`:** write in the language's own script and never mix in another script.
  - **`note_shelf_stock`** accepts a `sku_id`, and units given as text ("around 5").
  - **Two false alarms fixed in the eval checks:** the stock-cap check accepts the number said as a word ("सात", "saat"); the promise guard flags "free" only as free goods ("1+1 free", "free milega"), not "kis samay free honge?".
- **Why:**
  - **Sweeps:** the first LLM sweep passed 10/10 on script. The stricter one then found real issues:
    - **Tamil (the important one):** the retailer said yes four times in Tamil script ("ஆமாங்க", "ஆமாம்", "சரிதாங்க") and `confirm_order` refused every one. In those four languages, an order said yes to in the native script could never be confirmed, which would have broken every voice call there.
    - **Telugu:** a malformed `note_shelf_stock` call.
    - **Gujarati:** stray Bengali letters inside Gujarati text.
    - **Kannada:** the retailer insisted on "6 boxes" with no box size, and the agent correctly refused to guess. That was a persona flaw, now fixed.
  - **Reliability runs 15–17 (31, 30, 30):** both failures were false alarms in the checks, not agent errors.
- **Trade-offs:** Prefix matching in the agglutinative scripts could accept a word that merely begins like "yes". It is limited to those four scripts, and a negation anywhere in the reply still wins.
- **Rejected:** Asking the LLM to call `confirm_order` with an English gloss of the retailer's words (the evidence must quote the retailer, NFR-08).

## D-45 · Voice is turn-based over HTTP with a browser VAD, not a Pipecat/WebRTC stream
**Status:** Accepted · 2026-12-10

- **Decision:** The browser listens with an energy VAD. Speech starts a `MediaRecorder` and about 0.75 s of silence ends the utterance. The clip is posted to `POST /calls/{id}/voice`, which runs Sarvam STT, then the **same `Agent.respond`** as text mode, then Sarvam TTS, and the browser plays the reply. Barge-in happens in the browser: speech detected while the agent's audio is playing stops it at once, and that utterance becomes the next turn. The VAD threshold is raised while the agent talks, so its own echo isn't taken as speech. Without `SARVAM_API_KEY`, the console uses the browser's `SpeechRecognition` and `speechSynthesis` and the existing `/say` endpoint, so voice also works with no keys. Ticking **voice** before dialling opens the call as a voice call: the agent's opening line is spoken and the mic starts (#38).
- **Why:** There was one day left. Pipecat with SmallWebRTC, Silero VAD and streaming STT/TTS is a new dependency stack and a second server loop, and it would have to reproduce the turn locking, logging and tools the console already has. Turn-based HTTP reuses all of it, needs no new Python dependencies, and runs on the free Render host.
- **Trade-offs:** There is no streaming, so a turn costs the full STT + agent + TTS time (measured in docs/latency.md). Barge-in is immediate for the audio, but what the retailer said during the agent's speech is only heard from the moment the VAD fired. An energy VAD is cruder than Silero in a noisy shop.
- **Rejected:** Pipecat/WebRTC now (time). Server-side VAD on a WebSocket audio stream (a new protocol for little gain at this size). A Twilio phone number (#32 says no real phone numbers).

## D-46 · Assamese speech: native STT, Bengali TTS voice as the fallback
**Status:** Accepted · 2026-12-10

- **Decision:** STT always gets the explicit language code, including `as-IN`. TTS for Assamese uses `bn-IN` (`TTS_FALLBACK` in `gtt/voice.py`).
- **Why:** The #52 spike showed all 10 languages round-trip through Sarvam except Assamese TTS, which needs beta access on every Bulbul model. Assamese and Bengali share the Eastern Nagari script, and the Bengali voice read the Assamese test sentence so that Assamese STT transcribed it back correctly, number included (docs/language_coverage.md).
- **Trade-offs:** The accent and a few letters (ৰ, ৱ) are pronounced the Bengali way. That's acceptable for a demo but should be replaced with native `as-IN` once beta access is granted (a one-line change).
- **Rejected:** Switching Assamese retailers to Hindi (they asked for Assamese, and the fallback works). A second TTS vendor for one language (a new key and integration for a marginal gain).

## D-47 · Speech failures: ask once, then the #51 apology path; TTS failure falls back to text
**Status:** Accepted · 2026-12-10

- **Decision:** Each Sarvam call is retried once on 429, 5xx or a network error (0.4 s pause); a 4xx other than 429 isn't retried. If STT still fails, or hears nothing, the agent asks the retailer to repeat in their language (a fixed line, no LLM turn). Two STT failures in a row go through the same `_degrade` path as an LLM failure: an apology, a TECH_FAILURE event, a CALLBACK, and the cart never confirmed. A TTS failure keeps the call going: the reply is shown as text and the failure is logged. `GTT_FAULT=stt` or `GTT_FAULT=tts` injects each failure, alongside the existing `GTT_FAULT=llm`.
- **Why:** A single dropped utterance is normal on a phone line and shouldn't end a call. Two in a row means the line or the vendor is down, and #51 requires an apology, a callback and no half-placed order. A failed TTS loses nothing the retailer needs to decide on, because the operator sees the text.
- **Trade-offs:** In a pure phone deployment, a TTS failure would be silence. This console-based prototype shows the text instead, and a phone deployment would need a pre-recorded apology clip.
- **Rejected:** Ending the call on the first STT failure (too brittle). Retrying more than once (it would blow the latency budget).

## D-48 · ASR confidence: pass the browser's confidence through; Sarvam gives none, so the quantity gates carry it
**Status:** Accepted · 2026-12-10

- **Decision:** In browser-speech mode, the recogniser's confidence goes to `Agent.respond(asr_confidence=…)`, so a turn below 0.6 has its quantity repeated back before `add_item` accepts it (CS18, existing gate). Sarvam's REST STT returns no confidence, so in Sarvam mode the existing context heuristics carry it: more than 5× the last order (`quantity_spike_multiple`), and sound-alike pairs such as 15/50 when the partner fits the history much better. Both make `add_item` refuse until the retailer repeats the number in a later turn. `POST /calls/{id}/voice?asr_confidence=` lets a test or the operator mark a turn as unclear.
- **Why:** The gates already exist in code (D-02), so voice only had to feed them. No product vocabulary boosting is available on the REST endpoint.
- **Trade-offs:** In Sarvam mode, a misheard number that fits the history (12 heard as 13) passes unconfirmed. The final read-back (S4.6) is the last line of defence for it.
- **Rejected:** Estimating confidence from a second STT pass (doubles cost and latency).

## D-49 · Parallel per-sentence TTS and one pooled connection; the 1.5 s latency target is not met yet
**Status:** Accepted · 2026-12-10

- **Decision:** `Sarvam.tts` splits a reply into sentences, merging any under 25 characters. It synthesises them in parallel, up to 4 requests at once, and joins the WAVs. All Sarvam requests share one pooled `httpx.Client`.
- **Why:** Measured with `python -m gtt.voice --bench` (10 calls, 30 turns): turn p50 fell from 3346 to 2104 ms and p95 from 6469 to 4888 ms. TTS time grows with text length (one three-sentence reply: about 9.5 s whole vs 3.8 s split). Reusing the connection halved STT time (730 → 318 ms p50). Details are in docs/latency.md.
- **Trade-offs:** More requests per reply, though the characters billed are the same. The prosody can break slightly between sentences. The #34 target (p50 < 1.5 s) is still missed because Sarvam's REST TTS takes about 1.6 s even for one short sentence. Streaming TTS over WebSocket is the documented next step.
- **Rejected:** `bulbul:v4-flash` (about 2× slower in the same test). A lower sample rate (no faster). Caching replies (agent replies are rarely identical, apart from the fixed repeat and apology lines).

## D-50 · Rule mode hears romanised STT (Sarvam "translit"); spoken pack sizes are normalised
**Status:** Accepted · 2026-12-10

- **Decision:** In voice mode, STT runs with `mode="translit"` when the agent is rule-based, and `mode="transcribe"` (native script) when it is the LLM. The shared normaliser in `gtt/orders/understand.py` turns spoken pack sizes into digits when a unit follows: "five hundred millilitre", "paanch sau", Bengali "paanchsho", Tamil "ainnooru", and "500 M". It also maps STT spellings of Parachute (parasoot, parasuit, parashut …) to the brand, and knows a few more number and "that's all" words (dosh, pathu, avvalavuthaan, aar kichhu na).
- **Why:** The first real voice runs failed in Tamil and Bengali. STT returned native script ("பாராசூட் 10 பேக்"), which the rule engine's romanised lexicons don't read. With translit and the spoken sizes, real voice orders complete in Tamil (ORD-…-0002) and Bengali (ORD-…-0003), plus a Hindi → English switch by voice (docs/language_coverage.md). The LLM reads native script well (D-44), so it keeps it, along with the retailer's own words as confirmation evidence.
- **Trade-offs:** The brand regex is specific to Parachute, the brand most often misheard in these runs. Other brands rely on their alias lists. Sizes said as words are only converted before a unit, so "sau pack" (100 packs) stays a quantity.
- **Rejected:** Transliterating native script ourselves (a big table per script, while Sarvam already does it). Native-script lexicons for every rule (10× the vocabulary).

## D-51 · Small orders: name two more usual items once, at "anything else?" (#53)
**Status:** Accepted · 2026-12-10 (decided while the user was away, under their "make the assumptions required"; easy to retune or turn off)

- **Decision:** Option 1 from #53, built so that it doesn't cost an extra turn. After an item is added, if the cart is below `recommend.usual_nudge_below` (0.7) × the retailer's `Typical_Order_Value`, `add_item` returns `usual_list_also_due`. That's up to `usual_nudge_items` (2) more due, in-stock items from their history, at cycle-based quantities. It happens once per call (`flags.usual_nudge_done`). The agent's next "anything else?" names them instead ("Aapki usual list mein Saffola Oats 1 kg ke 4 … bhi due hai. Woh bhi bhej doon?"). Yes adds them; no or "bas" goes straight to the read-back. The rule engine and the LLM prompt (`2026-12-10.12`) both act on the same tool result, so the business rule stays in code.
- **Why:** The top-3 basket is a median 0.33× of typical order value, and all due items come to 0.76×. If the retailer takes the two extra items, the median suggested basket becomes **0.60×** (`scripts/impact_evidence.py`, 31 planned calls). Naming specific items from the retailer's own list is more likely to land than a bare "anything else?", and it replaces that question rather than adding one, so call length and the "one cross-sell" rule are untouched.
- **Trade-offs:** The 0.60× is an upper bound: it assumes the retailer says yes. Scripted scenario cards don't take the offer, so their AOV is unchanged, while persona or real calls would show the real uptake. The gap left to 1× comes from the conservative cycle quantity (sell to the next order, never overstock), and that is deliberate.
- **Rejected:** Raising `top_n` (option 2). It makes the stock-question phase longer for every retailer, including ones already at their usual size. Option 3, no change, keeps AOV at a third of typical per call.

## D-52 · The cross-sell comes with the first add_item; Hindi number words up to 99
**Status:** Accepted · 2026-12-10

- **Decision:** The first successful `add_item` of a call decides the cross-sell in code. It calls the same `get_cross_sell` logic, records the offer, and returns it as `cross_sell`. A later `get_cross_sell` returns the same offer without recording a second one. The rule engine uses the attached offer, and prompt `2026-12-10.13` tells the LLM to offer only what a tool returned. The number parser also knows the common Hindi words for 21–48 and the round tens to 90 (chaubees = 24 …).
- **Why:** Three DeepSeek runs on prompt `.12` scored 31, 30 and 30 of 31, and each failure was a code gap rather than wording.
  - **CS14:** the agent pitched Saffola Gold from the brief without calling `get_cross_sell`, so no offer was recorded and the one-cross-sell check had nothing to count. A rule that depends on the model remembering a tool call isn't enforced.
  - **CS07:** the agent passed the retailer's "24 pieces" as the word "chaubees". The parser didn't know it, so after two attempts the item was dropped and handed to a representative.
- **Trade-offs:** `add_item` results get a little larger on the first add. The cross-sell is chosen from the cart after the first item only, which is the same moment the prompt already used.
- **Rejected:** Prompt-only fixes ("always call get_cross_sell"). The model already had that instruction.

---

## How to add a decision
Copy this template, use the next number, and add the line to the summary in README if it's significant.

```
## D-xx · <short title>
**Status:** Proposed | Accepted | Superseded by D-yy · <YYYY-MM-DD>

- **Decision:**
- **Why:** (cite constraints C# or scenarios CS## where relevant)
- **Trade-offs:**
- **Rejected:**
```
