/* ------------------------------------------------------------------------------------------
 * engine/dialogue.js — runs one phone call, turn by turn
 *
 *   const call = new Conversation({ catalog, planner, retailerId, packs, common });
 *   call.start()             -> the agent's greeting
 *   call.respond("text")     -> the agent's reply to what the retailer said
 *
 * Each turn:
 *   1. understand the sentence (engine/understand.js, or the LLM in LLM mode — same output shape)
 *   2. handle things in a fixed order of importance:
 *        do-not-call > wrong person > busy / human > complaint, discount, market news (logged,
 *        call continues) > products and quantities > answers to the open question > questions
 *   3. change the order ONLY through the guarded tools (engine/tools.js)
 *   4. build the reply from the language file's lines, plus the same reply in English for the screen
 *
 * "pending" is the question the agent is waiting on (which size? how many? shall I confirm?).
 * Short answers like "15", "yes" or "the small one" are read against it. After any side question
 * or off-topic remark, the agent answers it and then asks the pending question again (steer back).
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./tools.js'), require('./understand.js'));
  else { root.GT = root.GT || {}; root.GT.Conversation = factory(root.GT.Tools, root.GT.Understand); }
})(typeof self !== 'undefined' ? self : this, function (Tools, Understand) {
  'use strict';

  // Language names in the workbook -> our codes.
  const LANG_CODE = { English: 'en', Hindi: 'hi', Tamil: 'ta', Telugu: 'te', Kannada: 'kn', Malayalam: 'ml', Marathi: 'mr', Gujarati: 'gu', Bengali: 'bn', Odia: 'or', Assamese: 'as' };
  // Questions about ONE product that must get an answer before the order is read back.
  // If the shopkeeper talks about something else meanwhile, the question is "parked" and asked again later,
  // so a product they mentioned is never silently dropped.
  // Devanagari letter -> Latin consonant (vowels and signs drop out), for _namesShop.
  const DEVA_LATIN = { 'क': 'k', 'ख': 'k', 'ग': 'g', 'घ': 'g', 'च': 'c', 'छ': 'c', 'ज': 'j', 'झ': 'j', 'ट': 't', 'ठ': 't',
    'ड': 'd', 'ढ': 'd', 'ण': 'n', 'त': 't', 'थ': 't', 'द': 'd', 'ध': 'd', 'न': 'n', 'प': 'p', 'फ': 'f', 'ब': 'b', 'भ': 'b',
    'म': 'm', 'य': 'y', 'र': 'r', 'ल': 'l', 'व': 'v', 'श': 's', 'ष': 's', 'स': 's', 'ह': 'h', 'ं': 'n' };
  const CLARIFY = ['askQty', 'whichPack', 'whichProduct', 'confirmPick', 'unitClarify', 'overStock', 'whichForQty', 'bigQty'];

  class Conversation {
    constructor(o) {
      this.cat = o.catalog;
      this.common = o.common;
      this.packs = o.packs;                                   // { en: {...}, hi: {...}, ... }
      this.planner = o.planner;
      this.lastCall = o.lastCall || null;   // the previous call to this shop, if any: { outcome, complaint }
      this.plan = o.planner.plan(o.retailerId);
      this.r = this.plan.retailer;
      this.tools = new Tools(o.catalog, o.retailerId, { now: o.now });
      this.lang = o.lang || LANG_CODE[this.r.Preferred_Language] || 'en';
      if (!this.packs[this.lang]) this.lang = 'en';
      this.pending = null;          // the open question, e.g. { type: 'askQty', sku: 'P001' }
      this.focus = null;            // the product we last talked about ("make it 15" applies here)
      this.queue = [];              // more products from the same sentence, handled after the current question
      this.crossSellDone = false;   // one cross-sell per call, never repeated
      this.remindDone = false;      // one "last time you also took X" reminder per call
      this.declined = new Set();    // products the shopkeeper said no to in this call: never offered again
      this.closing = false;         // the shopkeeper said "that's all": after open questions, close (no "anything else?")
      this.parked = [];             // product questions left open while the shopkeeper talked about something else
      this.ended = false;
      this.transcript = [];         // [{who, text, en, lang}]
      this.lastAgent = null;
    }

    // ---------- reply building ----------

    pack(code) { return this.packs[code || this.lang] || this.packs.en; }

    // Collect lines for this turn: each part is [lineKey, params]. Rendered in the call language + English.
    _begin() { this.parts = []; this.logStart = this.tools.log.length; }
    _say(key, params) { this.parts.push([key, params || {}]); }
    _render(code) {
      const P = this.pack(code), E = this.packs.en;
      return this.parts.map(([k, p], i) => {
        if (k === '__free') return code === 'en' && p.en ? p.en : p.text;
        // A long list just added ("same as last time" = 8 products) is not read out one by one:
        // the count and the running total; every line is still read back before the order is placed.
        if (k === 'added' && p.items && p.items.length > 3) { k = 'addedMany'; p = { count: p.items.length, total: this.tools.total() }; }
        const out = (P.say[k] || E.say[k])(this._localise(p, code));
        // A line can have a few ways of saying it (so the agent does not sound like a recording).
        // The choice depends on the turn number, so the call language and the English meaning match.
        return Array.isArray(out) ? out[(this.transcript.length + i) % out.length] : out;
      }).join(' ');
    }
    // Product names are said the short way ("Parachute 500 ml", not "Parachute Coconut Oil 500 ml"),
    // and in a list, packs of the same product are said together: "Parachute 500 ml 12 pieces and
    // 200 ml 8 pieces" (not in English, where "8 200 ml" would read badly). Only the call language changes.
    // A callback time is kept raw ("today 17:00", "15:00-17:00") and each language file words it.
    _localise(p, code) {
      const q = Object.assign({}, p);
      const short = (n) => { const s = typeof n === 'string' && this.cat.spokenByLabel(n); return s ? s.short : n; };
      if (q.name) q.name = short(q.name);
      if (Array.isArray(q.names)) q.names = q.names.map(short);
      for (const key of ['items', 'lines', 'alts']) {
        if (!Array.isArray(q[key]) || !q[key].length || typeof q[key][0] !== 'object') continue;
        const list = q[key].map((x) => Object.assign({}, x, { _s: this.cat.spokenByLabel(x.name) }));
        if (code !== 'en' && key !== 'alts') {
          // keep packs of one product next to each other, in the order they first appear
          const order = [];
          list.forEach((x) => { const k = x._s ? x._s.prefix : x.name; if (!order.includes(k)) order.push(k); });
          const rank = (x) => order.indexOf(x._s ? x._s.prefix : x.name);
          list.sort((a, b) => rank(a) - rank(b));
          list.forEach((x, i) => {
            const prev = list[i - 1];
            x.name = x._s && prev && prev._s && prev._s.prefix === x._s.prefix ? x._s.size : short(x.name);
          });
        } else list.forEach((x) => { x.name = short(x.name); });
        q[key] = list.map((x) => { delete x._s; return x; });
      }
      if (p.whenRaw) q.when = (this.pack(code).when || this.packs.en.when)(p.whenRaw);
      return q;
    }

    _finish(extra) {
      const turn = {
        who: 'agent', lang: this.lang, text: this._render(this.lang), en: this._render('en'),
        tools: this.tools.log.slice(this.logStart), ended: this.ended, pending: this.pending && this.pending.type,
        cart: this.tools.lines(), total: this.tools.total(), mode: (extra && extra.mode) || 'rules',
      };
      this.transcript.push(turn);
      this.lastAgent = this.parts.slice();
      return turn;
    }

    // Ask a question and remember that we are waiting for its answer.
    _ask(pending, key, params) {
      const cur = this.pending;
      if (cur && CLARIFY.includes(cur.type) && !cur.reasked && !this._sameQ(cur, pending)) this.parked.push(cur);
      this.pending = pending;
      this._say(key, params);
    }
    // Same question again (e.g. "make Parachute 15" while we asked which Parachute size): not parked twice.
    _sameQ(a, b) { return a.type === b.type && a.sku === b.sku && String(a.options) === String(b.options); }
    // A product got its line: forget any parked question about it.
    _unpark(sku) { this.parked = this.parked.filter((q) => q.sku !== sku && !(q.options || []).includes(sku)); }
    // Ask a parked question again (once). Returns true if there was one.
    _resumeParked() {
      const q = this.parked.pop();
      if (!q) return false;
      q.reasked = true;
      this.pending = q;
      this._reask();
      return true;
    }

    // Repeat the open question (used after side questions and off-topic remarks).
    _reask() {
      const p = this.pending;
      if (!p) return this._say('anythingElse');
      const name = p.sku ? this.cat.label(p.sku) : null;
      switch (p.type) {
        case 'identity': return this._say('greetAsk', { shop: this.r.Retailer_Name });
        case 'pitch': return this._say('pitchAgain', { items: p.items });
        case 'correct': return this._say('changeWhat');
        case 'askQty': return this._say('askQty', { name, usual: p.usual });
        case 'whichPack': return this._say('whichPack', { family: p.family, sizes: p.options.map((s) => this.cat.product(s).Pack_Size), qty: p.qty });
        case 'remind': return this._say('remind', { name, qty: p.qty });
        case 'suggest': return this._say(p.say[0], p.say[1]);
        case 'bigQty': return this._say('bigQty', { name, qty: p.qty, usual: p.usual });
        case 'whichProduct': return this._say('whichProduct', { names: p.options.map((s) => this.cat.label(s)) });
        case 'confirmPick': return this._say(p.large ? 'confirmPickLarge' : 'confirmPick', { name });
        case 'overStock': return this._say('overStock', { name, available: p.available, short: p.asked - p.available });
        case 'unitClarify': return this._say('boxUnits', { name });
        case 'crossSell': return this._say('crossSellAgain', this.plan.crossSell);   // short: the pitch was already heard
        case 'confirm': return this._say('confirmAsk');
        case 'checkHeard': return this._say('checkHeard', { items: p.items.map((i) => ({ qty: i.qty, name: this.cat.label(i.sku) })) });
        case 'whichForQty': return this._say('whichForQty', { qty: p.qty });
        default: return this._say(p.type === 'order' ? 'askOrder' : 'anythingElse');
      }
    }

    // ---------- call start ----------

    start() {
      this._begin();
      // Identity first: nothing about the shop's history is said until the person confirms (CS15).
      this._ask({ type: 'identity' }, 'greet', { shop: this.r.Retailer_Name });
      return this._finish();
    }

    // Opening offer after the person is confirmed, the way a salesperson opens:
    // "Last time you took 12 X and 8 Y, about 11 days ago. Shall I send the same again?"
    _pitch() {
      // A shop called before: keep the promise made last time ("calling back as you asked").
      const lc = this.lastCall;
      if (lc && !this.saidLast) { this.saidLast = true; if (lc.complaint) this._say('lastComplaint'); else if (lc.outcome === 'callback') this._say('callingBack'); }
      const src = this.plan.pitch.length ? this.plan.pitch : this.plan.remind.slice(0, 2);
      const items = src.map((l) => ({ sku: l.sku, qty: l.repeatQty, name: l.name }));
      if (items.length) this._ask({ type: 'pitch', items }, 'pitch', { items, days: Math.min(...src.map((l) => l.daysSince)) });
      else this._ask({ type: 'order' }, 'nothingDue');
    }

    // Products from the shop's own history that are due and not yet in today's order.
    _dueNotInCart() {
      const inCart = new Set(this.tools.state.cart.map((l) => l.sku));
      return this.plan.pitch.concat(this.plan.remind).filter((l) => !inCart.has(l.sku));
    }

    /* "What should I take?" -> what is due, from their own buying, offered as a yes/no.
     * If nothing is due, the one cross-sell is the advice. */
    _advise() {
      const due = this._dueNotInCart().slice(0, 3);
      if (due.length) {
        const items = due.map((l) => ({ sku: l.sku, qty: l.repeatQty, name: l.name }));
        return this._ask({ type: 'pitch', items }, 'advice', { items });
      }
      if (this._offerCrossSell('adviceNew')) return;
      this._say('nothingDueNow');
      this._ask({ type: 'order' }, 'askOrder');
    }

    /* "What did I buy last time?" -> the newest lines of their history, then "same again?". */
    _lastOrder() {
      const recent = this.plan.recent.slice(0, 3);
      if (!recent.length) { this._say('noHistory'); return this._ask({ type: 'order' }, 'askOrder'); }
      this._say('lastOrder', { items: recent.map((l) => ({ name: l.name, qty: l.last })), days: recent[0].daysSince });
      // "Same again?" only for lines the distributor can fully supply, so "same" is really the same.
      const items = recent.filter((l) => l.stock >= l.last).map((l) => ({ sku: l.sku, qty: l.last, name: l.name }));
      if (items.length) this._ask({ type: 'pitch', items }, 'sameAgain', { items });
      else this._ask({ type: 'order' }, 'askOrder');
    }

    /* "What else do you have?" -> the brands, then one product picked for this shop. */
    _catalogue() {
      this._say('catalog');
      if (!this._offerCrossSell('forYou')) this._reask();
    }

    // The one cross-sell of the call (if the planner found one, it is in stock and not yet offered).
    _offerCrossSell(key) {
      const cs = this.plan.crossSell, T = this.tools;
      if (!cs || this.crossSellDone || T.state.cart.some((l) => l.sku === cs.sku) || T.check_stock(cs.sku).units < cs.qty) return false;
      this.crossSellDone = true;
      this.focus = cs.sku;            // "how much margin on it?" now means this product
      this._ask({ type: 'crossSell' }, key || 'crossSell', cs);
      return true;
    }

    /* "What sells most around here?" -> what the other shops in this city buy most (Purchase_History),
     * then the best of those this shop does not keep yet, as a small first lot. */
    _areaBest() {
      const a = this.planner.area(this.r.Retailer_ID);
      if (!a.peers || !a.top.length) return this._catalogue();
      const gap = a.gaps.find((g) => !this.declined.has(g.sku) && !this.tools.state.cart.some((l) => l.sku === g.sku)) || null;
      this._say('areaBest', { place: a.place, peers: a.peers, items: a.top.map((t) => ({ name: t.name, qty: t.shops })) });
      if (!gap) return this._reask();
      this.tools.check_stock(gap.sku);
      return this._suggest(gap.sku, gap.qty, 'areaGap', { name: gap.name, qty: gap.qty, shops: gap.shops });
    }

    /* "Anything new?" -> products shops of the same type buy and this shop has never stocked (no launch
     * data exists, so the agent says what it really knows). */
    _whatsNew() {
      const first = this.planner.newForShop(this.r.Retailer_ID)
        .find((x) => !this.declined.has(x.sku) && !this.tools.state.cart.some((l) => l.sku === x.sku));
      if (!first) return this._catalogue();
      this.tools.check_stock(first.sku);
      return this._suggest(first.sku, first.qty, 'whatsNew', { name: first.name, qty: first.qty, share: first.share, outletType: first.outletType });
    }

    // Offer one product with a quantity ("shall I add 5 to try?"); yes adds it, no is remembered.
    _suggest(sku, qty, key, params, extra) {
      this.focus = sku;
      return this._ask(Object.assign({ type: 'suggest', sku, qty, say: [key, params] }, extra || {}), key, params);
    }

    // Packs of the product being discussed, for sizes said without a product name.
    _sizesInFocus(list) {
      const P = this.pending || {};
      const seed = (P.options && P.options.length && P.options) || (P.sku && [P.sku]) || (this.focus && [this.focus]) || [];
      const names = new Set(seed.map((x) => this.cat.product(x).Product_Name));
      const fam = this.cat.products.filter((x) => names.has(x.Product_Name));
      const out = [];
      for (const z of list || []) {
        const hit = fam.find((x) => x.pack.base === z.base && x.pack.kind === z.kind);
        if (hit) out.push({ q: { size: { base: z.base, kind: z.kind } }, qty: z.qty, unit: z.unit, matches: [hit], converted: null, text: '' });
      }
      return out;
    }

    // ---------- main entry ----------

    /* respond(text, opts)
     *   opts.parsed      use this parsed turn instead of the rule parser (LLM mode)
     *   opts.freeAnswer  LLM's answer to an off-topic question (said before steering back)
     *   opts.confidence  speech-to-text confidence 0..1; low confidence -> repeat back before acting (CS18) */
    respond(text, opts) {
      opts = opts || {};
      this.transcript.push({ who: 'retailer', text, lang: this.lang });
      this._begin();
      if (this.ended) { this._say('goodbye'); return this._finish(); }
      const p = opts.parsed || this.understand(text);
      this._handle(p, text, opts);
      if (!this.parts.length) this._say('notUnderstood');
      return this._finish({ mode: opts.parsed ? 'llm' : 'rules' });
    }

    understand(text) {
      return Understand.parse(text, { lang: this.lang, common: this.common, packs: this.packs, catalog: this.cat });
    }

    /* True when the rules found nothing they can act on: in Auto mode the app then asks the LLM. */
    isUnclear(p) {
      const I = p.intents;
      return !p.items.length && p.bareQty === null && !p.sizeOnly && !p.switchTo && I.size === 0;
    }

    _end(key, params, outcome) {
      this._say(key, params);
      this.tools.end_call(outcome);
      this.pending = null;
      this.ended = true;
    }

    _when(p) { return p.time || this.r.Preferred_Calling_Window; }

    /* Does the reply name this shop? Compared by consonant outline, so the mic writing the name in
     * Hindi letters ("प्रोविजन स्टोर" for "Provision Store", "गुप्ता" for "Gupta") still matches.
     * Words of the shop name with 5+ letters; the first 3 consonants must match. */
    _namesShop(text) {
      const outline = (w) => {
        const t = String(w).toLowerCase()
          .replace(/[\u0900-\u097f]/g, (ch) => DEVA_LATIN[ch] !== undefined ? DEVA_LATIN[ch] : '')
          .replace(/([bcdgjkpt])h/g, '$1').replace(/sh/g, 's').replace(/w/g, 'v').replace(/[zq]/g, (c) => (c === 'z' ? 'j' : 'k'))
          .replace(/[^a-z]/g, '').replace(/[aeiouy]/g, '');
        return t.slice(0, 3);
      };
      const said = new Set(String(text).split(/[\s,.!?।]+/).filter((w) => w.length >= 3).map(outline).filter((o) => o.length === 3));
      return this.r.Retailer_Name.split(/\s+/).filter((w) => w.length >= 5).some((w) => said.has(outline(w)));
    }

    _handle(p, text, opts) {
      const I = p.intents, T = this.tools;
      if (I.has('needsStock')) I.delete('stockQ');        // "stock kam hai" = they need it, not "do you have it?"
      // "Haan, confirm kar dijiye" = "that's all, place it", not "yes, I want more". With an order taken it
      // closes like "bas" (any open product question first, then the read-back, which still needs its own yes).
      // With nothing ordered yet it changes nothing: the agent asks what to send.
      if (I.has('placeOrder') && T.state.cart.length && !p.items.length && p.bareQty === null && !I.has('no') && !I.has('price')) I.add('done');
      const pend = this.pending ? this.pending.type : null;

      // 0. Language switch: answer in the new language from this turn on, keep everything else (CS05).
      if (p.switchTo && this.packs[p.switchTo] && p.switchTo !== this.lang) {
        this.lang = p.switchTo;
        this._say('switched', { langName: this.pack().name });  // English meaning names the new language
        const onlySwitch = !p.items.length && p.bareQty === null && [...I].every((k) => ['yes', 'greeting', 'thanks'].includes(k));
        if (onlySwitch && !I.has('yes')) { this._reask(); return; }
      }

      // 1. Requests that end the call, most serious first.
      if (I.has('dnc')) { T.set_dnc(text); return this._end('dnc', {}, 'do_not_call'); }
      if (I.has('wrongPerson') || (pend === 'identity' && I.has('no') && !I.has('yes') && !p.items.length)) {
        T.verify_identity('wrong_person');
        return this._end('wrongPerson', {}, 'wrong_person');      // nothing about the shop is said (CS15)
      }
      if (I.has('ownerAway') && pend === 'identity') {
        T.verify_identity('proxy');
        T.schedule_callback(this._when(p), 'owner_not_available');
        return this._end('ownerAway', { whenRaw: this._when(p) }, 'callback');
      }
      if (I.has('human')) {
        T.request_human(text);
        if (I.has('complaint')) T.log_complaint(text);
        return this._end('human', { whenRaw: this._when(p) }, 'human_escalation');   // never obstruct (CS10)
      }
      if (I.has('busy') && !p.items.length) {
        T.schedule_callback(this._when(p), 'retailer_busy');
        return this._end('busy', { whenRaw: this._when(p) }, 'callback');           // no order pushed (CS02)
      }

      // 2. Identity: a "yes", a greeting back, or simply starting to order confirms the shop.
      if (pend === 'identity') {
        const asks = ['price', 'stockQ', 'advice', 'history', 'catalog'].some((k) => I.has(k));
        if (I.has('yes') || I.has('greeting') || p.items.length || asks) {
          T.verify_identity('yes');
          this.pending = null;
          if (I.has('whoAreYou')) this._say('whoAmI');        // "yes, who is this?" -> answer, then carry on
          if (!p.items.length && !asks && !I.has('complaint') && !I.has('notInterested') && !I.has('stockedUp')) return this._pitch();
        } else if (I.has('notInterested')) {
          return this._end('notInterested', {}, 'no_order');
        } else if (I.has('whoAreYou')) {
          this._say('whoAmI'); return this._reask();
        } else if (this._namesShop(text)) {
          // "Jadhav Provision Store, Rajesh bol raha hai" (even misheard by the mic): they named the shop.
          T.verify_identity('yes');
          this.pending = null;
          return this._pitch();
        } else {
          // Not understood: ask again; then "just say yes or no"; then a callback instead of a loop.
          this.idTries = (this.idTries || 0) + 1;
          if (this.idTries === 1) return this._reask();
          if (this.idTries === 2) return this._say('greetAskYesNo', { shop: this.r.Retailer_Name });
          T.schedule_callback(this._when(p), 'line_unclear');
          return this._end('lineUnclear', { whenRaw: this._when(p) }, 'callback');
        }
      }

      // 3. Things we record and then carry on with the call.
      if (I.has('complaint')) T.log_complaint(text);
      // A number inside a complaint ("2 bottles came broken") is part of the complaint, not an order.
      if (I.has('complaint')) { p.bareQty = null; I.delete('delivery'); }   // "delivery was late" is a complaint, not a question
      if (I.has('competitor')) T.log_insight(text, 'competitor');
      // "Dabur is giving a scheme" is market news, not a discount request for us.
      const discountAsk = I.has('discount') && (!I.has('competitor') || !!p.conditional);
      if (discountAsk) T.request_discount(text, this.focus);
      const sideKeys = [];
      if (I.has('complaint')) sideKeys.push(['complaint']);
      if (discountAsk) sideKeys.push(p.conditional ? ['discountCond', { qty: p.conditional.elseQty }] : ['discount']);
      if (I.has('competitor') && !I.has('stockedUp') && !I.has('notInterested')) sideKeys.push(['insight']);
      for (const [k, prm] of sideKeys) this._say(k, prm);

      // 4. Low speech-recognition confidence: repeat back what we heard before changing the order (CS18).
      if (typeof opts.confidence === 'number' && opts.confidence < 0.6 && p.items.some((i) => i.qty !== null)) {
        const items = p.items.filter((i) => i.qty !== null && Array.isArray(i.matches) && i.matches.length === 1)
          .map((i) => ({ sku: i.matches[0].SKU_ID, qty: i.qty }));
        if (items.length) return this._ask({ type: 'checkHeard', items }, 'checkHeard', { items: items.map((i) => ({ qty: i.qty, name: this.cat.label(i.sku) })) });
      }

      // 4b. Money or sales are tight ("paise nahi hai", "dhandha manda hai"): noted for the sales team,
      // and ONE smaller lot is offered (the item that runs out first, half the usual quantity).
      if (I.has('noMoney') && !p.items.length && p.bareQty === null) {
        T.log_insight(text, 'cash_or_slow_sales');
        if (!this.smallOffered && !T.state.cart.length) {
          this.smallOffered = true;
          const l = this.plan.pitch.concat(this.plan.remind)[0];
          const qty = l ? Math.min(T.check_stock(l.sku).units, Math.max(1, Math.round(l.repeatQty / 2))) : 0;
          if (qty >= 1) return this._suggest(l.sku, qty, 'smallerOrder', { name: l.name, qty, value: qty * l.price }, { endIfNo: true });
        }
        if (T.state.cart.length) return this._readBack();
        return this._end('notInterested', {}, 'no_order');
      }

      // 5. Cancel / not interested / stocked up.
      if (I.has('cancelOrder')) { if (T.state.cart.length) T.clear_cart(); this._say('cancelled'); return this._ask({ type: 'order' }, 'anythingElse'); }
      if ((I.has('notInterested') || I.has('stockedUp')) && !p.items.length && p.bareQty === null) {
        if (I.has('stockedUp') && !I.has('competitor')) T.log_insight(text, 'stocked_up');
        if (I.has('competitor')) this._say('insight');
        if (!T.state.cart.length) return this._end(I.has('stockedUp') ? 'stockedUp' : 'notInterested', {}, 'no_order');
        return this._readBack();                       // they already ordered something: confirm that, nothing more
      }

      // 6. "Same as last time" / "send what you suggested" / "yes" to the opening offer.
      // "Yes, what you suggested" / "baaki aap dekh lo" while another question is open (a cross-sell,
      // "the big one = 1 litre?") is a plain yes to that question, and after the shopkeeper said no
      // to the opening offer it never brings that offer back.
      if (I.has('acceptSuggestion') && ((pend && pend !== 'pitch') || this.pitchDeclined)) { I.delete('acceptSuggestion'); I.add('yes'); }
      const acceptPitch = I.has('acceptSuggestion') || I.has('sameAsLast') || (pend === 'pitch' && I.has('yes') && !I.has('no') && !I.has('vague') && !p.items.length && p.bareQty === null);
      if (acceptPitch && (pend === 'pitch' || I.has('sameAsLast') || I.has('acceptSuggestion'))) {
        // "what you suggested" wins over "same as last time" if a sentence somehow has both
        const src = I.has('sameAsLast') && !I.has('acceptSuggestion') ? this.plan.pitch.concat(this.plan.remind).map((l) => ({ sku: l.sku, qty: l.repeatQty }))
          : (this.pending && this.pending.items) || this.plan.pitch.map((l) => ({ sku: l.sku, qty: l.repeatQty }));
        this.pending = null;
        this._addMany(src);
        if (!p.items.length) return this._afterAdd();
      }

      // 6b. Sales questions: "what should I take?", "what did I buy last time?", "what else do you have?"
      if (!p.items.length && p.bareQty === null) {
        if (I.has('areaBest')) return this._areaBest();          // "what sells most around here?"
        if (I.has('whatsNew') && !I.has('done')) return this._whatsNew();   // "anything new?"
        if (I.has('history')) return this._lastOrder();
        if (I.has('advice')) return this._advise();
        if (I.has('catalog') && !I.has('done')) return this._catalogue();
      }

      // 6c. "500 ml ke 15 aur 200 ml ke 10" with no product named: packs of the product being discussed.
      if (!p.items.length && (p.sizeQtys || []).some((z) => z.qty !== null)) {
        const items = this._sizesInFocus(p.sizeQtys);
        if (items.length) {
          if (this.pending && CLARIFY.includes(this.pending.type)) this.pending = null;
          p.items = items;
          p.bareQty = null;
        }
      }

      // 7. Products mentioned in this sentence. Products still waiting from an earlier sentence
      // ("10 Parachute and 2 dozen Livon" while we asked the Parachute size) stay in the queue.
      if (p.items.length) {
        if (!I.has('done')) this.closing = false;           // more products: they are not done after all
        this.queue = p.items.concat(this.queue);
        return this._drainQueue(I);
      }

      // 8. Short answers to the open question.
      if (pend && this._answerPending(p, I)) return;

      // 9. A quantity on its own: applies to the product in focus ("15 kar do" -> CS04).
      if (p.bareQty !== null) {
        if (p.bareUnit === 'box') return this._ask({ type: 'unitClarify', sku: this.focus }, 'boxUnits', { name: this.focus && this.cat.label(this.focus) });
        if (this.focus) return this._setQty(this.focus, p.bareQty, I, true);
        return this._ask({ type: 'whichForQty', qty: p.bareQty }, 'whichForQty', { qty: p.bareQty });
      }

      // 10. "A few more than last time": never guess a number (CS11).
      // ("aur kuch nahi" = "nothing more" also contains "kuch" = "some", so "done"/"no" win.)
      // "kuch discount doge?" also has "kuch": a question or complaint is not a vague order.
      const other = ['discount', 'price', 'stockQ', 'total', 'delivery', 'credit', 'complaint', 'competitor', 'whoAreYou'].some((k) => I.has(k));
      if (I.has('vague') && !I.has('done') && !I.has('no') && !other) {
        const sku = this.focus || (this.plan.pitch[0] && this.plan.pitch[0].sku);
        const line = sku && this.plan.lines.find((l) => l.sku === sku);
        if (sku) this.pending = { type: 'askQty', sku };
        return this._say('vague', { name: sku && this.cat.label(sku), last: line && line.last });
      }

      // 11. "That's all" / "no" to "anything else?" -> one cross-sell, then read back.
      // A product question still open ("only 11 in stock, write 11?") is asked once more before
      // closing, never dropped: "bas itna hi" must not end a call with the order lost.
      if (I.has('done') && this.pending && CLARIFY.includes(this.pending.type) && !this.pending.reasked) { this.parked.push(this.pending); this.pending = null; }
      if (I.has('done')) this.closing = true;
      if (I.has('done') || (I.has('no') && ['anythingElse', 'order', 'pitch'].includes(pend))) return this._wrapUp(pend === 'pitch' && !T.state.cart.length);

      // 12. Questions.
      const answered = this._answerQuestion(p, I);
      if (answered === 'repeat') return;
      if (answered) { this._reask(); return; }

      // 13. Small talk and anything else: answer briefly, then back to the order.
      if (sideKeys.length) return this._reask();
      if (I.has('howAreYou')) { this._say('howAreYou'); return this._reask(); }
      if (I.has('thanks')) { this._say('thanks'); return this._reask(); }
      if (I.has('greeting') || I.has('yes')) return this._reask();
      if (opts.freeAnswer) {   // a string, or {text, en} with the English meaning for the screen
        this.parts.push(['__free', typeof opts.freeAnswer === 'string' ? { text: opts.freeAnswer } : opts.freeAnswer]);
        return this._reask();
      }
      if (p.switchTo) return this._reask();
      this._say(text.trim().split(/\s+/).length >= 4 ? 'offTopic' : 'notUnderstood');
      this._reask();
    }


    // ---------- order lines ----------

    // Add several (sku, qty) lines, capped at stock, and say what was added.
    _addMany(list) {
      const added = [];
      for (const it of list) {
        const avail = this.tools.check_stock(it.sku).units;
        const qty = Math.min(it.qty, avail);
        if (qty >= 1 && this.tools.set_line(it.sku, qty).ok) added.push({ qty, name: this.cat.label(it.sku) });
        this.focus = it.sku;
      }
      if (added.length) this._say('added', { items: added });
    }

    // Work through the products of one sentence; stop at the first one that needs a question.
    _drainQueue(I) {
      const added = [];
      while (this.queue.length) {
        const it = this.queue.shift();
        const res = this._resolveItem(it, I, added);
        if (res === 'asked') { if (added.length) this.parts.splice(this.parts.length - 1, 0, ['added', { items: added }]); return; }
      }
      if (added.length) this._say('added', { items: added });
      if (I.has('done')) return this._wrapUp(false);
      // A change made during the read-back is followed by a fresh full read-back (CS17).
      if (this._wasConfirming) { this._wasConfirming = false; if (!this.pending || ['confirm', 'correct', 'anythingElse'].includes(this.pending.type)) return this._readBack(); }
      if (added.length) return this._afterAdd();
      if (!this.parts.length) this._reask();
    }

    /* One product mention -> one exact product -> set its quantity.
     * Returns 'asked' when a question had to be asked (which size? how many? ...). */
    _resolveItem(it, I, added) {
      const m = it.matches;
      if (this.pending && ['confirm', 'correct'].includes(this.pending.type)) this._wasConfirming = true;   // a correction during read-back (CS17)
      // Which product exactly?
      if (!Array.isArray(m)) {                                   // "small Parachute": propose and confirm (CS12)
        return this._askQ({ type: 'confirmPick', sku: m.pick.SKU_ID, options: m.list.map((x) => x.SKU_ID), qty: it.qty, unit: it.unit, large: !!it.q.large },
          it.q.large ? 'confirmPickLarge' : 'confirmPick', { name: this.cat.label(m.pick.SKU_ID) });
      }
      if (!m.length) {
        if (it.q.size) {
          const fam = this.cat.match(Object.assign({}, it.q, { size: null }));
          const list = Array.isArray(fam) ? fam : fam.list;
          if (list.length) return this._askQ({ type: 'whichPack', options: list.map((x) => x.SKU_ID), family: this._family(list), qty: it.qty, unit: it.unit },
            'noSuchSize', { family: this._family(list), sizes: list.map((x) => x.Pack_Size) });
        }
        return this._askQ({ type: 'order' }, 'unknownProduct');
      }
      if (m.length > 1) {
        const fam = this._family(m);
        const sameName = m.every((x) => x.Product_Name === m[0].Product_Name);
        // A question ("Saffola price?") about several products: the one in the order or just discussed,
        // otherwise answer for all of them (no need to ask "which one?" just to give prices).
        if (it.qty === null && (I.has('price') || I.has('stockQ')) && !I.has('remove')) {
          // ...or the one pack of them this shop buys (answered with its margin, as a salesperson would)
          const bought = m.filter((x) => this.plan.lines.some((l) => l.sku === x.SKU_ID));
          const known = m.find((x) => x.SKU_ID === this.focus) || m.find((x) => this.tools.state.cart.some((l) => l.sku === x.SKU_ID))
            || (bought.length === 1 && bought[0]);
          if (known) { this._answerAbout(known.SKU_ID, I); return this._reaskOrDone(); }
          if (I.has('price') && m.length <= 4) {
            this._say('priceList', { items: m.map((x) => ({ name: this.cat.label(x.SKU_ID), price: this.tools.get_price(x.SKU_ID).billing })) });
            return this._reaskOrDone();
          }
        }
        // "Parachute ka stock kam hai": a salesperson does not list the sizes, they say what this shop
        // took last time ("500 ml 12 and 200 ml 8") and ask how many this time.
        if (sameName && it.qty === null && !I.has('remove') && !I.has('price') && !I.has('stockQ') && !I.has('sizes')) {
          const hist = m.map((x) => this.plan.lines.find((l) => l.sku === x.SKU_ID)).filter((l) => l && l.last > 0);
          const ids = m.map((x) => x.SKU_ID);
          if (hist.length === 1) {
            this.focus = hist[0].sku;
            return this._askQ({ type: 'askQty', sku: hist[0].sku, usual: hist[0].usual, options: ids }, 'familyLast', { items: [{ name: hist[0].name, qty: hist[0].last }] });
          }
          if (hist.length > 1) return this._askQ({ type: 'whichPack', options: ids, family: fam, qty: null, unit: null }, 'familyLast', { items: hist.map((l) => ({ name: l.name, qty: l.last })) });
        }
        if (sameName) return this._askQ({ type: 'whichPack', options: m.map((x) => x.SKU_ID), family: fam, qty: it.qty, unit: it.unit }, 'whichPack', { family: fam, sizes: m.map((x) => x.Pack_Size), qty: it.qty });
        return this._askQ({ type: 'whichProduct', options: m.map((x) => x.SKU_ID), qty: it.qty, unit: it.unit }, 'whichProduct', { names: m.map((x) => this.cat.label(x.SKU_ID)) });
      }
      let sku = m[0].SKU_ID, qty = it.qty;
      // "Saffola Gold 10 litre" = ten 1-litre packs (workbook rule). If the distributor cannot supply
      // that, another pack of the same product that makes the same volume (2 x 5 litre) is used.
      if (it.converted && qty && this.cat.stockFor(this.tools.dist, sku).units < qty) {
        const vol = qty * m[0].pack.base;
        const fit = this.cat.products.filter((x) => x.Product_Name === m[0].Product_Name && x.pack.kind === m[0].pack.kind && vol % x.pack.base === 0 && x.SKU_ID !== sku)
          .filter((x) => this.cat.stockFor(this.tools.dist, x.SKU_ID).units >= vol / x.pack.base).sort((a, b) => a.pack.base - b.pack.base)[0];
        if (fit) {
          this._say('outOfStock', { name: this.cat.label(sku), alts: [this.cat.label(fit.SKU_ID)] });
          sku = fit.SKU_ID; qty = vol / fit.pack.base;
        }
      }
      this.focus = sku;
      return this._withSku(sku, qty, it.unit, I, added);
    }

    _askQ(pending, key, params) { this._ask(pending, key, params); return 'asked'; }

    // We know the product; now the quantity.
    _withSku(sku, qty, unit, I, added) {
      const name = this.cat.label(sku);
      if (I.has('remove')) {
        const r = this.tools.remove_line(sku);
        if (r.ok) this._say('removed', { name });
        return 'done';
      }
      if (unit === 'box') return this._askQ({ type: 'unitClarify', sku }, 'boxUnits', { name });        // CS07
      if (unit === 'fraction') return this._askQ({ type: 'askQty', sku }, 'fraction', {});
      if (qty === null) {
        // A question about the product ("price of Livon 100 ml?") is answered, not turned into an order line.
        if (I.has('price') || I.has('stockQ') || I.has('sizes')) { this._answerAbout(sku, I); return this._reaskOrDone(); }
        if (I.has('vague')) {
          const line = this.plan.lines.find((l) => l.sku === sku);
          return this._askQ({ type: 'askQty', sku }, 'vague', { name, last: line && line.last });
        }
        const line = this.plan.lines.find((l) => l.sku === sku);
        return this._askQ({ type: 'askQty', sku, usual: line && line.usual }, 'askQty', { name, usual: line && line.usual });
      }
      return this._setQty(sku, qty, I, false, added);
    }

    _reaskOrDone() { if (!this.queue.length) this._reask(); return 'asked'; }

    // Try to set the quantity; turn a refusal from the tool into the right question.
    _setQty(sku, qty, I, standalone, added) {
      const name = this.cat.label(sku);
      const before = this.tools.state.cart.find((l) => l.sku === sku);
      // Same quantity as already in the order: nothing changes (no tool call, no "changed" line,
      // and a read-back the shopkeeper already heard stays valid).
      const same = before && before.qty === qty;
      // Much more than this shop usually takes (3x, and at least 20): check once before writing it.
      // Catches a mis-heard number ("13" heard as "300") before it reaches the distributor.
      const usual = (this.plan.lines.find((l) => l.sku === sku) || {}).usual;
      this.bigOk = this.bigOk || new Set();
      if (!same && usual && qty > Math.max(3 * usual, 20) && !this.bigOk.has(sku + ':' + qty)) {
        return this._askQ({ type: 'bigQty', sku, qty, usual }, 'bigQty', { name, qty, usual });
      }
      const r = same ? { ok: true } : this.tools.set_line(sku, qty);
      if (r.ok) {
        this.pending = this.pending && ['askQty', 'unitClarify', 'overStock', 'whichForQty', 'confirmPick', 'whichPack', 'whichProduct', 'checkHeard', 'bigQty'].includes(this.pending.type) ? null : this.pending;
        this._unpark(sku);
        if (same) { /* nothing to say */ }
        else if (before) this._say('updated', { name, qty });                          // 10 -> 15 replaces (CS04)
        else if (added) added.push({ qty, name }); else this._say('added', { items: [{ qty, name }] });
        if (standalone) { if (this.pending && ['confirm', 'correct'].includes(this.pending.type)) return this._readBack(); return this._afterAdd(); }
        return 'done';
      }
      if (r.error === 'over_stock') return this._askQ({ type: 'overStock', sku, available: r.available, asked: qty }, 'overStock', { name, available: r.available, short: qty - r.available }); // CS13
      if (r.error === 'out_of_stock') {                                                 // CS03
        const alts = this.cat.substitutes(this.tools.dist, sku, 2);
        this._say('outOfStock', { name, alts: alts.map((s) => this.cat.label(s)) });
        if (alts.length) return this._askQ({ type: 'oosAlt', sku, alts, qty }, 'anythingElse');
        return this._askQ({ type: 'anythingElse' }, 'anythingElse');
      }
      return this._askQ({ type: 'askQty', sku }, 'askQty', { name });
    }

    // After something was added: finish products still waiting from earlier, then "anything else?".
    _afterAdd() {
      if (this.queue.length) return this._drainQueue(new Set());
      if (this._resumeParked()) return;
      if (this.closing) return this._wrapUp(false);
      this._ask({ type: 'anythingElse' }, 'anythingElse');
    }

    /* The shopkeeper is done adding. Before reading back, like a good salesperson:
     *   1. products they mentioned that still need an answer (size? how many?) — never dropped
     *   2. ONE reminder from their own history: "last time you also took X, shall I add it?"
     *   3. ONE cross-sell (CS14)
     *   4. read back and ask to confirm */
    _wrapUp(declinedPitch) {
      const T = this.tools;
      if (this.queue.length) return this._drainQueue(new Set());
      if (this.parked.length) { this._say('beforeClose'); return this._resumeParked(); }
      if (!T.state.cart.length) {
        if (declinedPitch) return this._ask({ type: 'order' }, 'askOrder');
        return this._end('notInterested', {}, 'no_order');
      }
      if (!this.remindDone && !declinedPitch && !this.pitchDeclined) {
        const l = this._dueNotInCart()[0];
        if (l) {
          this.remindDone = true;
          const qty = Math.min(l.repeatQty, T.check_stock(l.sku).units);
          this.focus = l.sku;
          if (qty >= 1) return this._ask({ type: 'remind', sku: l.sku, qty }, 'remind', { name: l.name, qty });
        }
      }
      if (this._offerCrossSell()) return;
      return this._readBack();
    }

    _readBack() {
      const T = this.tools;
      if (!T.state.cart.length) return this._ask({ type: 'order' }, 'emptyOrder');
      const rb = T.read_back();
      this._ask({ type: 'confirm', version: rb.version }, 'readBack', { lines: rb.lines.map((l) => ({ qty: l.qty, name: l.name })), total: rb.total });
    }

    _family(list) {
      const names = [...new Set(list.map((x) => x.Product_Name))];
      return names.length === 1 ? names[0] : list[0].Brand;
    }

    // ---------- answers to the open question ----------

    /* Returns true if the sentence was an answer to the pending question. */
    _answerPending(p, I) {
      const P = this.pending, T = this.tools;
      if (!P) return false;                     // no open question (e.g. after a side answer): nothing to answer
      const yes = I.has('yes') && !I.has('no'), no = I.has('no') && !I.has('yes');
      switch (P.type) {
        case 'pitch':
          if (no) { this.pitchDeclined = true; this.pending = null; this._say('crossSellNo'); this._ask({ type: 'order' }, 'askOrder'); return true; }
          return false;
        case 'bigQty':
          if (yes || p.bareQty !== null) {
            const qty = p.bareQty !== null ? p.bareQty : P.qty;
            this.pending = null;
            this.bigOk.add(P.sku + ':' + qty);          // they confirmed this number: do not ask again
            this._setQty(P.sku, qty, I, true);
            return true;
          }
          if (no) { this._ask({ type: 'askQty', sku: P.sku, usual: P.usual }, 'askQty', { name: this.cat.label(P.sku), usual: P.usual }); return true; }
          return false;
        case 'remind':
          if (yes || p.bareQty !== null) {
            this.pending = null;
            const r = T.set_line(P.sku, p.bareQty !== null ? p.bareQty : P.qty);
            if (r.ok) this._say('added', { items: [{ qty: r.after, name: this.cat.label(P.sku) }] });
            else if (r.error === 'over_stock') return this._ask({ type: 'overStock', sku: P.sku, available: r.available, asked: p.bareQty }, 'overStock', { name: this.cat.label(P.sku), available: r.available, short: p.bareQty - r.available }), true;
            this._wrapUp(false);
            return true;
          }
          if (no || I.has('done') || I.has('notInterested')) { this.pending = null; this._say('crossSellNo'); this._wrapUp(false); return true; }
          return false;
        case 'askQty': case 'unitClarify': case 'whichForQty':
          if (p.bareQty !== null && p.bareUnit !== 'box') {
            const sku = P.sku || this.focus;
            if (!sku) return false;
            this.pending = null;
            this._setQty(sku, p.bareQty, I, true);
            return true;
          }
          if ((no || (P.reasked && I.has('done'))) && P.type === 'askQty') { this.pending = null; I.has('done') ? this._wrapUp(false) : this._afterAdd(); return true; }
          // "haan" / "bas" to "how many? you usually take 35": offer the usual quantity instead of asking
          // the same question again.
          if ((yes || I.has('done')) && P.type === 'askQty') {
            const l = this.plan.lines.find((x) => x.sku === P.sku);
            const qty = Math.min(P.usual || (l && (l.usual || l.last)) || 0, T.check_stock(P.sku).units);
            if (qty >= 1) {
              if (I.has('done')) this.closing = true;
              this.pending = null;
              this._suggest(P.sku, qty, 'takeUsual', { name: this.cat.label(P.sku), qty }, { usualOffer: true });
              return true;
            }
          }
          return false;
        case 'whichPack': case 'whichProduct': case 'confirmPick': {
          let sku = null;
          const opts = P.options;
          if (P.type === 'confirmPick' && yes) sku = P.sku;
          else if (p.sizeOnly) { const hit = opts.find((s) => this.cat.product(s).pack.base === p.sizeOnly.base && this.cat.product(s).pack.kind === p.sizeOnly.kind); sku = hit || null; }
          else if (p.bareQty !== null) {
            // "500" said as the size; or "1" / "2" meaning the first / second option
            const hit = opts.find((s) => this.cat.product(s).pack.amount === p.bareQty);
            if (hit) sku = hit; else if (opts.length > 1 && p.bareQty >= 1 && p.bareQty <= opts.length && Number.isInteger(p.bareQty) && P.qty !== null) sku = opts[p.bareQty - 1];
          } else if (p.items.length === 0) {
            const t = p.tokens;
            const W = this.common.PRODUCT_WORDS;
            if (t.some((w) => W.small.includes(w))) sku = opts[0];
            else if (t.some((w) => W.large.includes(w))) sku = opts[opts.length - 1];
          }
          if (P.type === 'confirmPick' && no) { this.pending = null; this._ask({ type: 'whichPack', options: opts, family: this._family(opts.map((s) => this.cat.product(s))), qty: P.qty, unit: P.unit }, 'whichPack', { family: this._family(opts.map((s) => this.cat.product(s))), sizes: opts.map((s) => this.cat.product(s).Pack_Size) }); return true; }
          // A re-asked question answered "no" / "leave it": drop that product.
          if (!sku && P.reasked && (no || I.has('done'))) { this.pending = null; I.has('done') ? this._wrapUp(false) : this._afterAdd(); return true; }
          if (!sku) return false;
          this.pending = null;
          this.focus = sku;
          this._unpark(sku);
          const added = [];
          const r = this._withSku(sku, P.qty, P.unit, I, added);
          if (added.length) this._say('added', { items: added });
          if (r !== 'asked') { if (I.has('done') && !this.queue.length) this._wrapUp(false); else this._afterAdd(); }
          return true;
        }
        case 'overStock':
          if (yes) {
            this.pending = null;
            T.set_line(P.sku, P.available);
            T.log_backorder(P.sku, P.asked - P.available);
            this._say('added', { items: [{ qty: P.available, name: this.cat.label(P.sku) }] });
            this._say('backorder', { short: P.asked - P.available, name: this.cat.label(P.sku) });
            this._afterAdd();
            return true;
          }
          if (p.bareQty !== null) { this.pending = null; this._setQty(P.sku, p.bareQty, I, true); return true; }
          if (no) { this.pending = null; this._afterAdd(); return true; }
          return false;
        case 'oosAlt':
          if (yes) {
            const alt = P.alts[0];
            this.focus = alt;
            this.pending = null;
            if (P.qty) return this._setQty(alt, P.qty, I, true), true;
            this._ask({ type: 'askQty', sku: alt }, 'altAskQty', { name: this.cat.label(alt) });
            return true;
          }
          if (no) { this.pending = null; this._say('crossSellNo'); this._afterAdd(); return true; }
          return false;
        case 'suggest':     // a product offered from the data ("shops near you buy X, add 6?") or a smaller lot
          if (yes || p.bareQty !== null) { this.pending = null; this._setQty(P.sku, p.bareQty !== null ? p.bareQty : P.qty, I, true); return true; }
          if (no || I.has('done') || I.has('notInterested') || I.has('noMoney')) {
            this.pending = null;
            if (!P.usualOffer) this.declined.add(P.sku);
            if (P.endIfNo && !T.state.cart.length) { this._end('notInterested', {}, 'no_order'); return true; }
            this._say('crossSellNo');
            if (I.has('done')) this._wrapUp(false); else this._afterAdd();
            return true;
          }
          return false;
        case 'crossSell': {
          const cs = this.plan.crossSell;
          if (yes || p.bareQty !== null) {
            this.pending = null;
            const r = T.set_line(cs.sku, p.bareQty !== null ? p.bareQty : cs.qty);
            if (r.ok) this._say('added', { items: [{ qty: r.after, name: cs.name }] });
            this._readBack();
            return true;
          }
          if (no || I.has('done') || I.has('notInterested')) { this.pending = null; this.declined.add(cs.sku); this._say('crossSellNo'); this._readBack(); return true; }
          return false;
        }
        case 'confirm':
          if (yes || I.has('done') && !no) {
            const r = T.confirm_order(true);
            if (r.ok) { this._end('confirmed', { total: r.total }, 'order_placed'); return true; }
            this._readBack();                   // the order changed or stock moved: read back again
            return true;
          }
          if (no) { this._ask({ type: 'correct' }, 'changeWhat'); return true; }
          if (p.bareQty !== null) {             // "make it 15" during read-back
            if (this.focus || T.state.cart.length === 1) { this._setQty(this.focus || T.state.cart[0].sku, p.bareQty, I, false); this._readBack(); return true; }
          }
          return false;
        case 'checkHeard':
          if (yes) { this.pending = null; this._addMany(P.items); this._afterAdd(); return true; }
          if (no) { this.pending = null; this._ask({ type: 'order' }, 'notUnderstood'); return true; }
          return false;
        case 'correct':
          if (p.bareQty !== null && (this.focus || T.state.cart.length === 1)) { this._setQty(this.focus || T.state.cart[0].sku, p.bareQty, I, false); this._readBack(); return true; }
          // "Nahi, sab theek hai" has both a no and a yes word: either way nothing is to change, read it back.
          if ((I.has('no') || I.has('yes') || I.has('done')) && !p.items.length) { this._readBack(); return true; }
          return false;
        case 'anythingElse': case 'order':
          // "yes" = "yes, I want more"; but "theek hai, itna hi" is "that's all" (handled below)
          if (yes && !p.items.length && !I.has('done')) { this._ask({ type: 'order' }, 'askOrder'); return true; }
          return false;
        default:
          return false;
      }
    }

    // ---------- questions ----------

    _answerAbout(sku, I) {
      const name = this.cat.label(sku);
      if (I.has('price')) { const pr = this.tools.get_price(sku); this._say('price', { name, price: pr.billing, mrp: pr.mrp, margin: pr.mrp - pr.billing }); }
      if (I.has('stockQ')) {
        const s = this.tools.check_stock(sku);
        if (s.units <= 0) this._say('outOfStock', { name, alts: this.cat.substitutes(this.tools.dist, sku, 2).map((x) => this.cat.label(x)) });
        else if (s.status === 'Low' || s.units < 20) this._say('lowStock', { name, units: s.units });
        else if (!I.has('price')) this._say('inStock', { name });   // with a price answer, "available" goes without saying
      }
      if (I.has('sizes') && !I.has('price')) {
        const p = this.cat.product(sku);
        const fam = this.cat.products.filter((x) => x.Product_Name === p.Product_Name);
        this._say('sizes', { family: p.Product_Name, sizes: fam.map((x) => x.Pack_Size) });
      }
    }

    /* Questions without a product named: about the product in focus, the order, delivery, payment, the agent. */
    _answerQuestion(p, I) {
      let did = false;
      if ((I.has('price') || I.has('stockQ')) && !I.has('discount') && this.focus) { this._answerAbout(this.focus, I); did = true; }
      if (I.has('total')) { this._say('total', { total: this.tools.total(), count: this.tools.state.cart.length }); did = true; }
      if (I.has('delivery')) { this._say('delivery'); did = true; }
      if (I.has('credit')) { this._say('credit'); did = true; }
      if (I.has('whoAreYou')) { this._say('whoAmI'); did = true; }
      if (I.has('repeat') && this.lastAgent) { this.parts.push(...this.lastAgent); return 'repeat'; }
      return did;
    }

    // Everything the screen and the order system need at the end.
    summary() { return Object.assign(this.tools.summary(), { language_end: this.lang, turns: this.transcript.length }); }
  }

  Conversation.LANG_CODE = LANG_CODE;
  return Conversation;
});
