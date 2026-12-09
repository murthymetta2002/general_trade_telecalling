# Roadmap: Prototype to Production

Deliverable E. This page covers what it takes to turn this prototype into a system Marico can run on its General Trade network. Capacity and cost are in [scale.md](scale.md); the rollout gates there (shadow → pilot → region → state → national) are the schedule this roadmap delivers into.

## Where the prototype stands

| Ready, and reusable as-is | Prototype only, must be replaced |
|---|---|
| Business rules (planner, recommender, quantity, cross-sell, escalation) in tested code with YAML config | Excel snapshot as the data source |
| Tool-enforced guardrails: stock cap, no discounts, read-back + explicit yes, identity gate, DNC | Simulated calls (browser WebRTC) |
| Versioned cart and a schema-validated, idempotent order record (the OMS contract) | SQLite, single process |
| Event model for callbacks, complaints, escalations, DNC, insights, no-answer | Events stored, not routed to people |
| Scenario-based evaluation with final-state checks | Synthetic retailers only; no real-call ground truth |

## Phases

| Phase | Timeline | Outcome | Workstreams |
|---|---|---|---|
| **P1 Integrate** | Months 0–2 | Real data in, real orders out, for one distributor | DMS/OMS integration, telephony + compliance, security baseline |
| **P2 Operate** | Months 2–4 | Pilot that people can run day to day | Complaints and escalation workflow, human-in-the-loop QA, monitoring, WhatsApp follow-up |
| **P3 Expand** | Months 4–8 | Region and state scale; commercial features | Schemes and credit, returns, more languages, model routing and self-hosting |
| **P4 Learn** | Months 6–12 | Recommendations that improve from outcomes | Learning recommender, uplift-tested cross-sell, continuous evaluation |

## Workstreams

### 1. DMS and OMS integration (P1)
- **Read:** retailer master, distributor mapping, price list and live stock from the DMS. Stock must be at most minutes old in the calling window, not a daily snapshot.
- **Write:** publish the order record as-is (`schemas/order.schema.json`); `call_id` is the idempotency key. Add order acknowledgement and status (accepted, partially fulfilled, delivered) flowing back, so the next call can mention it.
- **Stock reservation:** reserve at confirmation and release if the distributor rejects, so two simultaneous calls cannot sell the same units.
- **Dependency:** API access from the DMS vendor and the distributors. This is the longest lead time, so start it in week 1.

### 2. Consent, DLT and compliance (P1)
- Registered telemarketing headers and DLT templates under TRAI rules. Scrub against the national DND registry before planning, and keep our own DNC list (already enforced by the planner and dialler).
- Calling-hour rules enforced by the dialler (already present as calling windows).
- **DPDP Act 2023:** consent to call and record, purpose limitation, retention limits, and a way for the retailer to ask for deletion.
- Disclosure: the agent says it is an AI at the start of the call and if asked (already a persona rule).

### 3. Security and PII (P1)
- Secrets in a vault; no keys on developer machines; separate environments.
- Encrypt contact numbers at rest; mask them in logs (already done for contact IDs) and in transcripts.
- Recordings and transcripts in-region, with access logging and role-based access for QA and sales.
- Vendor DPAs with the speech and LLM providers, including no training on Marico call data.

### 4. Complaints, escalations and returns (P2–P3)
- Route events (today stored in `events`) into the sales team's CRM as tickets, with an owner, SLA timer and status back to the agent ("your complaint from Tuesday is being handled").
- Human callback booking in the retailer's window, with a sales representative's calendar.
- **Returns (P3):** capture damaged or expired stock reports as structured lines (SKU, quantity, batch if known); the distributor approves. The agent never promises a credit.

### 5. Schemes and credit (P3)
- Read active trade schemes per retailer segment from the scheme engine. The agent may **state** an approved scheme ("buy 10 get 1 this month") but never invent one. The same tool-guardrail pattern as pricing applies.
- Credit limit and outstanding balance from the DMS. An order over the limit goes to the representative for approval instead of being refused on the call.
- Until this exists, the prototype logs discount and credit requests as events and defers to a human (current behaviour).

### 6. WhatsApp follow-up (P2)
- After a confirmed order, send a WhatsApp summary (lines, quantities, total, order ID) through an approved template. This gives the retailer a written record and catches mishearings.
- The retailer can reply "change" to trigger a callback, or "ok" as a second confirmation.
- Later: catalogue cards for the cross-sell item, and a self-serve reorder button for retailers who prefer not to talk.

### 7. Human-in-the-loop QA (P2)
- Phase-0 shadow mode: a human listens live and can take over (see scale.md).
- After shadow: sample calls per language per week for review against a rubric (order accuracy, clarification quality, politeness, compliance). Low-confidence calls are always sampled: ASR confidence, repeated clarifications, escalations.
- Reviewed calls become **new scenario cards** in the eval suite, so every mistake becomes a regression test.

### 8. Monitoring (P2)
- Per stage: latency (STT, LLM, TTS, end-to-end), error and timeout rates, degrade-to-callback rate.
- Business, by region, language and distributor: connect rate, order rate, average order value vs typical, cross-sell acceptance, escalation and complaint rate, DNC requests.
- Alerts on drops against a rolling baseline; a kill switch per cohort (the stop rules in scale.md).

### 9. Model and prompt evaluation (P2 onward)
- Every prompt, model or rule change runs the scenario suite (`pytest -m live`) in CI, plus a multilingual sweep, before release. Releases are versioned (`PROMPT_VERSION` is already logged per call).
- A/B tests through the provider interface; roll out by cohort.
- **Model routing (P3):** a small fast model for routine turns, a larger one for complaints, ambiguity and escalations; route on the detected signal.
- **Speech (P3):** a per-language word-error rate on Marico SKU names and numbers; custom vocabulary or fine-tuning where it is weak; evaluate self-hosted Indic models at volume.

### 10. Learning recommendations (P4)
- Today the rules are explainable but fixed (D-12). Once there are outcomes (offered vs accepted, quantity suggested vs ordered, sell-through from the DMS):
  - Learn the **reorder interval** per retailer × SKU from order history, replacing the `30 × last ÷ avg` estimate.
  - Learn **quantity**: predict the accepted quantity, still clamped to stock and MOQ in code.
  - Treat **cross-sell** as an uplift problem (does offering it raise the order?), tested with a holdout group, not just acceptance rate.
- Keep the rules as the fallback and the explanation layer: the agent still says *why* ("you usually take 10 a month").

## Dependencies

```mermaid
flowchart LR
    DMS["DMS/OMS API access"] --> INT["1. Integration"]
    DLT["DLT registration"] --> TEL["2. Telephony + compliance"]
    INT --> PILOT["Pilot (scale.md phase 1)"]
    TEL --> PILOT
    SEC["3. Security baseline"] --> PILOT
    PILOT --> QA["7. QA"]
    PILOT --> MON["8. Monitoring"]
    INT --> WA["6. WhatsApp"]
    INT --> SCH["5. Schemes and credit"]
    QA --> EVAL["9. Evaluation"]
    MON --> LEARN["10. Learning recommendations"]
    INT --> LEARN
```

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| DMS integration slower than planned | Pilot slips; stale stock means orders that can't be filled | Start in week 1; pilot with one distributor whose DMS has an API; nightly sync plus reservation as a stop-gap |
| Retailer trust: "I don't want to talk to a machine" | Low connect and order rates | Disclose AI honestly; instant human handover; WhatsApp summary; measure by cohort and keep humans for retailers who opt out |
| Mishearing a SKU or quantity | Wrong orders, returns | Read-back + explicit yes (built); WhatsApp written confirmation; ASR-confidence clarification; QA sampling |
| Regulatory change (TRAI, DPDP rules) | Calls paused | Compliance owner; rules in the dialler config; consent records |
| Vendor dependence (speech, LLM) | Outage or price change | Provider interfaces already in place; the rule-based agent runs every call flow with no LLM (D-30); second vendor per layer; self-hosting option at scale |
| Field sales sees the agent as a threat | Low adoption, escalations ignored | Position as handling routine reorders so representatives spend time on new outlets, schemes and problem calls; share the insight events with them |
| Learned recommendations push volume and hurt the retailer | Overstock, returns, lost goodwill | Clamp to cycle-based need; holdout tests on sell-through, not just order size |
