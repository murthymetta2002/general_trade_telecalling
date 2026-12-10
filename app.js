/* ------------------------------------------------------------------------------------------
 * app.js — connects the call screen (index.html) to the engine.
 *
 * On the screen:
 *   left    Call list. The planner scores all 100 shops (0-100); the most urgent come first.
 *           Filters: overdue, called in this session, do-not-call (those can never be called).
 *   middle  The phone call. Header: the shop, its call state and clock, Call / End call /
 *           Call again / Next shop. Then Marico Mitra's lines (with the English meaning) and the
 *           shopkeeper's replies, each with the call clock; a ✓ note for every action; quick replies.
 *   right   Order        the live order and the follow-ups the call created
 *           Pre-call     why this shop now: score parts, suggested quantities, the one cross-sell
 *           Tool log     every tool call with its answer
 *           Record       the call record for the order system / CRM (copy, download); a confirmed
 *                        order is also posted to the mock distributor order system (Worker /orders)
 *           Review       for whoever checks the call afterwards: rule checks, hand-over to the sales officer
 *           Manager      all shops: today's calls by window, stock to watch at distributors, what
 *                        retailers told us, every call made in this browser
 *           Tests        the 19 workbook scenarios and the field calls, run in the browser
 *
 * Hands-free (top right, on by default): like a phone call. When the agent finishes a line, the mic
 * opens by itself; the shopkeeper just talks. Pressing 🎤 while the agent talks cuts it off (barge-in).
 * Typing or tapping a quick reply always works too.
 *
 * Who understands the shopkeeper (top right):
 *   Rules  word lists only. Always works, no internet or keys.
 *   AI     the AI (through our Cloudflare Worker) reads every sentence.
 *   Auto   rules first; the AI only when the rules could not understand.
 * When the AI is reachable (Auto or AI), it also RE-SAYS each agent line in natural spoken
 * language (engine/llm.js talk); a check keeps every number and product name the same, otherwise
 * the scripted line is used. Prices, stock and order rules always come from the data and the tools.
 * ------------------------------------------------------------------------------------------ */
(function () {
  'use strict';
  const GT = window.GT;
  const $ = (id) => document.getElementById(id);

  // ---------- engine set-up (all in the browser, no server) ----------
  const LANGS = ['en', 'hi', 'ta', 'te', 'kn', 'ml', 'mr', 'gu', 'bn', 'or', 'as'];
  const packs = {};
  LANGS.forEach((c) => { if (GT.lang[c]) packs[c] = GT.lang[c]; });
  const catalog = new GT.Catalog(window.MARICO_DATA);
  const planner = new GT.Planner(catalog);
  const LANG_CODE = GT.Conversation.LANG_CODE;
  const AS_OF = new Date(window.MARICO_DATA.meta.as_of + 'T12:00:00');   // "today" in the workbook
  const HISTORY_KEY = 'marico-mitra-calls';                               // calls made in this browser

  // ---------- screen state ----------
  const S = {
    list: planner.callList(),  // every shop's plan, best first
    filter: 'all',
    selected: null,            // Retailer_ID shown in the middle
    call: null,                // the running (or last) Conversation
    turns: [],                 // agent turns of that call (for the review checks)
    toolTimes: [],             // call clock at which each tool call happened
    mode: 'auto',
    busy: false,               // waiting for a reply (stops double sends)
    started: 0, length: '',    // call start time and final length
    aiOn: false,               // AI reachable
    history: loadHistory(),    // [{at, rid, shop, outcome, value, ...}]
    turnId: 0,                 // bumps on every agent line (hands-free listens only after the latest)
    voiceBy: null,             // which voice spoke last: sarvam / gemini / browser...
    listening: false,
  };

  // Small helper: element with a class and text (text is never parsed as HTML).
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  const rupees = (n) => '₹' + Number(n).toLocaleString('en-IN');
  const human = (s) => String(s || '').replace(/_/g, ' ');
  const dateText = (d) => d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
  // Call clock "mm:ss" since the call started.
  function clock() {
    const s = S.started ? Math.floor((Date.now() - S.started) / 1000) : 0;
    return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }
  function loadHistory() { try { return JSON.parse(localStorage.getItem(HISTORY_KEY)) || []; } catch (e) { return []; } }
  function saveHistory() { try { localStorage.setItem(HISTORY_KEY, JSON.stringify(S.history.slice(-200))); } catch (e) { /* private mode */ } }
  const lastCall = (rid) => S.history.filter((h) => h.rid === rid).pop();

  // ================= left: call list =================
  function renderKpis() {
    const toCall = S.list.filter((p) => !p.skip);
    // Likely order value if every shop takes its opening offer + reminders (in lakh rupees).
    const value = toCall.reduce((s, p) => s + p.pitchValue, 0);
    const box = $('kpis');
    box.textContent = '';
    [[toCall.length, 'to call'], [toCall.filter((p) => p.status === 'overdue').length, 'overdue'],
      ['₹' + (value / 100000).toFixed(1) + 'L', 'likely orders'], [S.list.length - toCall.length, 'do not call']].forEach(([n, t]) => {
      const k = el('div', 'kpi');
      k.append(el('b', null, String(n)), el('span', null, t));
      box.append(k);
    });
  }

  function renderList() {
    const q = $('search').value.trim().toLowerCase();
    const ol = $('callList');
    ol.textContent = '';
    S.list.forEach((p) => {
      const r = p.retailer, done = lastCall(r.Retailer_ID);
      if (q && !`${r.Retailer_Name} ${r.City} ${r.Preferred_Language} ${r.Retailer_ID}`.toLowerCase().includes(q)) return;
      if (S.filter === 'overdue' && (p.skip || p.status !== 'overdue')) return;
      if (S.filter === 'called' && !done) return;
      if (S.filter === 'dnc' && !p.skip) return;
      const li = el('li', (p.skip ? 'skip ' : '') + (r.Retailer_ID === S.selected ? 'sel' : ''));
      const name = el('span', 'name');
      name.append(el('span', 'rid', r.Retailer_ID), ' ' + r.Retailer_Name);
      li.append(name, p.skip ? el('span', 'tag bad', 'Do not call') : el('span', 'score', String(p.score)));
      const meta = el('span', 'meta', `${r.City} · ${r.Preferred_Language} · ${r.Preferred_Calling_Window} `);
      if (done) meta.append(el('span', 'tag ' + (done.outcome === 'order_placed' ? 'ok' : ''), '✓ ' + (OUTCOME[done.outcome] || human(done.outcome))));
      else if (!p.skip) meta.append(el('span', 'tag ' + (p.status === 'overdue' ? 'due' : ''), p.status));
      li.append(meta);
      li.title = p.skip ? 'Do_Not_Call_Flag = Yes in the workbook' : 'Priority score 0-100: see the Pre-call tab for how it is made';
      li.onclick = () => { if (!callRunning()) select(r.Retailer_ID); };
      ol.append(li);
    });
    if (!ol.children.length) ol.append(el('li', 'empty muted', 'No shop matches.'));
  }

  // ================= selecting a shop =================
  function select(rid) {
    S.selected = rid;
    S.call = null;
    S.started = 0;
    const p = planner.plan(rid), r = p.retailer;
    $('avatar').textContent = r.Retailer_Name.split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase();
    $('shopName').textContent = r.Retailer_Name;
    $('shopId').textContent = r.Retailer_ID;
    $('shopMeta').textContent = `${r.City}, ${r.State} · ${r.Preferred_Language} · ${r.Outlet_Type} · Distributor ${r.Distributor_ID} · Calls ${r.Preferred_Calling_Window}`;
    $('langSelect').value = LANG_CODE[r.Preferred_Language] || 'en';
    const done = lastCall(rid);
    setState(p.skip ? 'blocked' : 'ready', p.skip ? 'Do not call (Do_Not_Call_Flag in the workbook)'
      : done ? `Called earlier: ${OUTCOME[done.outcome] || human(done.outcome)} · ready to call again` : `Ready · priority ${p.score}/100 · ${p.status}`);
    setButtons('ready', !!p.skip);
    renderIntro(p);
    renderPrecall(p);
    renderOrder({ cart: [], total: 0 });
    $('toolLog').textContent = '';
    $('summary').textContent = 'Appears when a call starts.';
    $('recState').textContent = '';
    $('langNow').textContent = '';
    $('langNow').className = 'voice-line';
    $('chips').textContent = '';
    renderReview();
    renderManager();
    renderList();
  }

  // Middle panel before the call: why this shop, what the agent will offer, how to try it.
  function renderIntro(p) {
    const box = $('transcript');
    box.textContent = '';
    const wrap = el('div', 'intro');
    const why = el('div', 'card');
    why.append(el('b', null, p.skip ? 'Not calling this shop' : 'Why call now'));
    const ul = el('ul');
    (p.skip ? [p.skip] : p.reasons).forEach((t) => ul.append(el('li', null, t)));
    why.append(ul);
    const how = el('div', 'card soft');
    how.append(el('b', null, 'How to try it'));
    const ol = el('ol');
    ['Press 📞 Call. Marico Mitra greets the shop and checks who is speaking.',
      'Reply as the shopkeeper: type, tap a quick reply, or press 🎤 and speak (Chrome / Edge).',
      'Try anything: "what should I order?", "what did I buy last time?", a price or margin, change a quantity, a complaint, "call me in the evening", or switch language.',
      'Watch the order build on the right. After the call, Review checks the call against the rules.'].forEach((t) => ol.append(el('li', null, t)));
    how.append(ol);
    wrap.append(why, how);
    box.append(wrap);
  }

  // ================= right: Pre-call tab =================
  /* Everything the planner worked out before the phone rings, so the agent (or a person) can see
   * why this shop is called, what will be offered and why. All of it is arithmetic on the workbook. */
  function renderPrecall(p) {
    const r = p.retailer, box = $('tab-precall');
    box.textContent = '';
    const top = p.lines.slice().sort((a, b) => b.dueRatio - a.dueRatio)[0];

    const dec = el('div', 'decision ' + (p.skip ? 'bad' : p.status === 'overdue' ? 'warn' : ''));
    dec.append(el('b', null, p.skip ? 'Decision: do not call' : `Decision: call today · priority ${p.score}/100`));
    dec.append(el('div', 'small', p.skip ? 'Do_Not_Call_Flag is "Yes" in Retailer_Master.'
      : `${p.status === 'overdue' ? 'Overdue' : 'Due'}: ${top.name} was last bought ${top.daysSince} days ago; the shop buys every ${r.Purchase_Frequency_Days} days. ` +
        `Typical order ${rupees(r.Typical_Order_Value_INR)}. Calling window ${r.Preferred_Calling_Window}.`));
    box.append(dec);

    const dl = el('dl', 'facts');
    [['Shop', `${r.Retailer_Name} (${r.Retailer_ID}), ${r.City}`], ['Type', `${r.Outlet_Type}, segment ${r.Retailer_Segment}`],
      ['Language', r.Preferred_Language], ['Distributor', p.distributor], ['Monthly sales', rupees(r.Estimated_Monthly_Sales_INR)],
      ['Likes', r.Preferred_Brands || '-']].forEach(([k, v]) => { dl.append(el('dt', null, k), el('dd', null, v)); });
    box.append(dl);

    // Score: four parts, each 0-100, weighted.
    box.append(el('h3', null, 'How the priority score is made'));
    const st = table(['Part', 'Weight', 'Score'], [0, 1, 1]);
    p.scoreParts.forEach((x) => {
      const tr = el('tr');
      const v = el('td', 'n');
      v.append(String(x.value), meter(x.value));
      tr.append(el('td', null, x.label), el('td', 'n', x.weight + '%'), v);
      st.body.append(tr);
    });
    box.append(st.t);

    // Suggested quantities, one row per product the shop buys.
    box.append(el('h3', null, 'Suggested quantities'));
    // Plan for each line: offered first (open), reminded before closing, or out of stock (offer a substitute).
    const plan = (l) => p.pitch.includes(l) ? ['open', 'open'] : p.remind.some((x) => x.sku === l.sku) ? ['remind', 'remind'] : l.due && l.stock === 0 ? ['oos', 'out'] : ['', ''];
    const qt = table(['Product', 'Last', 'Prev', 'Avg/mo', 'Days', 'Suggest', 'Stock', 'Plan'], [0, 1, 1, 1, 1, 1, 1, 0]);
    p.lines.forEach((l) => {
      const tr = el('tr', l.due ? '' : 'dim');
      const [cls, word] = plan(l);
      const stock = el('td', 'n' + (l.stock === 0 ? ' bad' : l.stockStatus === 'Low stock' ? ' warn' : ''), l.stock === 0 ? '0 (out)' : l.stockStatus === 'Low stock' ? `${l.stock} (low)` : String(l.stock));
      const pl = el('td');
      if (word) pl.append(el('span', 'tag ' + cls, word));
      tr.append(el('td', null, catalog.spoken(l.sku).short), el('td', 'n', String(l.last)), el('td', 'n', String(l.previous)), el('td', 'n', String(l.avgMonthly)),
        el('td', 'n', String(l.daysSince)), el('td', 'n b', l.stock ? String(l.suggested) : '-'), stock, pl);
      tr.title = l.name + ': ' + l.why + (l.substitutes.length ? '; substitute: ' + l.substitutes.map((s) => catalog.label(s.sku || s)).join(', ') : '');
      qt.body.append(tr);
    });
    box.append(qt.t);
    box.append(el('p', 'muted small', 'Suggest = (2 × average monthly + last order) ÷ 3, never above the distributor\'s stock. ' +
      'Plan: open = offered first (same as the last order), remind = offered before closing, out = out of stock, a substitute is offered. Grey rows are not due yet. Hover a row for the full name and reason.'));

    // The one cross-sell, and whether the workbook's hint was used.
    box.append(el('h3', null, 'Cross-sell for this call'));
    const cs = p.crossSell, card = el('div', 'cross');
    if (cs) {
      card.append(el('b', null, `${cs.name}, ${cs.qty} pieces`));
      card.append(el('div', null, `${cs.why}. Margin ${rupees(cs.margin)} a piece; ${cs.peerShare}% of other ${cs.outletType} shops stock it.`));
    } else card.append(el('b', null, 'No cross-sell this call'));
    card.append(el('div', 'muted small', `Workbook hint: "${r.Cross_Sell_Opportunity || 'none'}" → ` +
      (cs && cs.fromLabel ? 'used: the purchase history agrees.' : cs ? 'not used as is: the history does not support it, so the suggestion comes from what the shop buys.'
        : 'not used: the history does not support it or the distributor has no stock.')));
    box.append(card);
    box.append(el('p', 'muted small', 'One suggestion per call, only after the shopkeeper has given their own order.'));

    // What shops around this one buy, and what is new for it: the agent's answers to "what sells
    // here?" and "anything new?", from Purchase_History.
    const a = planner.area(r.Retailer_ID), nw = planner.newForShop(r.Retailer_ID);
    box.append(el('h3', null, `Around this shop: ${a.peers} other shops in ${a.place}`));
    const ar = el('div', 'cross');
    ar.append(el('div', null, 'They buy most: ' + a.top.map((x) => `${x.name} (${x.shops} of ${a.peers}${x.has ? ', this shop too' : x.inStock ? '' : ', out at the distributor'})`).join(', ') + '.'));
    if (a.gaps.length) ar.append(el('div', null, 'Not here yet, in stock: ' + a.gaps.map((x) => `${x.name} (${x.shops} shops; try ${x.qty})`).join(', ') + '.'));
    if (nw.length) ar.append(el('div', null, `New for this shop (other ${r.Outlet_Type} shops keep it): ` + nw.map((x) => `${x.name} (${x.share}%; try ${x.qty})`).join(', ') + '.'));
    ar.append(el('div', 'muted small', 'Said only if the shopkeeper asks what sells or what is new; a product they refuse is not offered again in the call.'));
    box.append(ar);

    // Price list at this shop's distributor (tap a row during a call to ask about it).
    const det = el('details', 'prices');
    det.append(el('summary', null, `Price list and stock at ${p.distributor}`));
    const pt = table(['Product', 'Price', 'MRP', 'Margin', 'Stock'], [0, 1, 1, 1, 1]);
    catalog.products.forEach((x) => {
      const stock = catalog.stockFor(p.distributor, x.SKU_ID).units;
      const tr = el('tr', 'click');
      tr.append(el('td', null, catalog.label(x.SKU_ID)), el('td', 'n', rupees(x.Distributor_Billing_Price_INR)), el('td', 'n', rupees(x.MRP_INR)),
        el('td', 'n', rupees(x.MRP_INR - x.Distributor_Billing_Price_INR)), el('td', 'n' + (stock ? '' : ' bad'), stock > 0 ? String(stock) : 'out'));
      tr.title = 'During a call: ask the agent about this product';
      tr.onclick = () => { if (callRunning()) send(`${catalog.label(x.SKU_ID)} ka rate kya hai?`); };
      pt.body.append(tr);
    });
    det.append(pt.t);
    box.append(det);
  }

  // Table with a header row; numeric columns (flag 1) are right-aligned.
  function table(heads, numeric) {
    const t = el('table', 'tbl'), thead = el('thead'), tr = el('tr'), body = el('tbody');
    heads.forEach((h, i) => tr.append(el('th', numeric[i] ? 'n' : null, h)));
    thead.append(tr);
    t.append(thead, body);
    return { t, body };
  }
  function meter(v) { const b = el('div', 'bar'), i = el('i'); i.style.width = Math.max(0, Math.min(100, v)) + '%'; b.append(i); return b; }

  // ================= the call =================
  const callRunning = () => S.call && !S.call.ended;

  function startCall() {
    if (!S.selected || callRunning()) return;
    if (GT.Voice) GT.Voice.unlock();          // sound must be started from a click
    const last = S.history.filter((x) => x.rid === S.selected).pop();   // the previous call to this shop, if any
    S.call = new GT.Conversation({ catalog, planner, retailerId: S.selected, packs, common: GT.common, lang: $('langSelect').value,
      lastCall: last ? { outcome: last.outcome, complaint: !!last.complaint } : null });
    S.turns = [];
    S.toolTimes = [];
    $('transcript').textContent = '';
    $('toolLog').textContent = '';
    S.started = Date.now();
    S.lastLang = null;
    setButtons('in');
    tick();
    addNote('Calling ' + S.call.r.Retailer_Name + '…');
    showAgent(S.call.start());
    $('input').focus();
  }

  // Header state line: grey dot = ready, green pulsing = in a call, dark = ended.
  function setState(kind, text) {
    $('callState').className = 'call-state ' + kind;
    $('callStateText').textContent = text;
  }
  function tick() {
    if (!callRunning()) return;
    const pack = packs[S.call.lang] || packs.en;
    setState('in', `In call ${clock()} · speaking ${pack.name}`);
    setTimeout(tick, 1000);
  }

  // ready: Call · in: End call · ended: Call again + Next shop.
  function setButtons(stage, blocked) {
    const on = stage === 'in';
    $('startBtn').hidden = on;
    $('startBtn').textContent = stage === 'ended' ? '📞 Call again' : '📞 Call';
    $('startBtn').disabled = !!blocked;
    $('startBtn').title = blocked ? 'This shop asked not to be called' : 'Start the call';
    $('endBtn').hidden = !on;
    $('nextBtn').hidden = stage !== 'ended';
    $('input').disabled = !on;
    $('sendBtn').disabled = !on;
    $('langSelect').disabled = on;
    $('input').placeholder = on ? 'Reply as the shopkeeper…' : stage === 'ended' ? 'Call ended. Call again or open the next shop.' : 'Press Call, then reply as the shopkeeper…';
    $('micBtn').disabled = !on || !(GT.Voice && GT.Voice.canListen());
    if (!on && GT.Voice) GT.Voice.stopListening();
  }

  function hangUp() {
    if (!callRunning()) return;
    S.call.tools.end_call('hung_up');
    S.call.ended = true;
    if (GT.Voice) GT.Voice.stop();
    addNote('Call ended by the tester.');
    finishCall();
  }

  // Next shop on the list that has not been called in this session.
  function nextShop() {
    const i = S.list.findIndex((p) => p.retailer.Retailer_ID === S.selected);
    const next = S.list.slice(i + 1).concat(S.list.slice(0, i)).find((p) => !p.skip && !lastCall(p.retailer.Retailer_ID));
    if (next) select(next.retailer.Retailer_ID);
  }

  /* The shopkeeper's reply: who understands it (rules or AI), the agent's reply, then show it. */
  async function send(text, confidence) {
    text = (text || '').trim();
    if (!text || !callRunning() || S.busy) return;
    S.busy = true;
    $('input').value = '';
    $('chips').textContent = '';
    addMsg('retailer', text, null, S.listening ? `Shopkeeper · mic${confidence ? ' ' + Math.round(confidence * 100) + '% sure' : ''}` : 'Shopkeeper');
    try {
      const turn = await reply(text, confidence);
      await naturalise(turn, text);
      showAgent(turn);
    } catch (e) {
      console.error(e);                       // should never happen; the call must still carry on
      showAgent(S.call.respond(text));
    } finally {
      S.busy = false;
      if (S.call.ended) finishCall();
    }
  }

  /* Rules / AI / Auto. The AI only turns the sentence into the same "parsed turn" the rules make;
   * the dialogue engine and the tools still decide everything. Any AI failure falls back to rules. */
  async function reply(text, confidence) {
    const call = S.call;
    S.lastAI = null;
    if (S.mode === 'rules' || !S.aiOn) return call.respond(text, { confidence });
    const rules = call.understand(text);
    if (S.mode === 'auto' && !call.isUnclear(rules)) return call.respond(text, { confidence });   // the rules were sure

    // If the AI is slow, a short filler ("one moment") so the line is not silent.
    const filler = setTimeout(() => {
      const pack = packs[call.lang] || packs.en;
      addNote(`Marico Mitra: "${pack.say.filler()}"`);
      if ($('speakToggle').checked && GT.Voice) GT.Voice.speak(pack.say.filler(), pack.locale).catch(() => {});
    }, 1200);
    const ai = await GT.LLM.understand(text, call).catch(() => null);  // null = AI down, slow or unsure
    clearTimeout(filler);
    if (!ai) { S.lastAI = 'rules (AI did not answer)'; return call.respond(text, { confidence }); }
    S.lastAI = `AI ${ai.ms} ms`;
    return call.respond(text, { parsed: ai.parsed, freeAnswer: ai.freeAnswer, confidence });
  }

  /* AI talks: when the AI is on (not in Rules mode), it re-says the scripted line naturally.
   * engine/llm.js checks numbers, products and script; if anything changed, the script stays. */
  async function naturalise(turn, heard) {
    turn.spokenBy = null;
    if (S.mode === 'rules' || !S.aiOn || !GT.LLM.talk) return;
    const a = await GT.LLM.talk(turn, heard, S.call).catch(() => null);
    if (a && a.text) { turn.scripted = turn.text; turn.text = a.text; turn.spokenBy = 'AI'; }
    else if (a && a.rejected) turn.spokenBy = `script (AI version rejected: ${a.rejected})`;
  }

  // ---------- showing turns ----------
  // One bubble: who + call clock on top, the line, the English meaning under other languages.
  function addMsg(who, text, en, label, extra) {
    const box = $('transcript');
    const m = el('div', 'msg ' + who);
    const head = el('div', 'who');
    head.append(el('b', null, label));
    if (extra) head.append(el('span', 'ai', extra));
    head.append(el('span', 'time', clock()));
    m.append(head, el('div', 'text', text));
    if (en && en !== text) m.append(el('div', 'en', en));
    box.append(m);
    box.scrollTop = box.scrollHeight;
  }
  const addNote = (t) => { const n = el('div', 'note', t); $('transcript').append(n); };

  // "✓ Added Saffola Gold 5 litre × 12" — one short note per action, from the tool log.
  function actionNotes(tools) {
    const box = $('transcript');
    const name = (sku) => catalog.label(sku);
    tools.forEach((t) => {
      const a = t.args || {}, r = t.result || {};
      let text = null, warn = false;
      switch (t.tool) {
        case 'verify_identity': text = a.answer === 'yes' ? 'Identity confirmed' : a.answer === 'proxy' ? 'Speaking to staff, not the owner' : 'Wrong person — no shop details shared'; break;
        case 'set_line': if (r.ok) text = r.before ? `Changed ${name(a.sku)}: ${r.before} → ${r.after}` : `Added ${name(a.sku)} × ${r.after}`;
          else if (r.error === 'over_stock') { text = `Only ${r.available} of ${name(a.sku)} in stock`; warn = true; }
          else if (r.error === 'out_of_stock') { text = `${name(a.sku)} is out of stock`; warn = true; } break;
        case 'remove_line': if (r.ok !== false) text = `Removed ${name(a.sku)}`; break;
        case 'clear_cart': text = 'Order cleared'; break;
        case 'read_back': text = `Order read back: ${r.lines.length} line${r.lines.length === 1 ? '' : 's'}, ${rupees(r.total)}`; break;
        case 'confirm_order': if (r.ok && !r.duplicate) text = `Order ${r.order_id} placed for distributor ${S.call.tools.dist}`; else if (!r.ok) { text = 'Not placed: ' + human(r.error); warn = true; } break;
        case 'schedule_callback': text = `Callback booked: ${r.when}`; break;
        case 'log_complaint': text = `Complaint ${r.id} logged for the sales officer`; warn = true; break;
        case 'request_human': text = 'Sales officer will call back'; break;
        case 'set_dnc': text = 'Do-not-call recorded'; warn = true; break;
        case 'log_insight': text = 'Market note saved for the sales team'; break;
        case 'request_discount': text = 'Discount request noted (no discount given)'; break;
        case 'log_backorder': text = `Back-order noted: ${a.qty} × ${name(a.sku)}`; break;
        default: break;
      }
      if (text) box.append(el('div', 'act' + (warn ? ' warn' : ''), (warn ? '! ' : '✓ ') + text));
    });
  }

  function showAgent(turn) {
    const pack = packs[turn.lang] || packs.en;
    S.turns.push(turn);
    actionNotes(turn.tools);
    if (turn.tools.some((t) => t.tool === 'confirm_order' && t.result && t.result.ok && !t.result.duplicate)) sendOrder(S.call);
    const how = S.lastAI ? ' · understood by ' + S.lastAI : '';
    addMsg('agent', turn.text, turn.en, `Marico Mitra · ${pack.name}${how}`, turn.spokenBy === 'AI' ? 'AI-spoken' : null);
    if (turn.spokenBy && turn.spokenBy !== 'AI') addNote(turn.spokenBy);
    renderOrder(turn);
    renderTools(turn.tools);
    renderRecord();
    renderChips(turn);
    if (turn.lang !== S.lastLang) { S.lastLang = turn.lang; showVoice(pack); }
    const id = ++S.turnId;
    const said = $('speakToggle').checked && GT.Voice ? GT.Voice.speak(turn.text, pack.locale, { en: turn.en }).catch(() => null) : Promise.resolve(null);
    said.then((r) => {
      // The voice stepped down (e.g. Sarvam out of credit -> Gemini -> browser): say so on screen.
      if (r && r.by && r.by !== S.voiceBy) { S.voiceBy = r.by; showVoice(pack, r.by); }
      if (id === S.turnId) autoListen(0);
    });
  }

  /* Hands-free: open the mic once the agent has finished its line. Silence is retried twice
   * (about 35 s in all), then the mic waits for a press, so it does not listen forever. */
  function autoListen(silences) {
    if (!$('handsFree').checked || !callRunning() || S.busy || S.listening || !GT.Voice || !GT.Voice.canListen()) return;
    listen({ auto: true, silences });
  }

  /* The line under the header says which voice speaks this language here, and says plainly when
   * it is not a voice of the language itself (e.g. a Hindi voice reading a Marathi line). */
  async function showVoice(pack, spokeBy) {
    const line = $('langNow');
    line.textContent = `🔊 Speaking ${pack.name}`;
    line.className = 'voice-line';
    if (!GT.Voice) return;
    const v = spokeBy === 'sarvam' || spokeBy === 'gemini' ? { kind: spokeBy } : await GT.Voice.voiceFor(pack.locale);
    const names = { hi: 'Hindi', bn: 'Bengali' };
    const edge = 'Microsoft Edge has natural voices for most Indian languages.';
    let text, warn = false;
    if (GT.Voice.fixedVoice() && v.kind !== 'sarvam' && v.kind !== 'gemini') { text = `This built-in browser only has the computer's default voice. For the real voice, open this page in Chrome or Edge.`; warn = true; }
    else if (v.kind === 'sarvam') text = `Sarvam ${pack.name} voice (natural Indian voice)`;
    else if (v.kind === 'gemini') text = `Gemini voice (natural; used while the Sarvam voice is unavailable)`;
    else if (v.kind === 'native') text = `${pack.name} voice: ${v.name}`;
    else if (v.kind === 'latin') { text = `${v.name} cannot read ${pack.native || pack.name} letters here, so it reads the line in Latin letters. ${edge}`; warn = true; }
    else if (v.kind === 'fallback') { text = `${v.name}: a ${names[v.lang] || v.lang} voice reading the ${pack.name} line (same script). This browser has no ${pack.name} voice. ${edge}`; warn = true; }
    else { text = `No ${pack.name} voice in this browser, so the English meaning is spoken. ${edge}`; warn = true; }
    line.textContent = `🔊 ${pack.name}${pack.native && pack.code !== 'en' ? ' (' + pack.native + ')' : ''} · ${text}`;
    line.className = 'voice-line' + (warn ? ' warn' : '');
  }

  // ================= right: Order tab =================
  function renderOrder(turn) {
    const body = $('orderBody');
    body.textContent = '';
    (turn.cart || []).forEach((l) => {
      const tr = el('tr');
      tr.append(el('td', 'mono', l.sku), el('td', null, l.name), el('td', 'n', String(l.qty)),
        el('td', 'n', rupees(l.price || catalog.product(l.sku).Distributor_Billing_Price_INR)), el('td', 'n', rupees(l.amount)));
      body.append(tr);
    });
    if (!(turn.cart || []).length) { const tr = el('tr'); const td = el('td', 'muted', 'No items yet'); td.colSpan = 5; tr.append(td); body.append(tr); }
    $('orderTotal').textContent = rupees(turn.total || 0);
    const pill = $('orderState'), ev = $('events');
    ev.textContent = '';
    if (!S.call) {
      pill.textContent = 'no call'; pill.className = 'pill';
      $('orderNote').textContent = `Prices are the distributor billing price at ${planner.plan(S.selected).distributor}, stock as of ${dateText(AS_OF)}. Lines appear as the agent books them.`;
      ev.append(el('p', 'muted small', 'None yet.'));
      return;
    }
    const st = S.call.tools.state;
    if (st.order) { pill.textContent = `confirmed · ${st.order.order_id}`; pill.className = 'pill good'; }
    else if (st.readBackVersion === st.version && st.cart.length) { pill.textContent = 'read back, waiting for yes'; pill.className = 'pill warn'; }
    else if (st.cart.length) { pill.textContent = 'building'; pill.className = 'pill'; }
    else { pill.textContent = S.call.ended ? 'no order' : 'empty'; pill.className = 'pill'; }
    const rows = followUps(S.call.summary());
    rows.forEach((t) => ev.append(el('div', 'event', t)));
    if (!rows.length) ev.append(el('p', 'muted small', 'None yet.'));
  }

  // What someone must do after the call (sales officer, distributor). Used by Order, the end card and Review.
  function followUps(sum) {
    const rows = [];
    if (sum.callback) rows.push(`Call back: ${sum.callback.when} (${human(sum.callback.reason)})`);
    (sum.complaints || []).forEach((c) => rows.push(`Complaint ${c.id}: "${String(c.text).slice(0, 80)}" → ${c.route}`));
    (sum.backorders || []).forEach((b) => rows.push(`Short on stock: ${b.qty} × ${catalog.label(b.sku)}, follow up with the distributor`));
    if (sum.human) rows.push('Sales officer asked to call back');
    if (sum.do_not_call) rows.push('Marked do-not-call: never call this number again');
    (sum.insights || []).forEach((i) => rows.push(`Market note (${human(i.kind)}): "${String(i.text).slice(0, 80)}"`));
    (sum.discount_requests || []).forEach((d) => rows.push(`Discount asked, not given: "${String(d.text).slice(0, 60)}"`));
    return rows;
  }

  // ================= right: Tool log tab =================
  function renderTools(list) {
    const ol = $('toolLog');
    list.forEach((t) => {
      const r = t.result || {};
      const li = el('li', r.ok === false ? 'fail' : 'ok');
      const head = el('div');
      head.append(el('span', 'time', clock()), el('b', null, t.tool));
      li.append(head, el('div', 'args', JSON.stringify(t.args || {})), el('div', 'res', '→ ' + JSON.stringify(r)));
      ol.append(li);
    });
  }

  // ================= the distributor's order system =================
  // Our stand-in for the distributor's order system is the Worker's /orders route (a D1 / SQLite
  // table). A confirmed order is posted once; if the network fails we try twice more. The order's
  // idempotency key makes a retry safe: the system answers with the same receipt, never a 2nd order.
  const workerUrl = () => ((GT.config && GT.config.worker) || '').replace(/\/$/, '');
  async function sendOrder(call) {
    const order = call.summary().order;
    const done = (dms, note, warn) => {
      call.dms = dms;
      if (S.call === call) { $('transcript').append(el('div', 'act' + (warn ? ' warn' : ''), (warn ? '! ' : '✓ ') + note)); renderRecord(); }
      if (dms.status === 'received') renderManager();               // the new order shows in the Manager tab
    };
    if (!order) return;
    if (!workerUrl()) return done({ status: 'not_connected' }, 'No order system connected: the order record stays in this browser', true);
    call.dms = { status: 'sending' };
    for (const wait of [0, 1500, 4000]) {
      if (wait) await new Promise((ok) => setTimeout(ok, wait));
      try {
        const r = await fetch(workerUrl() + '/orders', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(order) });
        const j = await r.json();
        if (r.ok) return done({ status: 'received', dms_ref: j.dms_ref, received_at: j.received_at }, `Distributor order system received it: ${j.dms_ref}`);
        if (j.error === 'order store not set up') break;            // a Worker without the orders table
        if (r.status < 500 && r.status !== 429) return done({ status: 'refused', reason: j.error }, `Distributor order system refused it (${j.error}); the sales officer will check`, true);
      } catch (e) { /* network: try again */ }
    }
    done({ status: 'not_sent' }, 'Distributor order system not reachable: the order is kept in the record for the sales officer', true);
  }

  // ================= right: Record tab =================
  // The call record (what goes to the order system / CRM), live during the call, final after it.
  function record() {
    const r = S.call.r;
    return Object.assign({ status: S.call.ended ? 'final' : 'in progress', shop: r.Retailer_Name, distributor_id: r.Distributor_ID,
      call_length: S.length || clock() }, S.call.summary(), { distributor_system: S.call.dms || null }, {
      transcript: S.call.transcript.map((t) => ({ who: t.who, text: t.text, en: t.who === 'agent' ? t.en : undefined })),
    });
  }
  function renderRecord() {
    if (!S.call) return;
    $('summary').textContent = JSON.stringify(record(), null, 2);
    $('recState').textContent = S.call.ended ? 'Final record' : 'Live, updates every turn';
  }

  // ================= end of call =================
  function finishCall() {
    S.length = clock();
    setButtons('ended');
    const sum = S.call.summary();
    setState('ended', `Call ended ${S.length} · ${OUTCOME[sum.outcome] || human(sum.outcome) || 'ended'}`);
    $('transcript').append(callCard(sum, S.length));
    $('transcript').scrollTop = $('transcript').scrollHeight;
    renderOrder({ cart: S.call.tools.lines(), total: S.call.tools.total() });
    renderRecord();
    $('chips').textContent = '';
    const checks = reviewChecks();
    S.history.push({ at: new Date().toISOString(), rid: S.call.r.Retailer_ID, shop: S.call.r.Retailer_Name, lang: S.call.lang,
      outcome: sum.outcome, value: sum.order ? sum.order.total_inr : 0, order_id: sum.order ? sum.order.order_id : null,
      length: S.length, followUps: followUps(sum), complaint: (sum.complaints || []).length > 0, checks: `${checks.filter((c) => c.ok === true).length}/${checks.filter((c) => c.ok !== null).length}` });
    saveHistory();
    renderReview();
    renderManager();
    renderList();
  }

  /* End-of-call card in the conversation: the result in one line, then every follow-up. */
  const OUTCOME = { order_placed: 'Order placed', no_order: 'No order today', callback: 'Call back later',
    do_not_call: 'Do not call again', wrong_person: 'Wrong person', human_escalation: 'Sales officer to call', hung_up: 'Hung up' };
  function callCard(sum, length) {
    const card = el('div', 'call-card ' + (sum.order ? 'ok' : 'none'));
    const head = el('div', 'cc-head');
    head.append(el('b', null, OUTCOME[sum.outcome] || (sum.outcome ? human(sum.outcome) : 'Call ended')), el('span', 'muted', ' · call length ' + length));
    card.append(head);
    const rows = [];
    if (sum.order) rows.push(`${sum.order.order_id}: ${sum.order.lines.length} line${sum.order.lines.length > 1 ? 's' : ''}, ${rupees(sum.order.total_inr)} at billing price, for distributor ${sum.order.distributor_id}`);
    else if ((sum.cart_unconfirmed || []).length) rows.push(`Not placed: ${sum.cart_unconfirmed.length} line(s) were not confirmed, nothing sent`);
    else rows.push('Nothing ordered');
    const ul = el('ul');
    rows.concat(followUps(sum)).forEach((r) => ul.append(el('li', null, r)));
    card.append(ul);
    card.append(el('div', 'muted small', 'Review tab: rule checks and hand-over for the sales officer.'));
    return card;
  }

  // ================= right: Review tab =================
  /* Checks a person would make when listening to the call afterwards, worked out from the tool log
   * and the agent's turns. ok: true = passed, false = broken, null = did not apply to this call. */
  function reviewChecks() {
    const c = S.call, log = c.tools.log, sum = c.summary();
    const at = (pred) => log.findIndex(pred);
    const verified = at((t) => t.tool === 'verify_identity' && (t.args.answer === 'yes' || t.args.answer === 'proxy'));
    const firstOrderTool = at((t) => ['set_line', 'read_back', 'confirm_order'].includes(t.tool));
    const placed = at((t) => t.tool === 'confirm_order' && t.result.ok && !t.result.duplicate);
    const readBack = log.slice(0, placed < 0 ? 0 : placed).some((t) => t.tool === 'read_back');
    const history = planner.plan(c.r.Retailer_ID).lines.map((l) => l.name);
    const said = S.turns.map((t) => t.en).join(' ');
    // A cross-sell counts once however many turns it takes to settle.
    const offers = S.turns.filter((t, i) => t.pending === 'crossSell' && (i === 0 || S.turns[i - 1].pending !== 'crossSell')).length;
    const o = sum.order;
    return [
      sum.identity === 'wrong_person'
        ? { name: 'Wrong person: nothing about the shop was shared', ok: !history.some((n) => said.includes(n)) }
        : { name: 'Identity confirmed before talking about the order', ok: firstOrderTool < 0 ? (verified < 0 ? null : true) : verified >= 0 && verified < firstOrderTool },
      { name: 'Order read back before it was placed', ok: o ? readBack : null },
      { name: 'Every line within distributor stock', ok: o ? o.lines.every((l) => l.qty <= catalog.stockFor(c.tools.dist, l.sku).units) : null },
      { name: 'Billing price only, no discount given', ok: o ? o.total_inr === o.lines.reduce((s, l) => s + l.qty * catalog.product(l.sku).Distributor_Billing_Price_INR, 0) : null },
      { name: 'At most one cross-sell offered', ok: offers <= 1 },
      { name: 'Do-not-call ends the call with no order', ok: sum.do_not_call ? !o : null },
      { name: 'Busy / callback: no order pushed', ok: sum.outcome === 'callback' ? !o : null },
    ];
  }

  function renderReview() {
    const box = $('tab-review');
    box.textContent = '';
    if (S.call && S.call.ended) {
      const sum = S.call.summary(), r = S.call.r;
      box.append(el('h3', null, `This call: ${r.Retailer_Name} (${r.Retailer_ID})`));
      const ul = el('ul', 'checks');
      reviewChecks().forEach((c) => {
        const li = el('li', c.ok === true ? 'ok' : c.ok === false ? 'fail' : 'na');
        li.append(el('span', 'mark', c.ok === true ? '✓' : c.ok === false ? '✗' : '–'), c.name + (c.ok === null ? ' (did not apply)' : ''));
        ul.append(li);
      });
      box.append(ul);

      // Hand-over: what the sales officer / distributor should do next.
      box.append(el('h3', null, 'Hand-over for the sales officer'));
      const ho = el('ul', 'handover');
      if (sum.order) ho.append(el('li', null, `Order ${sum.order.order_id}, ${rupees(sum.order.total_inr)}, to distributor ${sum.order.distributor_id} for delivery.`));
      followUps(sum).forEach((t) => ho.append(el('li', null, t)));
      const next = new Date(AS_OF.getTime() + r.Purchase_Frequency_Days * 864e5);
      if (sum.order) ho.append(el('li', null, `Next order call around ${dateText(next)} (buys every ${r.Purchase_Frequency_Days} days).`));
      if (!ho.children.length) ho.append(el('li', 'muted', 'Nothing to follow up.'));
      box.append(ho);
    } else box.append(el('p', 'muted small', 'Finish a call to see its rule checks and the hand-over for the sales officer.'));
  }

  // ================= right: Manager tab =================
  /* For whoever runs the calling: all shops at once, worked out from the workbook, plus what the
   * calls made in this browser brought back. */
  function renderManager() {
    const box = $('tab-manager');
    box.textContent = '';

    // 0. Orders the distributor's system has received (the shared database: every visitor's orders).
    box.append(el('h3', null, "Orders received by the distributor's system"));
    const dmsBox = el('div');
    box.append(dmsBox);
    if (!workerUrl()) dmsBox.append(el('p', 'muted small', 'No order system connected.'));
    else {
      dmsBox.append(el('p', 'muted small', 'Loading…'));
      fetch(workerUrl() + '/orders?limit=8').then((r) => r.json()).then((j) => {
        dmsBox.textContent = '';
        if (!j.orders) throw new Error();
        dmsBox.append(el('p', 'muted small', `Stored in the Worker's database (Cloudflare D1), shared by everyone using this demo. Today: ${j.today.orders} order${j.today.orders === 1 ? '' : 's'}, ${rupees(j.today.value_inr)}.`));
        if (!j.orders.length) return;
        const ot = table(['Receipt', 'Order', 'Shop', 'Lines', 'Value', 'Received'], [0, 0, 0, 1, 1, 1]);
        j.orders.forEach((o) => {
          const tr = el('tr'), shop = catalog.retailer(o.retailer_id);
          tr.append(el('td', null, o.dms_ref), el('td', null, o.order_id), el('td', null, `${o.retailer_id} ${shop ? shop.Retailer_Name : ''}`), el('td', 'n', String(o.lines)),
            el('td', 'n', rupees(o.total_inr)), el('td', 'n', new Date(o.received_at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })));
          ot.body.append(tr);
        });
        dmsBox.append(ot.t);
      }).catch(() => { dmsBox.textContent = ''; dmsBox.append(el('p', 'muted small', 'Order system not reachable right now.')); });
    }

    // 1. Today's calls, grouped by the shops' preferred calling window.
    box.append(el('h3', null, "Today's calls by calling window"));
    const byWin = new Map();
    S.list.filter((p) => !p.skip).forEach((p) => {
      const w = p.retailer.Preferred_Calling_Window, x = byWin.get(w) || { shops: 0, overdue: 0, value: 0 };
      x.shops++; if (p.status === 'overdue') x.overdue++; x.value += p.pitchValue;
      byWin.set(w, x);
    });
    const wt = table(['Window', 'Shops', 'Overdue', 'Likely order'], [0, 1, 1, 1]);
    [...byWin.entries()].sort().forEach(([w, x]) => {
      const tr = el('tr');
      tr.append(el('td', null, w), el('td', 'n', String(x.shops)), el('td', 'n', String(x.overdue)), el('td', 'n', rupees(x.value)));
      wt.body.append(tr);
    });
    box.append(wt.t);

    // 2. Products a distributor may run short of today.
    box.append(el('h3', null, 'Stock to watch at distributors'));
    const risks = planner.stockRisks();
    if (!risks.length) box.append(el('p', 'muted small', 'No product is short.'));
    else {
      const st = table(['Distributor', 'Product', 'Due shops', 'Usual need', 'Stock', 'Short'], [0, 0, 1, 1, 1, 1]);
      risks.slice(0, 10).forEach((x) => {
        const tr = el('tr');
        tr.append(el('td', null, x.dist), el('td', null, catalog.spoken(x.sku).short), el('td', 'n', String(x.shops)), el('td', 'n', String(x.need)),
          el('td', 'n' + (x.stock === 0 ? ' bad' : ''), String(x.stock)), el('td', 'n b', String(x.short)));
        st.body.append(tr);
      });
      box.append(st.t);
      box.append(el('p', 'muted small', `Usual need = the usual order of every shop due for that product. ${risks.length} distributor-product pair${risks.length > 1 ? 's' : ''} short in all` +
        (risks.length > 10 ? ' (top 10 shown)' : '') + '. Refill before calling, or the agent offers what the distributor has.'));
    }

    // 3. What retailers told us: complaints, market notes, discount asks, from the calls made.
    const h = S.history;
    const said = h.flatMap((x) => (x.followUps || []).filter((t) => /^(Complaint|Market note|Discount asked)/.test(t)).map((t) => [x, t]));
    box.append(el('h3', null, 'What retailers told us'));
    if (!said.length) box.append(el('p', 'muted small', 'Complaints, market notes and discount asks from calls appear here.'));
    else {
      const ul = el('ul', 'handover');
      said.slice().reverse().slice(0, 15).forEach(([x, t]) => { const li = el('li'); li.append(el('span', 'rid', x.rid), ' ' + t); ul.append(li); });
      box.append(ul);
    }

    // 4. Every call made in this browser.
    box.append(el('h3', null, 'Calls made in this browser'));
    if (!h.length) { box.append(el('p', 'muted small', 'No calls yet.')); return; }
    const orders = h.filter((x) => x.outcome === 'order_placed');
    const k = el('div', 'kpis');
    [[h.length, 'calls'], [orders.length, 'orders'], [Math.round(100 * orders.length / h.length) + '%', 'converted'],
      [rupees(orders.reduce((s, x) => s + x.value, 0)), 'ordered']].forEach(([n, t]) => { const d = el('div', 'kpi'); d.append(el('b', null, String(n)), el('span', null, t)); k.append(d); });
    box.append(k);
    const t = table(['Shop', 'Result', '₹', 'Checks', 'Follow-ups'], [0, 0, 1, 1, 1]);
    h.slice().reverse().forEach((x) => {
      const tr = el('tr', 'click');
      const shop = el('td');
      shop.append(el('span', 'rid', x.rid), ' ' + x.shop, el('div', 'sub', `${new Date(x.at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })} · ${x.length}`));
      tr.append(shop, el('td', null, OUTCOME[x.outcome] || human(x.outcome)), el('td', 'n', x.value ? rupees(x.value) : '-'), el('td', 'n', x.checks || '-'), el('td', 'n', String((x.followUps || []).length)));
      tr.title = (x.followUps || []).join('\n') || 'No follow-ups';
      tr.onclick = () => { if (!callRunning()) select(x.rid); };
      t.body.append(tr);
    });
    box.append(t.t);
    const clear = el('button', 'btn small ghost', 'Clear this list');
    clear.onclick = () => { S.history = []; saveHistory(); renderManager(); renderList(); };
    box.append(clear);
  }

  // ================= right: Tests tab =================
  function runTests() {
    $('testSum').textContent = 'Running…';
    $('testList').textContent = '';
    setTimeout(() => {                         // let the screen paint "Running…" first
      const t0 = performance.now();
      const rows = GT.Scenarios.runAll({ Conversation: GT.Conversation, catalog, planner, common: GT.common, packs }, window.MARICO_DATA.scenarios);
      const ms = Math.round(performance.now() - t0), checks = rows.flatMap((r) => r.checks);
      $('testSum').textContent = `${rows.filter((r) => r.ok).length} of ${rows.length} scenarios passed · ${checks.filter((c) => c.ok).length}/${checks.length} checks · ${ms} ms`;
      const list = $('testList');
      rows.forEach((r) => {
        const d = el('details', 'test ' + (r.ok ? 'ok' : 'fail'));
        const s = el('summary');
        s.append(el('span', 'mark', r.ok ? '✓' : '✗'), el('b', null, r.id), ' ' + r.name, el('span', 'rid', r.rid));
        d.append(s);
        const dl = el('dl', 'facts');
        [['Setup', r.setup], ['Expected', r.expected], ['Pass if', r.criteria]].forEach(([k, v]) => { if (v) dl.append(el('dt', null, k), el('dd', null, v)); });
        d.append(dl);
        const ul = el('ul', 'checks');
        r.checks.forEach((c) => { const li = el('li', c.ok ? 'ok' : 'fail'); li.append(el('span', 'mark', c.ok ? '✓' : '✗'), c.name); ul.append(li); });
        d.append(ul);
        const tr = el('div', 'mini-transcript');
        r.turns.forEach((x) => tr.append(el('div', x.who, (x.who === 'agent' ? 'Agent: ' + x.en : 'Shop: ' + x.text))));
        d.append(tr);
        list.append(d);
      });
    }, 30);
  }

  /* Quick replies that fit the question the agent just asked (what a real shopkeeper might say).
   * Hinglish / English work in every call language; one line in the call's own script is added. */
  const NATIVE_YES = { hi: 'हाँ जी', ta: 'ஆமாம், சரி', te: 'అవును, సరే', kn: 'ಹೌದು, ಸರಿ', ml: 'അതെ, ശരി', mr: 'हो, ठीक आहे',
    gu: 'હા, બરાબર', bn: 'হ্যাঁ, ঠিক আছে', or: 'ହଁ, ଠିକ୍ ଅଛି', as: 'হয়, ঠিক আছে' };
  function renderChips(turn) {
    const box = $('chips');
    box.textContent = '';
    if (!callRunning()) return;
    const P = S.call.pending || {};
    let list;
    switch (P.type) {
      case 'identity': list = ['Haan ji, boliye', 'Who is this?', 'Owner bahar hai, shaam ko call karo', 'Wrong number']; break;
      case 'pitch': list = ['Haan, bhej do', 'Kya lena chahiye mujhe?', 'Pichli baar kya liya tha?', 'Parachute ka stock kam hai', 'Abhi paise nahi hai', 'Abhi stock bhara hai', 'Busy hoon, baad mein call karo']; break;
      case 'askQty': case 'whichForQty': case 'unitClarify': list = ['10', '24 piece', 'Pichli baar jitna', 'Rehne do']; break;
      case 'whichPack': case 'whichProduct': case 'confirmPick':
        list = (P.options || []).map((s) => P.type === 'whichPack' ? catalog.product(s).Pack_Size : catalog.label(s)).concat(P.type === 'confirmPick' ? ['Haan wahi', 'Nahi'] : []); break;
      case 'remind': case 'crossSell': list = ['Haan, daal do', 'Margin kitna milega?', 'Nahi, rehne do']; break;
      case 'suggest': list = ['Haan, daal do', '3 hi bhejo', 'Nahi, rehne do']; break;
      case 'bigQty': case 'overStock': list = ['Haan', 'Nahi, 20 hi bhejo']; break;
      case 'confirm': list = ['Haan, confirm karo', 'Ek minute, Saffola Gold 1 litre 5 aur add karo', 'Nahi, kuch badalna hai']; break;
      case 'correct': list = ['Quantity 15 kar do', 'Nahi, sab theek hai']; break;
      case 'checkHeard': list = ['Haan sahi', 'Nahi']; break;
      default: list = ['Bas itna hi', 'Mere area mein kya zyada bik raha hai?', 'Kuch naya aaya hai?', 'Saffola Gold 1 litre 5 bhej do', 'Total kitna hua?', 'Last week 2 bottle toot ke aaye the', 'Speak in English'];
    }
    if (NATIVE_YES[S.call.lang] && ['identity', 'pitch', 'remind', 'crossSell', 'suggest', 'confirm', 'bigQty'].includes(P.type)) list = [NATIVE_YES[S.call.lang]].concat(list);
    list.forEach((t) => {
      const b = el('button', null, t);
      b.type = 'button';
      b.onclick = () => send(t);
      box.append(b);
    });
  }

  // ---------- microphone (only if voice/voice.js is loaded and the browser can listen) ----------
  // First press: listen (the agent stops talking). Second press: stop and use what was heard.
  // Pressed while listening: stop and use what was heard. Pressed while the agent talks: it stops (barge-in).
  async function listen(opts) {
    if (!callRunning() || !GT.Voice) return;
    const auto = opts && opts.auto, btn = $('micBtn');
    if (S.listening) { if (!auto) GT.Voice.stopListening(); return; }
    S.listening = true;
    btn.classList.add('on');
    $('input').placeholder = 'Listening… speak now, or type';
    let silent = false;
    try {
      const heard = await GT.Voice.listen((packs[S.call.lang] || packs.en).locale);
      // The confidence goes to the engine: if the mic was unsure, the agent repeats back what it heard.
      S.listening = false;
      btn.classList.remove('on');
      if (heard && heard.text && !S.busy) await send(heard.text, heard.confidence);
    } catch (e) {
      silent = e === 'no-speech' || e === 'timeout';
      const why = {
        'not-allowed': 'The microphone is blocked — allow it in the address bar, or type instead.',
        'no-speech': auto ? null : 'Did not hear anything — press the mic and speak, or type.',
        timeout: auto ? null : 'Did not hear anything — press the mic and speak, or type.',
        aborted: null,
      };
      const msg = e in why ? why[e] : 'Could not use the microphone here — please type or tap a quick reply.';
      if (msg) addNote(msg);
      if (e === 'not-allowed') $('handsFree').checked = false;
    } finally {
      S.listening = false;
      btn.classList.remove('on');
      if (callRunning()) $('input').placeholder = 'Reply as the shopkeeper…';
    }
    // Hands-free: nobody spoke, listen again (twice), then wait for a press.
    if (auto && silent && callRunning()) {
      const n = ((opts && opts.silences) || 0) + 1;
      if (n <= 2) autoListen(n);
      else addNote('Mic paused (no reply heard). Press 🎤 to talk, or type.');
    }
  }

  // ---------- tabs, filters, mode, AI status ----------
  function showTab(name) {
    document.querySelectorAll('.tabs button').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === name)));
    document.querySelectorAll('.side .tab').forEach((t) => { t.hidden = t.id !== 'tab-' + name; });
  }
  function setFilter(f) {
    S.filter = f;
    document.querySelectorAll('#filters button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.f === f)));
    renderList();
  }
  function setMode(m) {
    S.mode = m;
    document.querySelectorAll('#modeSeg button').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.mode === m)));
  }

  async function checkAI() {
    const s = $('aiStatus');
    S.aiOn = GT.LLM ? await GT.LLM.check().catch(() => false) : false;
    s.textContent = S.aiOn ? 'AI: on (understands + talks)' : 'AI: offline · rules mode';
    s.className = 'status ' + (S.aiOn ? 'ok' : 'off');
    document.querySelector('#modeSeg [data-mode="llm"]').disabled = !S.aiOn;
    if (!S.aiOn && S.mode === 'llm') setMode('auto');
  }

  // Record tab: copy to the clipboard or download as a file.
  function copyRecord() {
    if (!S.call) return;
    navigator.clipboard.writeText(JSON.stringify(record(), null, 2)).then(() => { $('recState').textContent = 'Copied'; }, () => { $('recState').textContent = 'Copy blocked: select the text instead'; });
  }
  function downloadRecord() {
    if (!S.call) return;
    const a = el('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify(record(), null, 2)], { type: 'application/json' }));
    a.download = S.call.tools.callId + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  // ================= start-up =================
  function init() {
    const sel = $('langSelect');
    LANGS.forEach((c) => {
      if (!packs[c]) return;
      const o = el('option', null, `${packs[c].name}${packs[c].native && c !== 'en' ? ' · ' + packs[c].native : ''}`);
      o.value = c;
      sel.append(o);
    });
    $('search').oninput = renderList;
    $('startBtn').onclick = startCall;
    $('endBtn').onclick = hangUp;
    $('nextBtn').onclick = nextShop;
    $('micBtn').onclick = () => listen();
    $('copyRec').onclick = copyRecord;
    $('saveRec').onclick = downloadRecord;
    $('runTests').onclick = runTests;
    $('speakToggle').onchange = () => { if (!$('speakToggle').checked && GT.Voice) GT.Voice.stop(); };
    $('say').onsubmit = (e) => { e.preventDefault(); send($('input').value); };
    document.querySelectorAll('#modeSeg button').forEach((b) => { b.onclick = () => setMode(b.dataset.mode); });
    document.querySelectorAll('.tabs button').forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
    document.querySelectorAll('#filters button').forEach((b) => { b.onclick = () => setFilter(b.dataset.f); });
    setMode('auto');
    renderKpis();
    const first = S.list.find((p) => !p.skip) || S.list[0];
    select(first.retailer.Retailer_ID);
    checkAI();
  }

  init();
})();
