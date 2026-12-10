/* ------------------------------------------------------------------------------------------
 * engine/llm.js — LLM mode: an AI model reads the shopkeeper's sentence instead of the word lists.
 *
 *   await GT.LLM.check()                 -> is our Worker up and does it have an AI key?
 *   GT.LLM.ready()                       -> last answer of check()
 *   await GT.LLM.understand(text, call)  -> { parsed, freeAnswer } or null (AI down / slow / unusable)
 *
 * The one rule: "the AI understands, the code decides".
 *   - The AI only fills in the SAME "parsed turn" the rules make (intents, products, quantities,
 *     language switch, callback time). The dialogue engine and the guarded tools then do exactly
 *     what they do in Rules mode: stock caps, read-back, confirmation, prices from the data.
 *   - The AI may only pick product codes from the list we send it; anything else is dropped.
 *   - Quantities must be whole numbers the shopkeeper said; the AI never sets a price or stock figure.
 *   - Its one free-text output is "answer": a short reply to an off-topic question or small talk,
 *     said before the agent steers back to the order. Answers that mention money or stock are dropped.
 *
 * The AI runs on our Cloudflare Worker (worker/worker.js): Sarvam sarvam-105b first, Gemini as backup.
 * The API keys live only in the Worker, never in this file or the browser.
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./understand.js'));
  else { root.GT = root.GT || {}; root.GT.LLM = factory(root.GT.Understand); }
})(typeof self !== 'undefined' ? self : this, function (Understand) {
  'use strict';

  // Intents the AI may return, with the meaning we give it. Same names as lang/common.js.
  const INTENTS = {
    yes: 'agrees / says yes / confirms', no: 'says no / refuses the question asked', done: 'nothing more to add ("that is all")',
    busy: 'busy now, asks to be called later', notInterested: 'does not want to order', stockedUp: 'already has enough stock',
    human: 'wants a real person / sales officer', dnc: 'asks never to be called again', complaint: 'complains about a past order or delivery',
    discount: 'asks for a discount or scheme', wrongPerson: 'this is not that shop / wrong number', ownerAway: 'the owner is not here',
    vague: 'gives no clear quantity ("send some", "whatever")', sameAsLast: 'same as last order', acceptSuggestion: 'accepts what the agent suggested',
    price: 'asks the price', stockQ: 'asks whether WE have a product available (a question)',
    needsStock: 'says their OWN stock of a product is low or finished ("Parachute ka stock kam hai"), so they need it', total: 'asks the order total', delivery: 'asks about delivery',
    credit: 'asks about payment or credit', whoAreYou: 'asks who is calling', sizes: 'asks which sizes there are',
    competitor: 'mentions another company / its offer', remove: 'wants a product taken out of the order', cancelOrder: 'cancels the whole order',
    repeat: 'asks to repeat', greeting: 'greets / small talk',
    advice: 'asks what they should order / what is due / for a suggestion', history: 'asks what they bought last time',
    catalog: 'asks what products we have', whatsNew: 'asks what is new / any new product',
    areaBest: 'asks what sells most in their area / what other shops buy',
    placeOrder: 'asks to confirm / place / finalise the order now ("confirm kar do")',
    noMoney: 'short of money or sales are slow right now',
  };
  const LANGS = ['en', 'hi', 'ta', 'te', 'kn', 'ml', 'mr', 'gu', 'bn', 'or', 'as'];

  let isReady = false;
  const worker = () => ((globalThis.GT && globalThis.GT.config && globalThis.GT.config.worker) || '').replace(/\/$/, '');

  async function check() {
    if (!worker()) return (isReady = false);
    try {
      const r = await fetchWithLimit(worker() + '/health', {}, 4000);
      const j = r && r.ok ? await r.json() : null;
      return (isReady = !!(j && j.llm));
    } catch (e) {
      return (isReady = false);
    }
  }

  function fetchWithLimit(url, opts, ms) {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), ms);
    return fetch(url, Object.assign({}, opts, { signal: ctrl.signal })).finally(() => clearTimeout(t));
  }

  /* The instructions sent with every sentence. Short on purpose: shorter prompt = faster reply. */
  function buildPrompt(text, call) {
    const cat = call.cat;
    const products = cat.products.map((p) => `${p.SKU_ID} = ${p.Product_Name} ${p.Pack_Size}`).join('\n');
    const cart = call.tools.lines().map((l) => `${l.qty} x ${l.name} (${l.sku})`).join(', ') || 'empty';
    const last = call.transcript.filter((t) => t.who === 'agent').slice(-1)[0];
    const system = [
      'You read ONE sentence a shopkeeper said on a Marico order call and return JSON only, no other text.',
      'The shopkeeper may speak any Indian language, in its own script or in English letters, or mix languages.',
      '',
      'Products (use only these codes):',
      products,
      '',
      'Intents (use only these names):',
      Object.entries(INTENTS).map(([k, v]) => `${k}: ${v}`).join('\n'),
      '',
      'Return exactly this JSON shape:',
      '{"intents":[],"items":[{"sku":"P001 or null","product":"the words they used","qty":null,"unit":"piece|box|dozen"}],',
      ' "bareQty":null,"switchTo":null,"time":null,"conditional":null,"size":null,"answer":null,"answerEn":null}',
      '',
      'Rules:',
      '- Plain "Parachute" means Parachute Coconut Oil; plain "Saffola" means Saffola cooking oil.',
      '- If they say big/bada/small/chhota without the exact pack, give sku null and size "large" or "small".',
      '- items: ONLY products the shopkeeper names in THIS sentence. "product" = their exact words copied from the sentence.',
      '  Never list products just because they are in the order or in the agent\'s line. sku = best code, or null if unsure of the size.',
      '- qty: a whole number ONLY if they said one for that product; otherwise null. Never guess.',
      '- bareQty: a number said with no product (an answer to "how many?"), else null.',
      '- size: a pack size said alone, like "500 ml" or "the small one" -> "500 ml" / "small" / "large", else null.',
      '- switchTo: language code if they ASK to talk in another language (' + LANGS.join(', ') + '), else null.',
      '- time: when to call back if they said one, as "today 17:00", "tomorrow", "tomorrow evening", else null.',
      '- conditional: "20 if you give discount, else 10" -> {"ifQty":20,"elseQty":10}, else null.',
      '- answer: REQUIRED when the sentence is small talk or not about the order (weather, cricket, family):',
      '  ONE short friendly sentence (max 12 words) that does not ask anything back, written in the call language',
      '  in its OWN script (Hindi in Devanagari, Telugu in Telugu script, English in English). The agent goes back',
      '  to the order right after. Never mention prices, stock, discounts, dates or numbers. Null when about the order.',
      '  Reply to what they said; do not repeat their words. answerEn = the same reply in English.',
      '  For off-topic sentences do not use the "greeting" intent.',
      '- "X and nothing else" / "bas itna" = the items plus "done".',
      '- acceptSuggestion only when they accept the list the agent just offered as it is, or say "the rest is fine"',
      '  while changing some items. Naming only some products is NOT acceptSuggestion. A plain "ok/yes" is "yes".',
      '- The context below only helps you read short replies like "10" or "yes"; do not copy it into the output.',
    ].join('\n');
    const user = [
      `Call language: ${call.lang}.`,
      `Agent just said: "${last ? last.en : ''}"`,
      `Agent is waiting for: ${call.pending ? call.pending.type : 'nothing in particular'}.`,
      `Order so far: ${cart}.`,
      `Shopkeeper said: "${text}"`,
    ].join('\n');
    return { system, user };
  }

  // Pull the first {...} out of the reply (models sometimes wrap JSON in ``` fences or add words).
  function readJSON(s) {
    if (!s) return null;
    const a = s.indexOf('{'), b = s.lastIndexOf('}');
    if (a < 0 || b <= a) return null;
    try { return JSON.parse(s.slice(a, b + 1)); } catch (e) { return null; }
  }

  // Unicode block of each language's script; English = Latin letters.
  const BLOCK = { hi: [0x900, 0x97f], mr: [0x900, 0x97f], bn: [0x980, 0x9ff], as: [0x980, 0x9ff], gu: [0xa80, 0xaff],
    or: [0xb00, 0xb7f], ta: [0xb80, 0xbff], te: [0xc00, 0xc7f], kn: [0xc80, 0xcff], ml: [0xd00, 0xd7f], en: [0x41, 0x7a] };
  function inScript(text, lang) {
    const [a, b] = BLOCK[lang] || BLOCK.en;
    const letters = [...text].filter((ch) => /\p{L}|\p{M}/u.test(ch));
    return letters.length > 0 && letters.filter((ch) => ch.codePointAt(0) >= a && ch.codePointAt(0) <= b).length / letters.length >= 0.6;
  }
  const squash = (s) => Understand.normalise(String(s)).toLowerCase().replace(/[\s.,!?।'"-]+/g, '');
  // Do two texts share any 4 letters in a row? ("parashoot" and "Parachute" share "para")
  function sharesPiece(a, b) {
    const x = squash(a), y = squash(b);
    for (let i = 0; i + 4 <= x.length; i++) if (y.includes(x.slice(i, i + 4))) return true;
    return false;
  }
  const wholeNumber = (n) => (Number.isInteger(n) && n > 0 && n <= 100000 ? n : null);
  const MONEY_OR_STOCK = /(₹|rs\.?|rupee|rupay|रुपय|price|stock|discount|scheme|\d)/i;

  /* Check every field the AI gave and turn it into the engine's parsed-turn shape.
   * Starts from the rules' own reading of the same sentence and adds what the AI understood. */
  function toParsed(ai, text, call) {
    const ctx = { lang: call.lang, common: call.common, packs: call.packs, catalog: call.cat };
    const p = Understand.parse(text, ctx);                     // rules' reading (script, tokens, ...)
    const intents = (Array.isArray(ai.intents) ? ai.intents : []).filter((k) => k in INTENTS);

    const items = [];
    for (const it of Array.isArray(ai.items) ? ai.items : []) {
      if (!it || typeof it !== 'object') continue;
      const qty = wholeNumber(it.qty);
      const unit = ['box', 'dozen'].includes(it.unit) ? it.unit : 'piece';
      // Guard against the AI inventing a product: its words must really be in the sentence.
      if (!it.product || !squash(text).includes(squash(it.product))) continue;
      let matches = [], q = {};
      const prod = it.sku && call.cat.product(String(it.sku).toUpperCase());
      const r = Understand.parse(String(it.product), ctx).items[0];   // what the word lists make of the same words
      // ...and the words must name a product: the word lists find one, or they share a piece of its name
      // (catches spellings like "parashoot" that the lists miss, but not "ji haan" given a product code).
      const named = r || (prod && sharesPiece(it.product, prod.Brand + prod.Product_Name));
      if (!named) continue;
      // Product: if the word lists recognise the words, their match wins (they know plain "Parachute"
      // is the coconut oil and which pack "big" means). The AI's code is used only for words they miss.
      // Exception: the word lists see several packs ("saffola wala") and the AI picked one of them using
      // the conversation (e.g. the pack the agent just offered): then the AI's pick is used.
      const options = r ? (Array.isArray(r.matches) ? r.matches : (r.matches && r.matches.list) || []) : [];
      // But a size word the shopkeeper said ("BADA dabba", "chhota wala") is a question only they can answer:
      // if the rules read the whole sentence as "the big/small one of these" and the AI picked a different
      // pack, keep the rules' reading, so the agent asks "by the big one, do you mean ...?".
      const sized = prod && p.items.find((x) => !Array.isArray(x.matches) && x.matches && x.matches.list.some((m) => m.SKU_ID === prod.SKU_ID));
      if (sized && sized.matches.pick.SKU_ID !== prod.SKU_ID) { matches = sized.matches; q = sized.q; }
      else if (prod && options.length > 1 && options.some((m) => m.SKU_ID === prod.SKU_ID)) matches = [prod];
      else if (r) { matches = r.matches; q = r.q; } else matches = [prod];   // AI unsure of the pack: q keeps "big"/"small" so the agent asks the right question
      if (!matches || (Array.isArray(matches) && !matches.length)) continue;
      // A volume ("Saffola Gold 10 litre") the word lists turned into packs: their reading wins, so the
      // agent can choose between 10 x 1 litre and 2 x 5 litre by what the distributor has.
      const first = Array.isArray(matches) ? matches[0] : matches.pick;
      const conv = first && p.items.find((x) => x.converted && x.matches[0].Product_Name === first.Product_Name);
      if (conv) { if (!items.includes(conv)) items.push(conv); continue; }
      // a dozen is 12 pieces; "box" stays a box so the agent asks how many pieces that is
      items.push({ q, qty: unit === 'dozen' && qty ? qty * 12 : qty, unit: unit === 'dozen' ? 'piece' : unit, matches, converted: null, text: String(it.product || '') });
    }
    // Combine both readings, so AI mode is never worse than Rules mode:
    //   intents = what the word lists found + what the AI found; if they disagree on yes/no, the AI decides
    //   products = the AI's when it found real ones (checked above), else the word lists'
    const ruleIntents = p.intents;
    p.intents = new Set([...ruleIntents, ...intents]);
    if (intents.includes('no') && !intents.includes('yes')) p.intents.delete('yes');
    if (intents.includes('yes') && !intents.includes('no')) p.intents.delete('no');
    if (intents.includes('acceptSuggestion')) p.intents.delete('sameAsLast');
    // "Accept everything you suggested" from the AI counts only when it named no products itself
    // (the AI tends to add it to "Parachute 10, that's all"). The word lists' own reading still counts.
    if (items.length && !ruleIntents.has('acceptSuggestion')) p.intents.delete('acceptSuggestion');
    if (items.length) {
      // Numbers: if the word lists read a number for the same product, their number wins (they know
      // "5%" is not a quantity, "5 baje" is a time, "20 if discount, otherwise 10" means 10).
      // The AI's number is used only when the word lists found none.
      const skus = (i) => (Array.isArray(i.matches) ? i.matches : (i.matches && i.matches.list) || []).map((m) => m.SKU_ID);
      for (const it of items) {
        const same = p.items.find((r) => r.qty !== null && skus(r).some((s) => skus(it).includes(s)));
        if (same) { it.qty = same.qty; it.unit = same.unit; }
      }
      p.items = items;
    }

    const bare = wholeNumber(ai.bareQty);
    if (bare !== null && !p.items.length) p.bareQty = bare;
    if (ai.switchTo && LANGS.includes(ai.switchTo)) p.switchTo = ai.switchTo;
    if (typeof ai.time === 'string' && /^(today|tomorrow)( \d\d:\d\d| morning| afternoon| evening)?$/.test(ai.time)) p.time = ai.time;
    const c = ai.conditional;
    if (c && wholeNumber(c.ifQty) && wholeNumber(c.elseQty)) {
      p.conditional = { ifQty: c.ifQty, elseQty: c.elseQty };
      p.items.forEach((i) => { if (i.qty === c.ifQty) i.qty = c.elseQty; });   // order what they will surely take
    }
    if (typeof ai.size === 'string' && !p.sizeOnly) {
      const s = Understand.parse(ai.size, ctx);
      if (s.sizeOnly) p.sizeOnly = s.sizeOnly;
    }
    const answer = typeof ai.answer === 'string' ? ai.answer.trim() : '';
    // Use the AI's reply only if it is short, has no money/stock words, and is in the call language's
    // script (so the voice can read it). Otherwise the agent says its standard "only orders" line.
    const okText = answer && answer.length <= 160 && !MONEY_OR_STOCK.test(answer) && inScript(answer, call.lang);
    const en = typeof ai.answerEn === 'string' && ai.answerEn.length <= 200 && !MONEY_OR_STOCK.test(ai.answerEn) ? ai.answerEn.trim() : null;
    const freeAnswer = okText ? { text: answer, en: call.lang === 'en' ? answer : en } : null;   // en = meaning shown on screen
    if (freeAnswer && !p.items.length && p.bareQty === null) p.intents.delete('greeting');
    return { parsed: p, freeAnswer };
  }

  /* Ask the AI about one sentence. Returns null on any problem, and the call carries on with rules. */
  async function understand(text, call, opts) {
    if (!worker()) return null;
    const { system, user } = buildPrompt(text, call);
    const t0 = Date.now();
    const r = await fetchWithLimit(worker() + '/llm', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ system, user }),
    }, (opts && opts.timeoutMs) || 9000);
    if (!r.ok) return null;
    const j = await r.json();
    const ai = readJSON(j.content);
    if (!ai) return null;
    const out = toParsed(ai, text, call);
    out.provider = j.provider;
    out.ms = Date.now() - t0;
    return out;
  }

  // =========================================================================================
  // AI TALKS: the rules decided WHAT to say (the reply line, with its numbers from the tools).
  // The AI only re-says it the way a warm, patient salesperson would, in the call language.
  // checkReply() then makes sure nothing that matters changed; if anything did, the rules' line is used.
  // =========================================================================================

  const LANG_NAME = { en: 'English', hi: 'Hindi', ta: 'Tamil', te: 'Telugu', kn: 'Kannada', ml: 'Malayalam', mr: 'Marathi',
    gu: 'Gujarati', bn: 'Bengali', or: 'Odia', as: 'Assamese' };

  function buildTalkPrompt(line, en, heard, call) {
    const lang = LANG_NAME[call.lang] || 'English';
    const said = call.transcript.filter((t) => t.who === 'agent').slice(-3).map((t) => t.text).join(' / ');
    const system = [
      'You are Marico Mitra, a warm, patient woman from Marico calling a General Trade retailer (the shop\'s owner or counter staff) she knows, to take their order.',
      `Below is what the order system decided to say next. Say it in your own words the way a friendly local salesperson`,
      `really talks on the phone: casual everyday spoken ${lang}` +
        (call.lang === 'en' ? ' (Indian English)' : ` in ${lang} script, mixing in common English shop words (order, piece, stock, margin) as people do`) +
        '. Do NOT copy it word for word; it is a script, you are a person. React briefly to what the shopkeeper just said when it fits.',
      'Hard rules (the order depends on them):',
      '- Same meaning, and end with the same question if there is one. Your reaction to the shopkeeper must never',
      '  change or contradict the line: if it answers something (yes / no, in stock / not in stock), give the same answer.',
      '- Keep EVERY number in digits exactly as written. Never add a number, price, product, offer, discount or promise.',
      '- Write product names exactly as given, in English letters (e.g. "Saffola Gold 5 litre").',
      '- Short: one or two spoken sentences, about as long as the original. Do not repeat what you said in the last turns.',
      '- Do not call the shopkeeper by any name (you do not know it); "ji" or "aap" is fine.',
      'Return only what you would say.',
    ].join('\n');
    const user = `Your last turns: ${said || '(none)'}\nShopkeeper just said: "${heard}"\nOrder system says to say: "${line}"\n(meaning in English: "${en}")`;
    return { system, user };
  }

  // Share of a text's letters that are in the language's own script (0..1).
  function scriptShare(text, lang) {
    const [a, b] = BLOCK[lang] || BLOCK.en;
    const letters = [...text].filter((ch) => /\p{L}|\p{M}/u.test(ch));
    return letters.length ? letters.filter((ch) => ch.codePointAt(0) >= a && ch.codePointAt(0) <= b).length / letters.length : 0;
  }
  const SHOP_WORDS = /\b(order|orders|piece|pieces|pcs|stock|margin|mrp|ok|okay|add|note|list|total|price|rate|rupees?|delivery|distributor|sir|ji|marico|mitra|ai|trial|suggestion|product|products|item|items|sure|thank you|thanks)\b/gi;
  const numbersIn = (t) => (Understand.normalise(t).match(/\d+(?:\.\d+)?/g) || []).sort().join(',');

  /* Is the AI's version safe to speak instead of the rules' line? Returns null if yes, else the reason. */
  function checkReply(orig, out, call) {
    if (!out || typeof out !== 'string') return 'empty';
    out = out.trim().replace(/^["“']|["”']$/g, '');
    if (out.length < orig.length * 0.4 || out.length > orig.length * 1.8 + 40) return 'length';
    if (numbersIn(out) !== numbersIn(orig)) return 'numbers changed';            // prices, quantities, totals
    // every product named stays named (the full label, or the short spoken name "Parachute 500 ml")
    const names = call.cat.products.flatMap((p) => [call.cat.label(p.SKU_ID), call.cat.spoken(p.SKU_ID).short]);
    for (const n of names) if (orig.includes(n) !== out.includes(n)) return 'product names changed';
    if (/\?\s*$/.test(orig) && !/[?？]\s*$/.test(out)) return 'question lost';    // the shopkeeper must know they are asked
    // Script check on the words that should be in the call language: product names and the English
    // shop words people mix in ("order", "piece", "stock") are left out before counting.
    const own = (t) => names.reduce((x, n) => x.split(n).join(' '), t)
      .replace(/\d+\s*(ml|g|kg|litre)\b/gi, ' ').replace(SHOP_WORDS, ' ');
    if (call.lang !== 'en' && scriptShare(own(out), call.lang) < 0.6) return 'wrong script';
    const NEW_PROMISE = /discount|free|offer|scheme|guarantee|छूट|मुफ्त|फ्री/i;
    if (NEW_PROMISE.test(out) && !NEW_PROMISE.test(orig)) return 'new promise';
    return null;
  }

  /* Ask the AI to re-say the agent's line. Resolves to { text, ms, provider } or null (use the rules' line). */
  async function talk(turn, heard, call, opts) {
    if (!worker() || !turn || !turn.text || turn.text.length < 25) return null;   // short lines are fine as they are
    // Always the exact scripted line: the greeting (says it is an AI, asks for the shop), the order
    // read-back and the end of the call. Those words matter more than sounding natural.
    if (turn.pending === 'identity' || turn.pending === 'confirm' || turn.ended) return null;
    const { system, user } = buildTalkPrompt(turn.text, turn.en, heard, call);
    const t0 = Date.now();
    try {
      const r = await fetchWithLimit(worker() + '/llm', {
        method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ system, user, temperature: 0.7 }),
      }, (opts && opts.timeoutMs) || 4000);
      if (!r.ok) return null;
      const j = await r.json();
      const text = String(j.content || '').trim().replace(/^["“']|["”']$/g, '');
      const why = checkReply(turn.text, text, call);
      return why ? { rejected: why, ms: Date.now() - t0 } : { text, ms: Date.now() - t0, provider: j.provider };
    } catch (e) {
      return null;
    }
  }

  return { check, ready: () => isReady, understand, buildPrompt, toParsed, readJSON, INTENTS, talk, checkReply, buildTalkPrompt };
});
