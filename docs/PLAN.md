# Project Plan — AI-Powered General Trade Telecalling Agent

> Marico AI Sales Transformation build challenge. All data is synthetic.
> Guiding line from the brief: *"Don't just tell us how AI can transform a business. Show us what you can build with it."*

## 1. What we are building

A voice agent that **calls a General Trade retailer, identifies them, talks in their language, recommends what to restock from their history and their distributor's stock, captures and validates the order, reads it back, gets an explicit "yes", and emits an OMS-ready order record**. It also handles callbacks, complaints, discount asks, human escalation, do-not-call requests and wrong-person pickups.

Around the agent:

- a **call planner** that decides who to call today and when;
- a **simulated outbound dialler plus a minimal ops console** (call queue, live transcript, live cart, orders, escalations);
- an **evaluation harness** that replays all 19 dataset scenarios and the 6 live "surprise" scenarios and checks the pass criteria automatically;
- the **written deliverables** (architecture, scale to 5 lakh calls a day, business logic, impact, roadmap).

## 2. Design principles

1. **The LLM talks; code decides.** The LLM handles understanding and wording. Stock caps, prices, quantities, confirmation and the do-not-call list are enforced in deterministic tool code. The model cannot place an order above stock, invent a discount or confirm without a read-back.
2. **Order state is a data structure, not chat memory.** A versioned cart lets mid-call changes ("15, not 10") and read-back corrections work every time.
3. **Ask, don't guess.** Boxes vs pieces, "a few more", "small bottle" and unclear audio all trigger one short clarifying question. The dataset's pass criteria require this.
4. **Personal, but private.** Purchase history is used only after identity is confirmed (CS15).
5. **Retailer-first conversation.** Short turns, one question at a time, at most one cross-sell, and a respected "no".
6. **Function over polish.** The brief says a pretty UI won't rescue a broken agent, so the console stays minimal.

## 3. Architecture

```
            ┌─────────────────────────── Ops console (browser) ───────────────────────────┐
            │ Call queue · Dial · Live transcript · Live cart · Orders · Events (callbacks,│
            │ complaints, escalations, DNC, market insights)                               │
            └───────────────▲───────────────────────────────▲─────────────────────────────┘
                            │ WebRTC audio                    │ REST / WebSocket
┌───────────────────────────┴──────────────┐   ┌──────────────┴──────────────────────────────┐
│ Voice pipeline (Pipecat)                 │   │ Backend (FastAPI)                           │
│ Silero VAD → STT (Sarvam Saaras)         │   │  Call planner (when to call)                │
│   → LLM orchestrator (tool calling)      │◄─►│  Context builder (pre-call brief)           │
│   → TTS (Sarvam Bulbul), barge-in        │   │  Recommender (what / how much / cross-sell) │
│ Language state, ASR confidence, latency  │   │  Order service (cart state machine,         │
└──────────────────────────────────────────┘   │    validation, pricing, read-back, confirm) │
                                               │  Events (callback/complaint/escalation/DNC) │
                                               │  OMS API  POST/GET /orders (JSON schema)    │
                                               └──────────────┬──────────────────────────────┘
                                                              │
                                        SQLite (loaded from Marico_Synthetic_Data.xlsx)
```

### Stack (prototype)

| Layer | Choice | Why / fallback |
|---|---|---|
| Voice framework | **Pipecat** (Python, open source) with SmallWebRTC browser transport | Handles VAD, streaming and barge-in; runs locally, so no real phone numbers are needed (the brief requires calls to be simulated). Fallback: LiveKit Agents. |
| STT | **Sarvam Saaras** (current model; Saarika is legacy). Indic + code-mixed speech, 23 languages including Assamese | Language code passed explicitly from `Preferred_Language` (Sarvam warns short Assamese is detected as Bengali); auto-detect only for switches to English or Hindi. Coverage of all 10 languages verified on Day 1 (#52). |
| TTS | **Sarvam Bulbul** (10 Indian languages + English) | Assamese not confirmed. The Day-1 spike (#52) tests an `as-IN` voice from another vendor; otherwise a documented policy (offer Hindi or English and log the preference for a human follow-up). |
| LLM | **Google Gemini via Google AI Studio (free-tier key)**, using the `google-genai` SDK with function calling and streaming, behind a provider interface | Use a Flash-class model for low voice latency. The exact model is chosen on Day 1 from the models the key can access, by testing tool-calling reliability and latency. Fallbacks behind the same interface: Sarvam's chat model or another provider. |
| Backend | FastAPI, Pydantic models, SQLite | Same code path for voice, text CLI and eval harness. |
| Console | FastAPI-served single page (vanilla JS / HTMX) | Deliberately minimal. |
| Tests / eval | pytest, scenario runner with scripted and LLM-played retailers | Pass criteria checked from the final state (order JSON plus events), not from transcripts. |

### Agent tools (the only way the LLM touches data or state)

`verify_identity`, `get_retailer_context`, `note_shelf_stock`, `get_product_info`, `search_product`, `check_stock`, `get_recommendations`, `add_item`, `update_item`, `remove_item`, `read_back_order`, `confirm_order`, `cancel_order`, `schedule_callback`, `log_complaint`, `escalate_to_human`, `mark_do_not_call`, `log_market_insight`, `end_call`.

Guardrails in code:

- `add_item` / `update_item` reject quantities above stock at the **mapped** distributor and unknown units, and return a speakable reason.
- `confirm_order` fails unless the current cart version was read back and an explicit affirmative was captured after it. Any edit after a read-back sends the cart back to DRAFT.
- No tool can change a price or apply a discount.
- Before identity is confirmed, `get_retailer_context` returns only the name.

### Call flow (states)

`DIAL → GREET + IDENTITY CHECK → PERMISSION ("2 minute?") → CONTEXT (stock check, due items) → ORDER CAPTURE ⇄ CLARIFY → (one) CROSS-SELL → READ-BACK → CONFIRM → CLOSE`

Exits from any state: wrong person → apologise and end, with no disclosure · busy → callback · not interested → polite close · complaint → log and escalate · human request → escalate · do-not-call → flag and end · competitor or stock-up remark → log insight.

## 4. Business logic (deliverable C, summary)

Reference date = inventory snapshot date **2026-11-20**. `Days_Since_Last_Order` is computed exactly from this date.

| Decision | Rule (first version; tuned with data) |
|---|---|
| **When to call** | Exclude `Do_Not_Call = Yes` (R001, R025, R082). Due ratio = days since the retailer's most recent order ÷ `Purchase_Frequency_Days`. Priority = due ratio × typical order value × share of usual SKUs in stock. Call inside `Preferred_Calling_Window`, at most 3 attempts in different slots, and honour requested callbacks first. |
| **What to recommend** | Per SKU in the retailer's history: replenishment need = days since last order ÷ (30 ÷ monthly rate), ranked by need × value. Keep only SKUs in stock at the mapped distributor. If a usual SKU is out of stock, offer one in-stock alternative from the same brand/category, without pressure. |
| **How much** | Suggest `round(Average_Monthly_Quantity × Purchase_Frequency_Days / 30)`, mention the last order quantity ("last time you took 12"), and cap at available stock, saying so when capped. Never recommend above stock or below MOQ. |
| **When to cross-sell** | Once per call, only after the core order is captured, only in stock, and never after a complaint, "busy" or a refusal. Candidates come from `Cross_Sell_Opportunity`, checked against history: "introduce" if never bought, "top-up" if already bought. Trade-up 200 ml → 500 ml where tagged. Preferred brands never bought are secondary candidates. |
| **When to escalate** | Explicit human request; complaint about a past order; discount, credit or scheme negotiation; 2 failed clarifications or low ASR confidence on a SKU or quantity; abusive or distressed retailer; order value > 3× typical (re-confirm, then flag); anything outside product, order or stock scope. |

## 5. Data findings that shape the build

- **R001 Sharma Traders (the retailer in the brief's sample dialogue) is Do-Not-Call**, has never bought Parachute 500 ml, and buys Saffola Gold **5 L** (D001 has only 7 units). The demo uses a different Hindi retailer, and we point this out as evidence of checking the data.
- The README says 100 inventory rows (there are 200 = 10 distributors × 20 SKUs) and the brief says 20 scenarios (there are 19).
- Purchase_History is one summary row per retailer × SKU (10 SKUs each), not an order log.
- 80 history items are out of stock and 198 are low at the mapped distributor, so stock constraints are the normal case.
- Cross-sell tags often point to products already bought, and 32 retailers list a preferred brand they never bought.
- Typical_Order_Value is about 2.5× lower than the sum of last-order values, so a normal order is a subset of SKUs.
- 10 languages: Hindi 30, Tamil 15, Gujarati/Marathi/Telugu 10 each, Kannada/Malayalam/Bengali/Odia/Assamese 5 each.

## 6. Order record (OMS contract)

```json
{
  "order_id": "ORD-20261120-0001",
  "call_id": "CALL-…",
  "retailer_id": "R003",
  "distributor_id": "D001",
  "created_at": "2026-11-20T15:42:10+05:30",
  "language": "Hindi",
  "lines": [
    {"sku_id": "P001", "product_name": "Parachute Coconut Oil", "pack_size": "500 ml",
     "selling_unit": "piece", "quantity_units": 15, "unit_price_inr": 176,
     "line_value_inr": 2640, "stock_at_capture": 134}
  ],
  "order_value_inr": 2640,
  "pricing_basis": "Distributor_Billing_Price_INR",
  "confirmation_status": "CONFIRMED",
  "confirmation_evidence": "Haan, confirm kar dijiye",
  "read_back_version": 3,
  "source": "ai_telecall",
  "flags": []
}
```

## 7. Milestones

**3-day hackathon sprint: Day 1 = Dec 9, Day 3 = Dec 11, 2026.**

| Milestone | When | Outcome | Stories |
|---|---|---|---|
| **M1 Text agent end-to-end** | Day 1 | Data loaded, sales brain, order service, LLM + tools; a full order completed in the text CLI; scripted simulator running. | #9–#26, #30, #49, #52 |
| **M2 Voice agent and exceptions** | Day 2 | Sarvam voice in the browser (Hindi/English + 2 Indic languages), barge-in, language switching, exception and clarification flows, dialler and minimal console. | #27–#29, #32–#36, #38, #39, #50, #51 |
| **M3 Hardened and evaluated** | Day 3 AM | 19 dataset + 6 surprise scenarios automated and passing; surprise presets; metrics. | #31, #40, #41, #42 |
| **M4 Submission** | Day 3 PM | Deliverables B–E, demo video, rehearsed live demo. | #43–#48 |

Not planned for the sprint: #37 real telephony (moved to Post-hackathon; the brief allows simulated calls, so this is not a requirement gap). The 10-language sweep (#41) is in scope because language adaptation is a functional requirement. Requirements coverage is tracked in [REQUIREMENTS.md](REQUIREMENTS.md).

Sprint rules:
- **Cut-off at the end of Day 1:** if the text agent can't complete an order, Day 2 morning goes to that, not voice.
- **Record a backup demo video at the end of Day 2**, before hardening, so there is always something to submit.
- **Docs are written from the code on Day 3 PM.** Business logic and data findings already exist in this plan, so the docs are editing, not writing from scratch.
- One branch and PR per story or small group of stories (`Part of #N` / `Closes #N`), merged quickly. No long-lived branches.

Critical path: data → order service → tools → text agent → voice → eval → demo. The eval harness starts in M1 (scripted mode) so every later change is regression-tested.

## 8. Scale to 5 lakh outlets a day (deliverable B2, outline)

> Superseded by the full model in [scale.md](scale.md): with a 70% connect rate it is ~1.05 M connected minutes, ~3.5k peak concurrency (provision ~7k), ~₹13.6 per connected call at list prices.

- **Load:** 500,000 calls × ~3 min ≈ 1.5 M call-minutes/day. Over a ~10-hour calling day that is ~2,500 concurrent calls on average; the evening window (17:00–19:00, 40% of retailers) peaks at ~6–8k.
- **Architecture changes:** telephony trunks / CPaaS (Exotel, Plivo, Twilio) with DLT-compliant numbers; stateless voice workers on Kubernetes autoscaled on queue depth; a regional STT/TTS deployment or self-hosted Indic models for cost; LLM routing (small model for routine turns, larger for exceptions); Postgres/Redis replacing SQLite; event streaming into the DMS/OMS.
- **Rollout:** pilot 1 distributor (~1k outlets), then a region (~25k), then a state, then national. A/B test against human telecallers on conversion, AOV and cost per order.
- **Cost model:** build cost per call from vendor quotes (telephony + STT + TTS + LLM per minute), and track cost per *order*, not per call.

## 9. Risks

| Risk | Mitigation |
|---|---|
| Voice latency > 2 s feels robotic | Stream STT→LLM→TTS, short prompts, measure p50/p95 per turn, try a faster model, add a brief acknowledgement. |
| Indic ASR mishears SKUs or numbers | Product alias dictionary, ask-back on low confidence (CS18), read-back before confirm. |
| LLM breaks a rule | Rules live in tools, not prompts; scenario suite runs on every change. |
| Assamese / Odia voice quality | Verify vendor coverage early; document the fallback. |
| API keys or credits run out before the demo | Record the demo video early; text-mode fallback for the live demo. |
| Gemini free-tier rate limits (requests per minute and per day) | Throttle and retry with backoff in the provider layer; run the scenario suite in scripted mode with 1 run per scenario during development and 3 runs only before the demo; avoid heavy test runs on demo day. Data is synthetic, so free-tier data terms are acceptable for the prototype. |

## 10. How work is tracked

The GitHub repo has 9 epics (parent issues; E9 #55, added 2026-12-09, is the rule-based mode that runs every functional requirement with no API key, D-30) with user stories as sub-issues. Every story has testable acceptance criteria, the dataset scenarios it must pass (CSxx), a milestone, priority and size, and `Blocked by #N` dependencies. A story is closed only when its acceptance criteria are checked and the linked scenarios pass in the eval harness.
