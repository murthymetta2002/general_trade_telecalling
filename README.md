# Marico Mitra: an AI sales agent that takes orders from General Trade retailers by phone

Marico Mitra calls a General Trade retailer and talks in the shop's own language. It reminds the shopkeeper what they bought last time and suggests what is due. It checks distributor stock, takes the order, reads it back, and places it only after a clear "yes". It speaks 10 Indian languages and English.


**Live demo:** https://murthymetta2002.github.io/general_trade_telecalling/
Open it in **Chrome or Edge** on a laptop and allow the microphone. Nothing to install.

**Slides:** [Solution Presentation](https://drive.google.com/file/d/1gDdyS8DbRWMqgQEVFuyq71U1hSct1Egz/view?usp=sharing) and [Scalability Approach](https://drive.google.com/file/d/1RpO_ypLLZT35mUEJ4dcN9KTqITxZZ_h_/view?usp=sharing).
---

## 1. The brief

Marico reaches retailers through telecallers and sales reps. The brief names the limits of that model:

- a person can only make so many calls a day;
- shops are often busy when called;
- calls stay transactional;
- languages change from region to region;
- cross-sell chances are missed.

The task: build an agent that calls a retailer, understands what the shop needs, recommends Marico products from its purchase history, and captures a confirmed order in a natural voice conversation. It should feel like a sales rep, not an IVR. It must use the supplied synthetic workbook (retailers, products, purchase history, distributor stock, preferences, call scenarios).

## 2. What we built, against each requirement

| The brief asks for | How Marico Mitra does it | Where to see it |
|---|---|---|
| Two-way voice | Speaks each line aloud and listens through the mic. Hands-free like a phone call: after it speaks, the mic opens by itself | Call screen, 🎤 |
| Identify the retailer | Opens by asking for the shop by name from Retailer_Master. If it is the wrong number, it ends without saying anything about the shop | Call screen |
| Retailer's language | Opens in Preferred_Language (Hindi, Tamil, Telugu, Kannada, Malayalam, Marathi, Gujarati, Bengali, Odia, Assamese). Switches when asked ("Can we speak in English?") and keeps the order | Language menu, any call |
| Personalisation | Opens with what this shop bought last time. Answers "what did I buy last time?" and "what should I order?" from its own history | Pre-call tab |
| Product discovery | Knows all 20 SKUs: pack sizes, billing price, MRP and the shopkeeper's margin per piece | Ask "Saffola ka rate kya hai?" |
| Recommendations | Suggests the products that are due (time since the last order ≥ 80% of the shop's buying cycle). On request it also says what sells in the shop's city and what similar shops keep | Pre-call tab |
| Inventory awareness | Checks the shop's own distributor before every suggestion and every order line. Out of stock: offers an in-stock alternative. Low stock: offers what is there | Tool log tab |
| Order capture | Understands products, sizes and colloquial quantities ("500 ml ke 15 aur 200 ml ke 10", "do darjan", "bada wala", "10 litre" = ten 1-litre packs) | Order tab |
| Order validation | Every line goes through code checks: real SKU, whole pieces, never above stock | Tool log tab |
| Read-back and confirmation | Reads back the full order and total. Places it only after a clear yes. Any change means a new read-back | Call screen |
| Structured record | JSON order: retailer, distributor, SKU lines, quantity, price, value, status. Also callbacks, complaints, discount asks and market notes. A confirmed order is posted to a stand-in for the distributor's order system (a database table behind the Worker), which returns a receipt number | Record tab (copy or download), Manager tab |
| Exceptions and escalation | Handles busy (books a callback), complaints (logged, call continues), "talk to a person" (hands over at once), do-not-call (flag set at once), discount asks (never granted, passed to the sales officer), and "not understood" (asks twice, then books a callback instead of looping) | Review tab |

Beyond the list:

- a **call list** ranked by who to call first;
- a **Manager** tab: orders received by the distributor's system, today's calls by calling window, distributor stock that will run short, and what retailers said;
- **memory across calls**: the next call to a shop opens with its last complaint or the callback it asked for (kept in the browser for the demo).

### The six surprise scenarios from the brief

All six work in Rules mode (no AI) and are covered by the tests. Example lines for a Hindi shop:

| Scenario | What the shopkeeper says | What the agent does |
|---|---|---|
| Hindi → English | "Can we speak in English?" | Switches to English and asks its open question again; the order is kept |
| Out-of-stock product | "Saffola Gold 1 litre 5 bhej do" (out of stock at D005) | Says it is out of stock at the distributor and offers Saffola Active 1 litre instead |
| Complaint about a past order | "Pichli baar galat maal aaya tha" | Apologises, logs the complaint for the sales officer, goes back to the order |
| Quantity changed midway | "Parachute 500 ml 15" … "nahi, 20 kar do" | Changes the line to 20 and reads back the new order |
| "10 boxes" instead of pieces | "Parachute 500 ml 10 box bhej do" | The data has no pieces-per-box, so it asks how many pieces rather than guessing |
| Refuses, agrees to a callback | "Abhi order nahi, kal shaam ko call karna" | Books the callback for tomorrow evening, no push, ends politely |

## 3. Try it (two minutes)

1. Open the demo. The left side is **today's call list**, highest priority first. Do-not-call shops are at the bottom and cannot be called.
2. Pick a shop and press **📞 Call**. Marico Mitra speaks first.
3. Reply as the shopkeeper. You can speak (hands-free), type, or tap a quick reply under the box. Quick replies change with the question being asked. Lines in Indian languages show their English meaning underneath.
4. Watch the right side:
   - **Order**: the order as it builds.
   - **Pre-call**: why this shop, what and how much to offer.
   - **Tool log**: every check the code ran.
   - **Record**: the final JSON, with the distributor system's receipt.
   - **Review**: this call.
   - **Manager**: the day's picture.
   - **Tests**: runs the workbook scenarios in the browser.

Example call (the brief's sample, on shop **R042 Balaji Provisions**, Hindi):
`haan boliye` → `parachute ka stock thoda kam hai` → `500 ml ke 15 aur 200 ml ke 10 de dijiye` → `haan saffola gold bhi bhej do 10 litre` → `haan` → `bas` → `haan` → `haan`.
Saffola Gold is out of stock at this shop's distributor, so the agent offers 10 × Saffola Active 1 litre instead. Before closing, it reminds the shop of another product it usually takes, then reads back and places the order.

**Modes** (top right):
- **Auto** (default): the word lists first; the AI is asked only when they are unsure.
- **Rules**: no AI at all; needs no API keys.
- **AI**: the AI reads every sentence.

The status shows `AI: on` when the AI service is reachable.

## 4. How it works

```mermaid
flowchart LR
  subgraph Browser["Browser (GitHub Pages, free)"]
    UI["Call screen<br/>mic + speaker"] --> U["Understand<br/>word lists, or the AI"]
    U --> D["Dialogue<br/>decides the next step"]
    D --> T["Tools<br/>stock, price, read-back,<br/>confirm: rules in code"]
    T --> R["Order record<br/>(JSON)"]
    PL["Planner<br/>who to call, what, how much"] --> D
    DATA["Workbook data<br/>6 data sheets"] --> PL
    DATA --> T
  end
  subgraph Worker["Cloudflare Worker (free, holds the keys)"]
    LLM["AI: Sarvam-105b<br/>Gemini as backup"]
    TTS["Voice: Sarvam Bulbul v3<br/>Gemini voice as backup"]
    STT["Speech to text:<br/>Sarvam Saaras v3"]
    ORD["Orders table (D1)<br/>stand-in for the<br/>distributor's system"]
  end
  U -.->|unclear sentence| LLM
  UI -.->|line to speak| TTS
  UI -.->|mic audio| STT
  R -->|confirmed order| ORD
```

**The one rule: the AI understands, the code decides.**
- The AI only turns the shopkeeper's sentence into a fixed structure: intent, product codes from our list, and the quantities they said.
- Everything that matters for the order is decided by code from the workbook: price, stock, quantity, total, and when to confirm.
- The AI can also re-say the agent's scripted line in a more natural way. That version is used only if it keeps the same products and numbers; otherwise the script is spoken.
- So a wrong guess by the AI cannot create a wrong order.

**Technology stack**

| Part | What we use | If it fails |
|---|---|---|
| Voice interface | Browser call screen: mic, speaker, hands-free turn taking | Typing and quick replies always work |
| Speech to text | The browser's speech recognition (Chrome, Edge) | Sarvam Saaras v3 through the Worker |
| Text to speech | Sarvam Bulbul v3, Indian voices for every language; each line is cached, so a repeated line costs nothing | Gemini voice → the browser's own voice → same-script voice (Marathi → Hindi, Assamese → Bengali) → on-screen text |
| Language model | Sarvam-105b for understanding and natural phrasing (about 0.4 s a turn) | Gemini → the word lists, which can run a whole call alone |
| Conversation logic | `engine/dialogue.js`: a fixed order of priorities each turn (do-not-call, wrong person, busy, human > complaints and side questions > products and quantities > the open question) | — |
| Recommendation engine | `engine/planner.js`: plain arithmetic on the workbook, every suggestion explained on screen | — |
| Data integration | `scripts/build_data.py` turns the Excel workbook into `data/data.json`; a confirmed order is posted to `POST /orders` on the Worker, our stand-in for the distributor's order system: a Cloudflare D1 (SQLite) database. It checks the order against its own copy of prices, shops and stock (`worker/seed.sql`), and the idempotency key is unique, so a retried post gets the first receipt back and never makes a second order | Retried twice; if still down, the order stays in the record and the page says so |
| Hosting | GitHub Pages (page), Cloudflare Workers (keys) and D1 (orders), all free tiers. GitHub Actions runs every test before each deploy | A failing test stops the deploy |

The API keys are stored only as Worker secrets. They are never in this repository or in the browser.

**What the Worker's protection does, and what it does not.** The Worker answers only requests that carry this site's address (the `Origin` header). A browser on another website cannot fake that header, so other websites cannot spend our credit. A script can fake it, so this is not a login: anyone who copies a request can call the Worker. What limits the harm is in the Worker itself:
- every order is checked against the order system's own prices, shops and stock, and at most 2,000 new orders are taken a day;
- Sarvam voice is capped at 150,000 characters a day;
- AI understanding and speech-to-text have no cap of their own: the providers' credit is the limit, and when it runs out the page carries on with the word lists and the browser's voice;
- `GET /orders` shows anyone the latest demo orders: shop IDs and values from the synthetic data, no personal data.

There is no login because a public demo page cannot keep a secret. In production the calls run on our own servers, not in a browser: they sign every request to the order system (a key per server, or mutual TLS), the gateway is not public, and limits are set per caller.

**Design trade-offs**

| We chose | Because | What we gave up |
|---|---|---|
| The AI understands, the code decides | A wrong AI guess can never become a wrong price, quantity or order | Letting the AI place orders: freer talk, but totals nobody can prove |
| Word lists first, the AI only when unsure | Most replies are short ("haan", "15 de do"): instant, free, and works with no keys | The AI on every turn: slower, a cost per turn, and down whenever the vendor is |
| A planner of plain arithmetic | No call-outcome data exists yet, and a sales officer must see why this shop and this quantity | A learned model today. It needs labelled calls, which the pilot will produce |
| Ask instead of guess | The data has no pieces-per-box and some names fit two packs; a wrong guess is a wrong order | A few seconds more on some calls |
| A static page plus a free Cloudflare Worker | ₹0, the keys never reach the page, nothing to keep running | A paid server: no gain at prototype scale |
| Orders in Cloudflare D1 (SQLite) | Free, no server, next to the Worker, the same SQL as production | PostgreSQL now. It is the production choice (section 8) |
| Calls and follow-ups kept in the browser | No retailer conversations on a server before consent and retention rules are in place (DPDP) | A central call history. Production adds it, with consent |

## 5. Business logic: how the agent decides

**When to call.** Each shop gets a priority score from 0 to 100:

| Part | Weight | What it measures |
|---|---|---|
| Urgency | 45% | How far past its buying cycle the most overdue product is |
| Value | 30% | Likely order value against the shop's typical order |
| Stock | 15% | Share of due products the distributor can supply today |
| Cross-sell | 10% | Whether a cross-sell the history supports exists |

- Do-not-call shops score 0 and are never dialled.
- Each call is planned for the shop's preferred calling window (the Manager tab groups the day's calls by window).

**What to recommend.**
- A product is **due** once 80% of the shop's buying cycle has passed since its last order, so the call comes slightly before the shop runs out.
- The call opens with the two most overdue products in stock, and repeats last time's quantity ("same as last time?").
- Other due products come up as a reminder before closing.

**How much.**
- The shop's usual quantity is (2 × average monthly + last order) ÷ 3. It is never more than the distributor's stock.
- If stock is short, the agent offers what is there and logs the rest as a back-order. If it is out, it offers an in-stock alternative.

**When to cross-sell.**
- Only once per call, after the main order.
- Only a product the shop does not buy yet, that its own history supports, and that the distributor has.
- The quantity is a small trial (3 pieces, or 12 oats sachets).
- It gives proof from the data: the share of other shops of the same outlet type (Kirana, Mini-mart, Provision Store or General Store) that already stock it.
- A product the shopkeeper declines is never offered again in that call.
- The workbook's Cross_Sell_Opportunity label is used only when the history agrees. Many labels do not fit (see `data/DATA_NOTES.md`).

**When to escalate to a person.**
- Asks for a person: handed over at once, never blocked.
- Complaint: logged for the sales officer, and the call goes on.
- Discount or scheme: never promised, since the data has none, and passed on as a request.
- Not understood twice: a callback is booked instead of a loop.

**Rules enforced in code** (`engine/tools.js`; the dialogue and the AI can only change the order through these):
- a quantity is a whole number of pieces and never above stock;
- an order is placed only after a read-back and a clear yes;
- any change after the read-back needs a new read-back;
- one order per call;
- prices come only from the billing price in the data;
- no discounts are ever granted.

**Example order record** (from the sample call above):

```json
{
  "order_id": "ORD-R042-YUG1ZV",
  "idempotency_key": "CALL-R042-yug1zv:v4",
  "retailer_id": "R042",
  "distributor_id": "D005",
  "lines": [
    { "sku": "P001", "name": "Parachute Coconut Oil 500 ml", "qty": 15, "unit": "piece", "price": 176, "amount": 2640 },
    { "sku": "P002", "name": "Parachute Coconut Oil 200 ml", "qty": 10, "unit": "piece", "price": 84, "amount": 840 },
    { "sku": "P008", "name": "Saffola Active 1 litre", "qty": 10, "unit": "1-litre pack", "price": 156, "amount": 1560 },
    { "sku": "P018", "name": "Nihar Naturals Coconut Oil 500 ml", "qty": 17, "unit": "piece", "price": 148, "amount": 2516 }
  ],
  "total_inr": 7556,
  "status": "confirmed_pending_distributor",
  "price_basis": "Distributor_Billing_Price_INR"
}
```

## 6. Tests

```bash
node tests/run_tests.js
node tests/stress_test.js 2000
node tests/parallel_test.js
```

- `run_tests.js` runs **143 checks**:
  - the planner's numbers against the data;
  - understanding in all 10 Indian languages;
  - all 19 workbook scenarios (CS01–CS19), with the checks taken from each scenario's pass criteria;
  - 9 field calls (FC01–FC09), including the brief's sample call;
  - more asked than the distributor has: the agent offers what is there and books it only on a yes (yes, no and a new number are each tested);
  - AI-mode guards, sales behaviour, and that every line in every language is ready to be spoken.
- `stress_test.js` plays 2,000 random calls with mixed, odd and off-topic lines. After **every turn** (about 18,000) it checks that:
  - nothing crashed;
  - no line is above stock;
  - totals match billing prices;
  - an order matches what was read back;
  - a placed order never changes.
- `parallel_test.js` simulates all 97 callable shops' call sessions at the same time and takes one turn of each in turn. Each call must book exactly what it booked when run alone, every order must get its own key, and stock and prices must be unchanged (a call only reads them). It tests the engine, not phone lines: real parallel phone calls come from the telephony layer in production.

These three and the order-system test below run on every push; the site is published only if all of them pass. The Tests tab runs the same scenarios in the browser too.

The order system has its own test. It places test orders, so it runs against a local copy of the Worker and its database, never the live one; CI starts that copy on every push from `tests/wrangler.order_test.toml`. To run it yourself (Node 22 or newer):

```bash
npx wrangler d1 execute gt-orders-test --local --config tests/wrangler.order_test.toml --file worker/schema.sql -y
npx wrangler d1 execute gt-orders-test --local --config tests/wrangler.order_test.toml --file worker/seed.sql -y
npx wrangler dev --local --config tests/wrangler.order_test.toml --var ALLOWED_ORIGINS:http://localhost:8000
node tests/order_system_test.js http://localhost:8787 http://localhost:8000   # in a second terminal
```

It sends a wrong price, the wrong distributor, a bad and an unknown product code, an unknown shop and too many pieces (all refused); a good order and its retry (one receipt); two orders for the last 5 pieces at the same moment (exactly one accepted); ten orders of 1 for 3 in stock (exactly 3); and one order sent 20 times at once (one receipt, stock taken once). 14 checks.

## 7. Business impact

| Measure | How the agent moves it | How a pilot would measure it |
|---|---|---|
| Retailer engagement | Calls each shop in its own language and preferred window, with a reason to call (what is due) | Pick-up rate, completed calls, opt-outs |
| Calling productivity | Calls run in parallel; people take only the calls that need them (escalations, complaints) | Calls per day, share needing a person |
| Order conversion | Calls when the shop is due, opens with its own last order, handles "busy" with a callback instead of a lost call | Orders per connected call, against a telecaller control group |
| Average order value | Usual quantity from the shop's own run-rate, reminders for other due products, one in-stock add-on | Order value against the control group |
| Assortment penetration | Suggests products similar shops keep and this shop does not, with proof, only when in stock | Products per shop, suggestion acceptance |
| Cost per order | No paid person per call. Orders are never lost to stock or unit mistakes. Short replies and cached voice lines keep speech costs down | Call cost ÷ orders |

It also produces data a telecaller rarely records: complaints, competitor offers, discount asks, and distributor stock that will run short (111 distributor-product pairs in today's data). All of it is on the Manager tab.

## 8. Scaling to 5 lakh outlets a day

### What already scales in this build
- **Fast and cheap logic.** Understanding and deciding take about **0.4 ms a turn** on one laptop core with the word lists. Planning all 100 shops takes about 2 ms. The cost of a call is the voice and the phone line, not the logic.
- **One engine, many languages.** A language is one file of lines and words (`lang/*.js`). Adding a language does not touch the engine.
- **The same code runs in the browser and on a server.** Every engine file also runs in Node (the tests do this), so it can move to call servers unchanged.
- **Calls do not share state.** Each call is its own object that only reads the shared data. 97 call sessions simulated at once give the same orders as 97 run one by one (`tests/parallel_test.js`).
- **Serverless keys and AI.** The Worker scales with traffic, caches repeated voice lines, and steps down to a backup when a service fails or runs out of credit.
- **Orders stored once.** Confirmed orders go to one database table (`worker/schema.sql`). The Worker never trusts the page: it checks the shape and the arithmetic, then checks the order against its own copy of the masters (`worker/seed.sql`, built by `scripts/build_order_seed.js`): the shop's distributor, each line's billing price and the stock left. A wrong order is refused with the reason. The order and the stock it takes are written in one transaction, and the database itself refuses to take more stock than there is, so two calls can never take the same pieces. In the demo the stock starts again from the workbook every hour, standing in for the distributor's stock feed. The idempotency key is unique in the table, so a retry or a double send cannot create a second order. Checked on a local copy: 50 different orders sent at the same moment were all stored; one order sent 20 times at once was stored once, and all 20 replies carried the same receipt.

### What the phone version adds
| Today (prototype) | Production |
|---|---|
| Browser mic and speaker | Telephony over SIP on registered commercial-calling numbers with DND checks (TRAI rules), the same engine per call on servers |
| Call list computed in the page | A daily scheduler per region: priority, calling windows, retries, callbacks, a cap on parallel calls per distributor |
| Workbook snapshot | Live feeds from the distributor management system: stock, prices, schemes. Orders posted to its API |
| Stock checked per call | Stock held for a call while it runs, so two parallel calls cannot sell the same pieces |
| Orders in one D1 table; calls kept in the browser | The distributor management system's own order API takes the same record; calls, transcripts and follow-ups in a central database for the manager dashboard and quality review |
| Lines written for the prototype | Each language reviewed by native-speaker sales staff; speech models tuned on recorded calls |

### What if something fails

| If this fails | What happens | Where it stands |
|---|---|---|
| The AI (Sarvam) is down or slow | Gemini takes over; if that fails too, the word lists finish the call | Built. Every test runs without the AI |
| The voice is down | Gemini voice → the browser's voice → the line shown as text | Built |
| The mic is blocked, the line is noisy, or speech-to-text is down | Sarvam speech-to-text as a backup; typing and quick replies; not understood twice → a callback is booked instead of a loop | Built and tested |
| Our Worker is down | The page still runs a whole call with the word lists and the browser's voice; the order stays in the record | Built |
| The order system (database) is down | The page tries twice more (after 1.5 s and 4 s), then keeps the order in the record and says so | Built and tested |
| The same order is sent twice | The unique key returns the first receipt; no second order | Tested, 20 sends at once |
| A changed or tampered order is posted | The Worker refuses it: wrong price, wrong distributor, above stock, unknown shop or product | Tested |
| Someone scripts the Worker with a faked site address | Orders are still checked against prices and stock; daily caps on orders and voice. Not a login | Built. Production: signed server-to-server calls |
| Stock changes before the retailer says yes | Stock is checked again at confirm; if anything changed, the order is read back again | Built |
| The wrong person picks up | Nothing about the shop is said; the call ends | Tested |
| Two calls at the same time want a distributor's last pieces | The order system takes the stock in the same transaction as the order: one gets the pieces, the other is refused and the page tells the sales officer | Tested on a local copy. Still open: a call does not hold stock while it runs, so a retailer can hear yes and the order system refuse it later; production holds stock per call |
| A phone carrier fails, or the evening peak overloads | Two carriers; a call queue capped per window and per distributor; a dropped call is queued again as a callback | Production design |
| A speech or AI vendor runs out of capacity | Reserved limits and a second vendor per layer; the word lists cover short replies | Production design |

### The numbers (assumptions, to be checked in a pilot)
- **Calls.** 5 lakh calls a day, 75% picked up, 2 minutes per connected call: **7.5 lakh minutes a day**.
- **Calls at once.** The data's calling windows cover 8 hours, which gives about **1,600 calls at once** on average. 40% of shops prefer 17:00–19:00, so plan for about **2,500 at peak**. Phone lines: at the peak there are about 1,670 dials a minute, and each holds a line for 1.75 minutes on average (75% answered: 10 s ringing + 2 min talk; 25% unanswered: 30 s ringing). That is about **2,900 lines at the peak**, or about **4,200** if talk lasts 3 minutes. Retries are dials, so they are inside the 5 lakh.
- **Cost per connected call (2 minutes).** Services at list prices per minute: phone line ₹0.43, speech-to-text ₹0.50, voice ₹0.90, AI ₹0.12, so ₹1.95 a minute and **₹3.90 a call**: the variable cost. Running costs, estimated: the 2% hand-over desk (7,500 calls a day at 60 a person is 125 people at ₹25,000 a month, about ₹0.32 a call), call QA (1% of calls reviewed, about ₹0.12) and servers, monitoring and numbers (about ₹0.20), rounded up to **₹1**. Together about **₹4.90 a connected call**, ₹18 lakh a day for 3.75 lakh connected calls. Not included: the team that builds and runs it. A telecaller costs about ₹16 a connected call (₹25,000 a month all-in, 26 days, 60 calls a day), ₹60 lakh a day. Speech output is the largest part, which is why replies are short and repeated lines are cached.
- **Reach.** The median buying cycle in the data is 16 days. Calling each shop once per cycle, 5 lakh calls a day covers about **80 lakh shops**. Which shops to call on which day (the planner's job) matters more to cost than the choice of speech vendor.

### Roll-out in stages
1. **Pilot**:
   - one city, two distributors, about 5,000 shops, Hindi plus one regional language;
   - shadow mode first, then A/B against telecallers;
   - gate: order accuracy, pick-up and conversion at least equal to telecallers.
2. **Expand**:
   - five states, about 50,000 shops, six languages;
   - distributor-system integration per cluster, an order copy to the shop on WhatsApp;
   - gate: cost per order and the escalation rate.
3. **National**:
   - all 10 languages, up to 5 lakh shops a day;
   - two telephony and speech vendors for failover, live monitoring and audits, a staffed escalation desk (at 2% of connected calls, about 7,500 handovers a day).

## 9. Files

```
index.html, style.css, app.js     the call screen (list, call, order, tabs)
config.js                         address of the Worker
engine/catalog.js                 lookups on the workbook data (products, stock, history)
engine/planner.js                 who to call, what to offer, how much, cross-sell, area and stock-risk views
engine/understand.js              word-list understanding: intents, products, sizes, quantities, units
engine/llm.js                     AI understanding and phrasing, with checks on what the AI returns
engine/dialogue.js                one call, turn by turn
engine/tools.js                   the guarded actions (set line, read back, confirm, callback, complaint ...)
lang/*.js                         the agent's lines and the words it understands, one file per language
voice/voice.js                    speaking and listening, with the fallback ladder
voice/speech_text.js              prepares a line for the voice (brand names in the script, no symbols)
worker/worker.js                  Cloudflare Worker: holds the keys, calls Sarvam and Gemini, stores orders
worker/schema.sql                 the order system's tables: orders, plus prices, shops and stock
worker/seed.sql                   the prices, shops and stock rows (built from the workbook)
data/                             the workbook, the JSON built from it, and DATA_NOTES.md
scripts/build_data.py             workbook -> data/data.json and data/data.js
scripts/build_order_seed.js       data/data.json -> worker/seed.sql
scripts/dev_server.mjs            run the page and the Worker together on your own computer
tests/                            scenarios, test runner, stress test, parallel-calls test
slides/                           the two submission decks (PowerPoint and PDF)
.github/workflows/deploy.yml      test, then publish to GitHub Pages
```

## 10. Run it yourself

- **Rules mode, no keys:** serve the folder with any static server and open `index.html`:
  ```bash
  python3 -m http.server 8000
  ```
- **With the AI and the Sarvam voice on your machine:** put `SARVAM_API_KEY` (and optionally `GEMINI_API_KEY`) in a `.env` file **outside** the repository, then run:
  ```bash
  node scripts/dev_server.mjs
  ```
  and open http://localhost:8765.
- **Your own Worker:** see `worker/README.md`.

## 11. About the data

The workbook is synthetic, as the brief says. Checks on it are in `data/DATA_NOTES.md`. The ones that shape the agent:
- "Today" in the data is 20 Nov 2026, and the agent works from that date.
- R001, R025 and R082 are do-not-call and are never dialled.
- No product has a pieces-per-box figure, so boxes are never guessed.
- There is no discount, scheme, delivery or credit data, so the agent never promises any of them.
- There are no owner names, so the agent addresses the shop by its name.
- Many Cross_Sell_Opportunity labels do not match the shop's own history, so they are only a hint.
- The workbook lists 20 call scenarios; the sheet has 19.
