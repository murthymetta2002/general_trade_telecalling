# Business Logic: How the Agent Decides

Deliverable C. This page explains the five decisions the brief asks about: **when to call, what to recommend, how much, when to cross-sell, and when to escalate**.

Every rule is deterministic code with unit tests. Every parameter lives in [`config/business_rules.yaml`](../config/business_rules.yaml), so sales leadership can tune the agent without a code change. The worked examples use real retailers from the synthetic dataset and were produced by running the code.

**Business date:** all recency maths use **2026-11-20**, the inventory snapshot date. `Days_Since_Last_Order` in the data is computed from this date (D-13).

---

## 1. When to call a retailer
Code: [`gtt/brain/planner.py`](../gtt/brain/planner.py) · Story #12

```
days_since     = days since the retailer's most recent order (any SKU)
due_ratio      = days_since / Purchase_Frequency_Days
in_stock_share = share of the retailer's 10 usual SKUs in stock at their mapped distributor
priority       = due_ratio x Typical_Order_Value x in_stock_share
```

| Rule | Why |
|---|---|
| Never call `Do_Not_Call = Yes` (R001, R025, R082), or anyone who asked during a call not to be called again | Compliance. Checked twice: at planning and again at dial time |
| Call when `due_ratio >= 0.8` | Reach the retailer just before their usual reorder, not after a competitor has filled the shelf |
| Rank by `priority` | The most overdue, most valuable, most fulfillable calls go first |
| Multiply by `in_stock_share` | Calling a retailer whose usual items are out of stock wastes the call and the relationship |
| Call inside `Preferred_Calling_Window` | Retailers answer when it suits them (the brief's "not always available" problem) |
| Requested callbacks rank first, at the requested time | A promise made on a call is kept |
| After a no-answer, retry in a **different** window; at most 3 attempts | Fewer wasted dials; no harassment |

**Worked example (top of the 2026-11-20 plan, 31 calls planned):**

| Rank | Retailer | Last order | Cycle | due_ratio | Typical value | In stock | Priority | Window |
|---|---|---|---|---|---|---|---|---|
| 1 | R080 Krishna Provision Store (Assamese) | 16 days ago | 5 days | 3.20 | ₹13,413 | 100% | 42,922 | 15:00–17:00 |
| 2 | R011 Ganesh Traders (Tamil) | 11 days ago | 5 days | 2.20 | ₹16,449 | 80% | 28,950 | 17:00–19:00 |
| 3 | R062 Ganesh Provision Store (Hindi) | 10 days ago | 6 days | 1.67 | ₹17,515 | 90% | 26,278 | 17:00–19:00 |

Every planned call carries reason codes (`DUE_BY_CYCLE`, `DUE_SOON`, `CALLBACK_REQUESTED`, `HIGH_VALUE`, `LOW_STOCK_SHARE`, `RETRY_n`), so a supervisor can see *why* a retailer is on today's list.

---

## 2. What products to recommend
Code: [`gtt/brain/recommend.py`](../gtt/brain/recommend.py) · Story #13

For each of the retailer's usual SKUs:

```
days_cover = 30 x last_qty / avg_monthly_qty      # how long the last order should have lasted
due_ratio  = days_since_last_order / days_cover   # > 1 means they have probably run out
score      = due_ratio x avg_monthly_qty x billing_price
```

- The agent brings up the **top 3** by score. A normal order is a subset of the retailer's range: typical order value is about 2.5× lower than the sum of all last orders (DQ-08).
- **Only SKUs in stock at the retailer's mapped distributor** are recommended.
- A usual SKU that is out of stock gets **one in-stock alternative**. The same product in another pack size is preferred (Saffola Oats 500 g → 1 kg), then the same brand and category at the closest price.
- If the retailer says an item is running low, its score is boosted ×1.5 and it is treated as due.

**Worked example: R003 Friends Provisions (Hindi, D001)**

| SKU | Last qty | Monthly | Days since | due_ratio | Score | Notes |
|---|---|---|---|---|---|---|
| Saffola Oats 1 kg | 7 | 10 | 33 | 1.57 | 4,399 | Due |
| Saffola Oats 500 g | 15 | 16 | 38 | 1.35 | 3,286 | Due; distributor low stock |
| Parachute 500 ml | 6 | 12 | 22 | 1.47 | 3,098 | Due |

The agent opens personally: *"Pichhli baar aapne Saffola Oats 1 kg ke 7 liye the…"* ("Last time you took 7 of Saffola Oats 1 kg…").

---

## 3. How much to recommend
Code: [`gtt/brain/quantity.py`](../gtt/brain/quantity.py) · Story #14

```
need       = round(avg_monthly_qty x Purchase_Frequency_Days / 30)   # enough until the next usual order
need      -= units the retailer says are still on the shelf
suggestion = clamp(need, MOQ, available stock at the mapped distributor)
```

- **Never above available stock.** This is a property test over all 1,000 retailer × SKU pairs.
- If stock caps the suggestion, the agent says so: *"Only 6 are available right now."*
- The agent quotes **last quantity** for familiarity and **suggests** the cycle-based quantity.

| Example | Calculation | Suggestion |
|---|---|---|
| R003, Saffola Oats 1 kg | 10/month × 12-day cycle / 30 = 4 | **4** (last time 7) |
| Same, retailer says "1 bacha hai" (1 left) | 4 − 1 | **3** |
| R010, Saffola Active 1 L | need 7, distributor has 6 | **6**, capped by stock |

---

## 4. When to cross-sell
Code: [`gtt/brain/cross_sell.py`](../gtt/brain/cross_sell.py) · Story #15

**When**, all of:
- the core order has at least one item;
- no cross-sell has been made yet in this call (**max one**);
- no complaint, "busy" signal or refusal in this call;
- the retailer's tag is not "No clear opportunity".

**What**, in order:
1. **Trade-up** (Parachute 200 ml → 500 ml) when tagged and the smaller pack is bought.
2. **The tagged product.** "Top-up" if the retailer already buys it, at the quantity suggestion. "Introduce" if never bought, at a trial quantity of 2.
3. **A preferred brand never bought**, introduced with the lowest-priced in-stock SKU.

The candidate must be in stock and not already in the cart. The agent offers it once and accepts "no" at once.

**Worked example:** R005 orders Parachute 500 ml. Their tag is "Saffola Gold replenishment" and they buy Saffola Gold 1 L, so the agent suggests a **Saffola Gold 1 L top-up of 7** (13 in stock).

**Why so restrained:** cross-sell tags often name products the retailer already buys (DQ-06), and a pushy agent costs more in goodwill than one extra line earns.

---

## 5. When to escalate to a human
Code: [`gtt/brain/escalation.py`](../gtt/brain/escalation.py) · Story #16

| Signal | Escalate | Event | Priority | Agent action | Guidance |
|---|---|---|---|---|---|
| HUMAN_REQUEST | yes | ESCALATION | HIGH | OFFER_HUMAN_CALLBACK_NOW | Never obstruct. Agree immediately, ask a convenient time, schedule the callback. |
| COMPLAINT | yes | COMPLAINT | HIGH | ACKNOWLEDGE_CAPTURE_ESCALATE | Apologise, capture what went wrong (which order, which item, what quantity), log it, tell the retailer a representative will follow up. Continue with today's order only if they want to. |
| DISCOUNT_REQUEST | yes | DISCOUNT_REQUEST | MEDIUM | DECLINE_AND_LOG | Say you cannot offer extra discounts on this call; note the request for the sales team. Never promise or imply a discount. |
| CREDIT_OR_SCHEME | yes | ESCALATION | MEDIUM | DEFER_TO_REPRESENTATIVE | Do not discuss credit or schemes. Offer a callback from the sales representative. |
| CLARIFICATION_FAILED (2nd time, same item) | yes | ESCALATION | LOW | SKIP_ITEM_AND_FLAG | After repeated failed clarification, do not guess. Leave the item out and tell the retailer a representative will confirm it. |
| LOW_ASR_CONFIDENCE (2nd time) | yes | ESCALATION | LOW | SKIP_ITEM_AND_FLAG | Repeated unclear audio on the same item: do not guess the SKU or quantity. |
| ABUSIVE_OR_DISTRESSED | yes | ESCALATION | HIGH | END_CALL_POLITELY | Stay calm, do not argue, close politely and flag for a human. |
| ORDER_VALUE_HIGH (> 3× typical) | no | ORDER_FLAG | MEDIUM | RECONFIRM_THEN_FLAG | Read back the total and ask once more before confirming; the order is flagged for review. |
| QUANTITY_SPIKE (> 5× last order) | no | — | LOW | CONFIRM_QUANTITY | Repeat the quantity back and ask for confirmation before adding the item. |
| OUT_OF_SCOPE | yes | INFO_REQUEST | LOW | ADMIT_AND_DEFER | Say you don't have that information; offer to have the sales representative follow up. |
| DELIVERY_ISSUE | yes | ESCALATION | MEDIUM | ACKNOWLEDGE_CAPTURE_ESCALATE | Acknowledge, capture details, escalate to the distributor relationship owner. Never promise a delivery date. |

This table is generated from the code (`policy_table_markdown()`), so the document cannot drift from what the agent does.

---

## Guardrails behind every decision
These rules are enforced in tool code, never left to the language model (D-02):
- Purchase history is disclosed only after the person confirms they are from the shop (CS15).
- An order line can never exceed stock at the mapped distributor. Out-of-stock items come back with an alternative.
- Boxes, cartons and vague amounts are always clarified; the agent never assumes a conversion (D-20).
- An order is placed only after a full read-back of the current version and the retailer's own "yes", with no negation (D-21).
- No tool can change a price or apply a discount.
