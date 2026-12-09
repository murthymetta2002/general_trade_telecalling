# Requirements Traceability

Every requirement in the brief (functional), plus the non-functional requirements it implies, is mapped to the design element that satisfies it, the GitHub issue that builds it, and how it is verified. A requirement counts as met only when its verification passes.

Sources: **M#** = "Your agent should be able to" list (brief §3, items 1–12) · **FT** = Functional Requirements table (§4) · **DU** = data-use principles (Part C) · **SS** = surprise scenarios (Part E) · **DL** = deliverables (§5) · **G#** = what Marico wants to assess (Part G).

Last audit: 2026-12-09. Gaps found in that audit are listed in §4 and are all fixed in the backlog.

## 1. Functional requirements

| ID | Requirement | Source | Design element | Issues | Verified by |
|---|---|---|---|---|---|
| FR-01 | Initiate an outbound conversation | M1 | Simulated dialler from the call plan; agent speaks first | #38, #24, #32 | Dial a retailer from the console; the agent opens the call |
| FR-02 | Identify the retailer using the supplied data and establish context | M2, FT | Dial by `Synthetic_Contact_ID` → Retailer_Master lookup; `verify_identity`; pre-call brief | #38, #25, #17 | `tests/test_dialler.py` (unknown contact refused); wrong-person test CS15; brief snapshot tests |
| FR-03 | Communicate in the retailer's preferred language (all 10 in the data) and adapt when they switch | M3, FT, SS | `Preferred_Language` sets the opening language; language state is mirrored on a switch; STT language code passed explicitly; TTS voice per language | #27, #33, #52, #41 | 10-language text sweep; voice check in every supported language; CS05 and the Hindi→English surprise |
| FR-04 | Understand the retailer's **current stock** and replenishment needs | M4 | Agent asks about shelf stock for due items; `note_shelf_stock` tool; suggested quantity adjusted by reported shelf stock | #26, #25, #14 | Unit test: "5 left" reduces the suggestion; CS01 transcript |
| FR-05 | Personalise using historical purchase patterns | FT, M5 | Pre-call brief with last quantities ("last time you took 12") | #17, #26 | Golden transcript; brief tests |
| FR-06 | Recommend relevant products from buying patterns | M5, FT | Replenishment recommender (need score × value, in stock only) | #13 | Recommender tests over all 97 callable retailers |
| FR-07 | Check distributor inventory **before suggesting** products | FT, DU | Every recommendation and cross-sell is filtered by stock at the mapped distributor; stock re-checked at confirmation | #11, #13, #15, #18, #25 | No out-of-stock suggestion (test); re-validation-at-confirm test |
| FR-08 | Access the product catalogue (product discovery) | FT | `search_product` with aliases and colloquial names | #20, #25 | Alias table tests |
| FR-09 | Answer questions about products, pricing and pack sizes, never inventing facts | M6 | `get_product_info` (pack sizes, MRP, billing price, stock); "I don't have that information" + escalate for anything not in the data | **#49** | Q&A test set; hallucination guard in the scenario suite |
| FR-10 | Understand quantities, including colloquial expressions and units | M7, FT, SS | Quantity/unit normaliser (darjan, pandrah, litres → packs); boxes → clarify | #20, #29 | 40+ utterance table; CS07 and the boxes-vs-pieces surprise |
| FR-11 | Suggest relevant cross-sell and upsell | M8 | Cross-sell engine: once, after the core order, in stock, suppressed after complaint/busy/refusal; trade-up 200 ml → 500 ml | #15 | CS14 |
| FR-12 | Capture and summarise the order | M9 | Versioned cart; `read_back_order` | #18 | CS01, CS17 |
| FR-13 | Validate quantities and SKU information | FT | Line validation: SKU exists, MOQ, unit, stock cap | #19 | CS03, CS13 |
| FR-14 | Never accept a quantity above available stock | DU | `add_item` / `update_item` / `confirm_order` reject above stock | #19, #25 | Property test; CS13 |
| FR-15 | Read back the complete order and get **explicit** confirmation before finalising | M10, FT | `confirm_order` requires the read-back of the current version plus an explicit-yes utterance | #18, #25 | CS17; test that confirm without read-back fails |
| FR-16 | Order value uses the distributor billing price; MRP is reference only | DU | Pricing service; no discount field | #21 | Hand-calculated order test; CS08 |
| FR-17 | Structured order record (retailer ID, distributor ID, SKU, quantity, value, confirmation status) that integrates with a distributor OMS | M11, FT, Part D | JSON Schema, `POST/GET /orders`, idempotent on call_id | #22 | Schema validation of every emitted order |
| FR-18 | Handle **objections** | FT | Objection playbook: price, already stocked, cash/credit, delivery delays, competitor offer; acknowledge, answer once from facts, accept the decision | **#50** | Objection scenario set in the eval |
| FR-19 | Handle callbacks (busy; refuses but agrees to a callback) | FT, SS | `schedule_callback` → planner puts it first in the requested slot | #23, #28, #12 | CS02; refusal-plus-callback surprise |
| FR-20 | Handle complaints, including about an incorrect previous order | FT, SS | `log_complaint` + escalation; order continues only if the retailer wants it | #23, #28 | CS06; complaint surprise |
| FR-21 | Recognise when it can't handle a query and escalate to a human | M12, FT | Escalation rule table; human request never obstructed | #16, #28 | CS08, CS10, CS18 |
| FR-22 | Handle an out-of-stock request | SS | `OUT_OF_STOCK` + one in-stock alternative | #19, #13 | CS03; out-of-stock surprise |
| FR-23 | Change a quantity midway | SS | Cart update, latest value wins | #18 | CS04; quantity-change surprise |
| FR-24 | Respect do-not-call, wrong person, not interested, ambiguous input, market insight | Call_Scenarios | Exception flows and clarification behaviour | #28, #29, #23 | CS09, CS11, CS12, CS15, CS16, CS18, CS19 |
| FR-25 | Decide when to call a retailer | DL-C | Call planner: due ratio × value × stock share; calling window; DNC; retries | #12 | Planner tests; DNC test |
| FR-26 | Deliverables A–E: prototype; architecture and 5-lakh scale roadmap; business logic; impact; future roadmap | DL | E8 documents and demo | #43–#48 | Review checklist in #48 |
| FR-27 | All 6 surprise scenarios can be demonstrated live | SS | Demo presets + rehearsal | #40, #48 | Rehearsal log |

## 2. Non-functional requirements

The brief doesn't list these as a table; they follow from "natural voice conversation", "reliability", "scalable", "think about the end user", "commercial practicality" and the data rules.

| ID | Requirement | Target | Design element | Issues | Verified by |
|---|---|---|---|---|---|
| NFR-01 | **Response latency** (sounds like a rep, not an IVR) | End of retailer speech → first agent audio: p50 < 1.5 s, p95 < 2.5 s | Streaming STT→LLM→TTS, Flash-class model, short prompts, acknowledgement while a tool is slow | #34 | Per-turn latency log over ≥ 10 calls |
| NFR-02 | **Barge-in** | Agent stops speaking within ~300 ms | Pipecat VAD + interruption | #32 | Recorded test |
| NFR-03 | **Order correctness** | 0 orders above stock, without read-back + explicit yes, with an out-of-stock SKU, or with a non-billing price | Rules in tools (D-02) | #18, #19, #21, #25, #31 | Scenario suite plus property tests |
| NFR-04 | **Reliability** | 25 scenarios (19 + 6 surprise) pass 3 consecutive runs | Eval harness | #31 | `docs/eval_report.md` |
| NFR-05 | **Graceful degradation** | An LLM/STT/TTS timeout, 429 or outage never loses a cart or creates a partial order. The agent apologises, offers a callback and logs the failure | Timeouts, retry with backoff, failure → callback event | **#51**, #24 | Fault-injection tests |
| NFR-06 | **Privacy** | No history before identity is confirmed; no other retailer's data in context; API keys never committed; contact IDs masked in logs | Two-view brief; `.env`; log masking | #17, #25, #36 | CS15; secret scan; log check |
| NFR-07 | **Compliance and responsible AI** | DNC honoured at planning *and* dialling; calls only in the preferred window unless overridden; calls simulated; the agent never claims to be human and answers honestly if asked | Planner + dialler checks; persona rule | #12, #38, #26 | `tests/test_planner.py` + `tests/test_dialler.py` (DNC refused even with override; window override logged); "are you a robot?" test |
| NFR-08 | **Auditability** | Every order traceable to its transcript, cart history, read-back version and confirmation utterance | call_id links; cart change history | #18, #22, #36 | Order JSON fields; transcript lookup |
| NFR-09 | **Interoperability** | OMS JSON Schema, OpenAPI docs, idempotent posting | FastAPI + JSON Schema | #22 | Schema test; duplicate-post test |
| NFR-10 | **Scalability** (prototype design that extends to 5 lakh calls a day) | Per-call session state, no globals; ≥ 3 concurrent sessions without cross-talk; documented path to ~6–8k concurrent calls | Session objects; scale plan | #24, #44 | Concurrent-session test; scale doc |
| NFR-11 | **Language coverage** | All 10 dataset languages handled; any vendor gap has a tested, documented fallback | Explicit language codes; per-language voice; fallback policy | #27, #33, **#52**, #41 | Coverage table + sweep results |
| NFR-12 | **Retailer experience** | Agent turns ≤ 25 words on average; one question per turn; a normal order call ≤ 3 minutes (median); at most one cross-sell; "no" respected | Persona prompt; cross-sell limit | #26, #15, #42 | Transcript metrics |
| NFR-13 | **Cost efficiency** | Cost per call and per order measured (tokens, STT/TTS seconds) and projected at scale | Usage metering | #42, #44 | Metrics report |
| NFR-14 | **Maintainability** | Business-rule parameters in config; LLM behind a provider interface; unit tests per module | `config/business_rules.yaml`; provider interface | #12, #24 | Code review; tests |
| NFR-15 | **Observability** | Per-call JSONL log of turns, tool calls, latency and errors | Orchestrator logging | #24, #34 | Log inspection |
| NFR-16 | **Reproducibility** | Clean checkout to a running demo in ≤ 15 minutes with the README | Setup docs, `.env.example` | #9, #48 | Fresh-clone test |
| NFR-17 | **Rate-limit resilience** (free-tier keys) | 429s retried with backoff; test suite throttled | Provider layer | #24, #51 | Fault-injection test |

## 3. Constraints honoured
C1–C10 are listed in [DECISIONS.md](DECISIONS.md). The requirement-specific ones: calls are simulated (C2), stock cap at the mapped distributor (C3), billing price (C4), explicit confirmation (C5), all 10 languages (C6).

## 4. Gaps found in the 2026-12-09 audit and how they were closed

| Gap | Requirement | Fix |
|---|---|---|
| The agent asked about stock but never used the retailer's answer | FR-04 | `note_shelf_stock` tool; suggestion adjusted (#14, #25, #26) |
| No story for product, price and pack-size Q&A, or for refusing to invent facts | FR-09 | New story **#49**; hallucination guard added to #31 |
| Objection handling missing (named in the functional table) | FR-18 | New story **#50** |
| No behaviour defined for API failures mid-call | NFR-05 | New story **#51** |
| The 10-language sweep was a stretch goal, but language adaptation is a functional requirement | FR-03, NFR-11 | #41 is no longer a stretch goal; new Day-1 language-coverage spike **#52**; #27 and #33 now cover all 10 languages |
| Vendor fact: short Assamese is often detected as Bengali; Assamese TTS not confirmed | NFR-11 | Explicit language codes (#33); fallback chosen and tested in #52 |
| Stock could change between adding an item and confirming | FR-07 | `confirm_order` re-validates stock (#18, #25) |
| Retailer identification "using supplied data" wasn't explicit | FR-02 | Dial by `Synthetic_Contact_ID` → lookup (#38) |
| Calling window enforced only at planning | NFR-07 | Dialler enforces it too (#38) |
| No rule for being asked "are you a robot?" | NFR-07 | Honest-AI rule (#26) |
| Concurrency and session isolation untested | NFR-10 | Concurrent-session test (#24) |
| Business-rule parameters could be hard-coded | NFR-14 | Config file (#12) |
| Cost per call and call duration not measured | NFR-12, NFR-13 | Added to the metrics story (#42) |

## 5. Not required, and therefore not a compromise
- **Real telephony** (#37): the brief requires calls to be simulated or consent-based. Simulation fully meets it; telephony stays a stretch goal.
- **ML-trained recommendations**: the brief asks for recommendations from buying patterns and an explanation of the logic. Explainable rules meet both (D-12).
