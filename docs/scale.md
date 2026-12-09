# Scaling to 5 Lakh Outlets a Day

Deliverable B, part 2. This page covers what it takes to go from a 100-retailer prototype to **500,000 outlet calls a day**: capacity, cost per call and per order, the architecture changes, and a phased rollout with go/no-go gates.

All numbers come from [`scripts/cost_model.py`](../scripts/cost_model.py). Change an assumption there and re-run `python scripts/cost_model.py`. Prices are public list prices checked on 2026-12-09 (sources at the end). Enterprise volume pricing will be lower, so treat the base case as a ceiling.

## 1. Capacity

### Load
| Quantity | Value | How |
|---|---|---|
| Outlets planned per day | 500,000 | target |
| Dial attempts | 650,000 | × 1.3 attempts per outlet |
| Connected calls | 350,000 | × 70% connect rate |
| Connected call-minutes | 1,050,000 | × 3.0 min |
| Average concurrent calls | 2,188 | minutes ÷ 8 h × 60 |
| Peak concurrent calls (17:00–19:00) | 3,500 | 40% of calls in a 2 h window |
| Peak LLM requests per second | 467 | 24 model calls per call |
| Peak LLM input tokens per second | 2.8 M | 6,000 tokens per request |

**Reading the numbers**
- The early outline in PLAN.md (about 1.5 M call-minutes, 6–8k peak) assumed every planned outlet connects. With a 70% connect rate the model gives 1.05 M connected minutes and a 3,500 average in the peak window.
- **Provision for about 7,000 concurrent calls**, twice the computed peak. This leaves room for bursts at the start of each window, retries, and days when the connect rate is higher.
- The calling day is 8 hours, the four windows in the data. 40% of retailers prefer 17:00–19:00 (dataset), so the evening window sets the capacity. The planner can **flatten the peak**: retailers whose window is "evening" but who also answer at 15:00–17:00 can be moved earlier. That is a measurable experiment, not an assumption.
- **The LLM is the tightest constraint.** About 2.8 M input tokens per second at peak needs provisioned or enterprise throughput. A free or default-tier quota is out of the question. Prompt caching (the persona, tool schemas and price list are identical across calls) cuts both cost and token load.

### Per concurrent call
| Resource | Per call | At 7,000 concurrent |
|---|---|---|
| Voice worker (Pipecat: VAD, audio, orchestration) | ~0.25 vCPU, ~150 MB | ~1,750 vCPU across autoscaled pods |
| STT streams | 1 | 7,000 concurrent streams (vendor quota to negotiate) |
| TTS requests | ~1 every 6 s | ~1,200/s |
| Telephony channels | 1 | 7,000 SIP channels across trunks and regions |

## 2. Cost per call and per order

### Cost per connected call (list prices)
| Component | ₹ per call | Basis |
|---|---|---|
| Telephony | 2.70 | ₹0.9/min × 3.0 min |
| Speech-to-text | 1.50 | ₹30/hour × 3.0 min |
| Text-to-speech | 4.50 | 1,500 chars at ₹30/10K |
| LLM | 4.59 | 24 requests × 6,000 in / 150 out tokens, no caching |
| Infrastructure | 0.30 | estimate |
| **Total per connected call** | **13.59** | |
| **Per confirmed order** | **22.66** | ÷ 60% order rate |
| Per day | ₹47.6 lakh | 210,000 orders |

Unanswered dials cost almost nothing: outbound pulses are billed from answer, and no speech or LLM runs.

### Sensitivity: what moves cost per order
| Scenario | ₹ per call | ₹ per order |
|---|---|---|
| Base (list prices, no caching) | 13.59 | 22.66 |
| Prompt caching on 80% of input tokens | 10.86 | 18.09 |
| + Bulbul v4 Flash TTS (₹10/10K) | 7.86 | 13.09 |
| + telephony negotiated to ₹0.50/min | 6.66 | 11.09 |
| Pessimistic: 4 min calls, 40% order rate | 16.52 | 41.31 |

### Human telecaller baseline
| Quantity | Value |
|---|---|
| Cost per connected call | ₹15.62 (₹30,000/month, 80 calls/day, 24 days) |
| Cost per order | ₹26.04 (same order rate) |
| Telecallers needed for the same volume | 4,375 |

**What this says, honestly**
- At list prices, an AI call costs about the same as a human one (₹13.6 vs ₹15.6). The economics come from three things, not raw cost per call:
  - **Levers that are ours to pull**: caching, a cheaper TTS tier and negotiated telephony take it to about ₹6.7 per call, roughly 2.3× cheaper.
  - **Elastic capacity**: no 4,375-person hiring and training pipeline, and calls exactly in each retailer's window.
  - **Consistency**: every call checks stock, recommends what's due and captures a clean order. The value is in order size and fill rate; see the impact assessment (#46).
- **Track cost per order, not per call.** The pessimistic row shows that a falling order rate hurts more than any vendor price, so conversion is the first metric to watch.

**Key assumptions**
- 70% connect rate.
- 3-minute connected calls.
- 60% of connected calls end in an order.
- 12 retailer turns per call.
- 6,000-token prompts.
- ₹88 per US dollar.

Each one is a variable in the script, and the pilot replaces each with a measurement.

## 3. Architecture changes from prototype to production

| Area | Prototype | At 5 lakh a day |
|---|---|---|
| Telephony | Browser WebRTC, simulated | Indian CPaaS (Exotel, Plivo, Ozonetel) or own SIP trunks. Numbers registered on **DLT/TRAI**. Calling-hour rules and DND scrubbing against the national registry. Multiple carriers for failover |
| Voice workers | One process | Stateless Pipecat workers on Kubernetes, **autoscaled on the dial-queue depth** and per-window schedule. Pre-warmed before 17:00 |
| Dialler | `gtt/dialler.py` gate | Same gate as a service. Pacing per carrier and region; retry scheduling in a queue (e.g. SQS or Kafka) |
| STT and TTS | Sarvam API | Sarvam at committed volume, plus a second vendor per language for failover. At this volume, evaluate **self-hosted Indic models** on GPUs, at a fixed cost per GPU-hour |
| LLM | Gemini Flash, free tier | Provisioned throughput, prompt caching, **model routing**: a small, fast model for routine turns; a larger model only for complaints, ambiguity and escalations. Tool-call contracts unchanged |
| Data | SQLite from Excel | Postgres for retailers, orders and events; Redis for live sessions and stock reservations. **Live stock feed from the DMS** instead of a daily snapshot. Stock reserved at confirmation so two calls cannot sell the same units |
| OMS | `POST /orders` + JSON export | Same contract, published to an event stream; the DMS/OMS consumes it. The idempotency key (`call_id`) already prevents duplicates |
| Observability | JSONL call logs | Per-call traces (latency per stage, tool errors, ASR confidence), dashboards for connect, order and escalation rates per region and language. Alert on drops. Sampled recordings with consent |
| Quality | Offline scenario suite | The same suite runs on every prompt or model change (CI gate). Weekly human review of a sample of calls per language. A/B tests through the provider interface |
| Escalations | Events table | Queue into the sales team's CRM with SLA timers; human callbacks scheduled in the retailer's window |

## 4. Phased rollout with go/no-go gates

| Phase | Scope | Duration | Go to next phase when |
|---|---|---|---|
| 0. Shadow | 1 distributor, ~1,000 outlets. AI calls, a human listens and can take over | 2 weeks | Order accuracy ≥ 99% (lines match what the retailer said); zero orders above stock; zero DNC breaches |
| 1. Pilot | 1 distributor, AI alone, **A/B against human telecallers** on matched outlets | 4 weeks | Order rate within 5 points of human; average order value ≥ human; complaint rate ≤ human; p95 response latency ≤ 1.5 s |
| 2. Region | ~25,000 outlets, 2–3 languages | 6 weeks | Cost per order below the human baseline; escalation SLA met ≥ 95%; per-language accuracy ≥ 97% |
| 3. State | ~1 lakh outlets | 8 weeks | Same metrics stable at 4× volume; carrier and vendor failover tested in production |
| 4. National | 5 lakh outlets a day, all 10 languages | ongoing | Monthly review; new languages enter through phase 0 |

**Stop rules at any phase:** a DNC breach, an order placed above stock, or a sustained rise in complaints pauses that cohort until the cause is fixed.

## 5. Risks at scale

| Risk | Mitigation |
|---|---|
| LLM quota or outage in the evening peak | Provisioned throughput; second provider behind the same interface; the **rule-based agent** (no LLM, zero tokens, D-30) takes routine reorder calls when the LLM is unavailable; graceful degrade to a callback (already built) |
| Stock changes between the snapshot and the call | Live DMS feed; reserve at confirmation; re-validate before confirm (already done against the snapshot) |
| Regulatory (TRAI/DLT, DND) | Registered headers, DND scrub before planning, calling windows enforced by the dialler, AI disclosure at the start of the call |
| Language quality uneven (e.g. Assamese TTS) | Per-language go/no-go; Hindi or English fallback offered, never forced |
| Retailer fatigue | Call only when due (planner); one cross-sell at most; respect "don't call" instantly |

## Sources for prices
- Sarvam API pricing: [docs.sarvam.ai/api/getting-started/pricing](https://docs.sarvam.ai/api/getting-started/pricing), [sarvam.ai/api-pricing](https://sarvam.ai/api-pricing). STT ₹30/hour; Bulbul v3 ₹30/10K characters; Bulbul v4 Flash listed at ₹1/1K characters on one page (unconfirmed).
- Gemini API pricing: [ai.google.dev/pricing](https://ai.google.dev/pricing). Gemini 2.5 Flash $0.30 / 1M input, $2.50 / 1M output, $0.03 / 1M cached input.
- Exotel billing model: [developer.exotel.com/docs/billing/pricing-model](https://developer.exotel.com/docs/billing/pricing-model) (60-second pulses from answer; rates are plan-specific). The per-minute figure of about ₹0.8–1.0 is a third-party estimate ([edesy.in comparison](https://edesy.in/ai-voice-assistant/compare/twilio-vs-exotel)), so the model uses ₹0.90 and shows ₹0.50 negotiated as a sensitivity case.
