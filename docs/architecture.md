# Architecture

Deliverable B, part 1. This page covers what the system is made of, how the parts connect, why each choice was made and what replaces it if it fails. For scaling to 5 lakh outlets a day, see [scale.md](scale.md) (deliverable B, part 2). Decisions are numbered D-xx in [DECISIONS.md](DECISIONS.md).

## Design principle: the LLM talks, code decides (D-02)

The language model does two jobs: it **understands** the retailer and it **words** the reply. Everything with a business consequence is deterministic tool code with tests:

| The LLM does | Code does (the LLM cannot bypass it) |
|---|---|
| Understands intent in 10 languages and code-mix | Resolves the retailer's words to a SKU and quantity, or asks a clarifying question (D-20) |
| Chooses which tool to call next | Rejects quantities above stock at the **mapped** distributor |
| Phrases recommendations naturally | Computes what to recommend, how much and the one cross-sell |
| Reads the order back in the retailer's language | Prices every line from the price list; no tool can give a discount |
| Hears "haan, theek hai" | Confirms only if the current cart version was read back and the retailer's own last words are an explicit yes without negation (D-21) |
| Notices a complaint or a "call me later" | Records events, decides escalation from a policy table, enforces do-not-call |

The model can be wrong; the order cannot be. The worst a bad model turn can cause is an extra clarifying question, never a wrong order line.

## Component diagram

```mermaid
flowchart LR
    subgraph Client["Browser / CLI"]
        Console["Ops console<br/>(queue, live call, cart, orders, events) #39"]
        Mic["Mic + speaker<br/>WebRTC"]
        CLI["Text CLI<br/>gtt.chat"]
    end

    subgraph Voice["Voice pipeline (Pipecat) #32 #33 - planned"]
        VAD["Silero VAD<br/>barge-in"] --> STT["Sarvam Saaras STT<br/>explicit language code"]
        TTS["Sarvam Bulbul TTS"]
    end

    subgraph Core["Backend (Python, FastAPI)"]
        Dialler["Dialler gate<br/>contact lookup, DNC,<br/>window, attempts"]
        Agent["Agent orchestrator<br/>tool loop, retries,<br/>graceful degrade"]
        LLM["LLM provider interface<br/>Gemini (google-genai)"]
        Tools["22 tools<br/>(only path to data/state)"]
        subgraph Brain["Sales brain (rules, config YAML)"]
            Planner["Planner<br/>when to call"]
            Rec["Recommender<br/>what + how much"]
            XS["Cross-sell"]
            Esc["Escalation policy"]
            Brief["Pre-call brief"]
        end
        subgraph Orders["Order service"]
            Und["Understand<br/>words to SKU, qty"]
            Cart["Versioned cart<br/>state machine"]
            Price["Pricing"]
            Rec2["Order record<br/>JSON Schema"]
        end
        API["REST API<br/>/plan /dial /orders /events"]
    end

    DB[("SQLite<br/>reference data from xlsx<br/>+ events, orders, dial_log")]
    Logs[("JSONL call logs<br/>logs/calls")]
    OMS["Marico OMS / DMS<br/>(POST /orders contract)"]

    Console -->|REST| API
    Mic <--> VAD
    STT --> Agent
    Agent --> TTS --> Mic
    CLI --> Dialler
    API --> Dialler
    Dialler --> Agent
    Agent <--> LLM
    Agent --> Tools
    Tools --> Brain
    Tools --> Orders
    Brain --> DB
    Orders --> DB
    API --> DB
    Agent --> Logs
    Rec2 -.export.-> OMS
```

## Components

| Component | Code | Responsibility | Why this choice | Fallback |
|---|---|---|---|---|
| **Voice framework** (planned) | `gtt/voice/` (#32) | Audio in and out, voice-activity detection, barge-in, streaming | Pipecat is open source and Python, the same language as the agent. Browser WebRTC gives real two-way audio without phone numbers; the brief requires calls to be simulated (D-04) | LiveKit Agents; or the text CLI, which runs the same orchestrator |
| **Speech-to-text** (planned) | #33 | Indic and code-mixed speech to text, with confidence | Sarvam Saaras is built for Indian languages and code-mixing. The language code comes from `Preferred_Language` and is not auto-detected, because short Assamese is detected as Bengali (D-19) | Auto-detect for switches to Hindi or English; low confidence triggers a clarifying question (#35) |
| **Text-to-speech** (planned) | #33 | Replies in the retailer's language | Sarvam Bulbul covers 10 Indian languages plus English | Assamese voice not confirmed (#52). Fallback: another vendor's `as-IN` voice, or offer Hindi or English and log it |
| **LLM** | `gtt/agent/llm.py` | Understand, choose tools, word replies | Gemini Flash-class model through the AI Studio key: fast enough for voice, native function calling. Behind a `LLMProvider` interface (D-06, D-23) | Any provider behind the same interface. Every call has a timeout, and 408/429/5xx are retried with backoff. If all fail, the call degrades gracefully (below) |
| **Rule-based agent** | `gtt/agent/rules/` | The same call with no LLM and no key: keyword NLU in 11 languages, a state-machine dialogue manager, per-language templates | Implements the `LLMProvider` interface, so everything else is shared; chosen automatically when no `GEMINI_API_KEY` is set (D-30) | It is itself the fallback for the LLM. Unrecognised input gets one "didn't get that"; 3 misses book a callback |
| **Orchestrator** | `gtt/agent/orchestrator.py` | Turn loop: prompt + state → LLM → tools → reply. At most 8 tool rounds per turn | Text first, voice on top: the CLI, the eval harness and voice share one code path (D-03) | `_degrade()`: apologise in the retailer's language, log `TECH_FAILURE`, schedule a callback, end the call. Never a silent hang-up |
| **Prompt** | `gtt/agent/prompt.py` | Persona, call flow, rules; a state JSON every turn | Versioned (`PROMPT_VERSION`) and logged per call, so eval results map to a prompt | — |
| **Tools** | `gtt/agent/tools.py` | The **only** way the LLM reads data or changes state. Errors come back as speakable codes, not exceptions | Guardrails live in code (D-02). An unexpected exception becomes `INTERNAL_ERROR` and the call continues | — |
| **Dialler** | `gtt/dialler.py` | Contact ID → retailer; DNC (absolute); calling window with a logged override; attempt limit; simulated no-answer | One gate for every call path (D-24) | — |
| **Planner** | `gtt/brain/planner.py` | Who to call today, in which window, in what order | Explainable rules, every parameter in `config/business_rules.yaml` (D-12) | — |
| **Recommender, quantity, cross-sell** | `gtt/brain/` | What to suggest, how much, the one cross-sell | Same; see [business_logic.md](business_logic.md) | — |
| **Escalation policy** | `gtt/brain/escalation.py` | Signal → escalate? event type, priority, agent action | A table in code; the documentation is generated from it, so they cannot drift | — |
| **Pre-call brief** | `gtt/brain/brief.py` | Retailer context for the prompt; `public` view before identity is confirmed, `full` after (D-11) | Privacy: no purchase history before identity is confirmed (CS15) | — |
| **Order understanding** | `gtt/orders/understand.py` | The retailer's words → SKU + quantity, or a precise clarification status | Number words in English and Hindi (also Devanagari), dozens, "same as last time", pack sizes. Boxes and vague amounts are never converted (D-10, D-20) | `AMBIGUOUS_SKU` / `QUANTITY_NEEDS_CLARIFICATION` lead to one short question. After 2 failures the item is skipped and flagged |
| **Cart** | `gtt/orders/cart.py` | Versioned state machine: DRAFT → READ_BACK → CONFIRMED / CANCELLED | Mid-call changes and read-back corrections always work; any edit after a read-back goes back to DRAFT (D-09) | — |
| **Order record** | `gtt/orders/record.py`, `schemas/order.schema.json` | Validated JSON record; idempotent per call; IDs `ORD-YYYYMMDD-NNNN` | JSON Schema is the OMS contract; one order per call even on retries (D-22) | Every confirmed order is also exported to `orders/<order_id>.json`, a file hand-off if the OMS API is unavailable |
| **Store and API** | `gtt/store.py`, `gtt/api.py` | Events (callback, complaint, escalation, DNC, insight, no-answer, …), orders, plan, dial | FastAPI gives OpenAPI docs at `/docs` for the OMS team | — |
| **Data** | `gtt/data/` | Workbook → SQLite; typed repository; data-quality report | SQLite: zero setup, one file, fine for 100 retailers (D-07). Reload never drops runtime tables | Postgres at scale ([scale.md](scale.md)) |
| **Evaluation** | `gtt/eval/` | Scenario runner (scripted and LLM-played retailers), final-state checks, transcript guard | Judges the order JSON and events, not wording (D-15) | — |

## Two agent modes: LLM and rule-based (D-30)

| | LLM mode (`gemini`) | Rule mode (`rules`) |
|---|---|---|
| When | `GEMINI_API_KEY` set (`GTT_LLM_PROVIDER=auto`, the default) | No key, or `GTT_LLM_PROVIDER=rules` |
| Understanding | The model reads any phrasing | `nlu.py`: lexicons for intents, times, dates; items and quantities through `gtt/orders/understand.py`, the same parser the tools use |
| Deciding what to do | The model picks tools from the prompt's call flow | `manager.py`: GREET → ASK_TIME → STOCK → ORDER → READ_BACK, plus a `pending` slot for the question just asked |
| Wording | Generated, mirrors the retailer | `nlg.py` templates, ≤ 25 words, one question per turn |
| Business rules | **Tools** (stock, price, read-back + later yes, identity, DNC) | **The same tools**, unchanged |
| Cost | Tokens per turn | Zero tokens |
| Verified by | `pytest -m live`, `python -m gtt.eval.run --provider gemini` | `tests/test_rules_*.py`, `python -m gtt.eval.run --provider rules`, `python -m gtt.eval.sweep` (in CI) |

Each turn in rule mode is a Python generator: it yields tool calls, the orchestrator runs them through `run_tool()` exactly as for the LLM, and the results are sent back into the generator. Logs, metrics, the console and the degradation path see no difference between the modes.

## One turn, end to end

1. **Audio in** (voice) or text in (CLI). Speech-to-text runs with the session's language code.
2. The orchestrator builds the system prompt: persona + the pre-call brief (`public` or `full`) + a **state JSON** (cart lines, version, status, identity, language, flags).
3. The LLM returns text or tool calls. Each tool call runs through `run_tool()`, which validates arguments and turns errors into speakable codes. The result goes back to the model, up to 8 rounds.
4. The final text is spoken (text-to-speech) or printed. The turn, tool calls and latency are written to `logs/calls/<call_id>.jsonl`. Token use is totalled per call. Contact IDs are masked.
5. On `confirm_order`, the record is built, schema-validated, stored, and exported to `orders/<order_id>.json`.

## The OMS contract

`POST /orders` accepts an `OrderRecord` that matches [`schemas/order.schema.json`](../schemas/order.schema.json). It returns 201, or 200 when that call's order already exists (idempotent on `call_id`).

Key guarantees:
- `confirmation_status` is always `CONFIRMED`.
- `confirmation_evidence` holds the retailer's words.
- `read_back_version` equals the cart version that was confirmed.
- Each line holds `stock_at_capture`, never above available stock.
- `pricing_basis` is `Distributor_Billing_Price_INR`.

Non-order outcomes are events (`GET /events?type=CALLBACK`, …), so a callback or complaint is never lost in a transcript.

## Non-functional design

| Concern | How |
|---|---|
| Latency (voice, #34) | Flash-class model; short replies (at most 2 sentences); streaming planned in the voice pipeline; per-turn latency logged |
| Reliability | Timeouts and backoff on the LLM; tool exceptions contained; graceful degrade with a callback; `GTT_FAULT=llm` fault injection is tested |
| Privacy | Identity gate before history; contact IDs masked in logs; `.env` never committed; synthetic data only |
| Compliance | DNC at planning and dialling; calling windows; honest about being an AI; no discounts or promises (the transcript guard checks this) |
| Auditability | JSONL call logs with prompt version; `dial_log`; events; confirmation evidence stored on the order |
| Configurability | Business rules in YAML; model by env var; provider interface |
| Testability | 200+ offline tests; scripted LLM double; live scenario suite (`pytest -m live`) |
