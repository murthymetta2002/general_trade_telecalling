/* ------------------------------------------------------------------------------------------
 * engine/understand.js — rule-based understanding of what the retailer said (no AI needed)
 *
 * Input : one sentence, in any of the 10 languages, in its own script or typed in English letters.
 * Output: a "parsed turn" — a plain object the dialogue engine acts on:
 *   {
 *     intents:   Set of meanings found, e.g. {'busy'} or {'yes','done'}
 *     items:     products mentioned, each with quantity/size if given
 *                e.g. [{ q:{brand:'Parachute', size:{base:500,kind:'vol'}}, qty:10, unit:'piece' }]
 *     bareQty:   a quantity with no product ("15") -> the dialogue applies it to the product in focus
 *     sizeQtys:  sizes with their quantity but no product ("500 ml ke 15 aur 200 ml ke 10")
 *     switchTo:  language the retailer asked for or started speaking ('en', 'ta', ...) or null
 *     time:      callback time if one was said ("after 5 pm" -> "17:00")
 *     conditional: "if you give a discount 20, otherwise 10" -> { ifQty:20, elseQty:10 }
 *   }
 * The LLM mode (engine/llm.js) returns exactly the same shape, so both modes share one dialogue.
 *
 * Steps: 1) clean the text  2) detect script/language  3) find intents  4) find numbers, sizes,
 * units and product words  5) group them into order lines.
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.Understand = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // ---------- 1. cleaning ----------

  // Indian scripts have their own digits (e.g. Hindi ३, Tamil ௩). Map all of them to 0-9.
  const DIGIT_BLOCKS = [0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6, 0x0D66];

  function normalise(text) {
    let s = String(text || '').toLowerCase();
    s = s.replace(/[०-९০-৯੦-੯૦-૯୦-୯௦-௯౦-౯೦-೯൦-൯]/g, (ch) => {
      const code = ch.charCodeAt(0);
      for (const b of DIGIT_BLOCKS) if (code >= b && code <= b + 9) return String(code - b);
      return ch;
    });
    s = s.replace(/[’‘`]/g, "'");
    s = s.replace(/(\d)([^\d\s.,])/gu, '$1 $2').replace(/([^\d\s.,])(\d)/gu, '$1 $2'); // "500ml" -> "500 ml"
    s = s.replace(/[।॥|,;:!?"()[\]{}]/g, ' , ');      // sentence breaks become a "," token
    s = s.replace(/\.(?!\d)/g, ' , ');                  // full stop (but keep "1.5")
    s = s.replace(/[-–—_/]/g, ' ');
    return s.replace(/\s+/g, ' ').trim();
  }
  const tokenize = (s) => (s ? s.split(' ') : []);
  const isLatin = (w) => /^[a-z0-9'.]+$/.test(w);

  // ---------- 2. which language / script ----------

  // Unicode block of each script -> language code (Devanagari and Bengali script are shared, see below).
  const SCRIPTS = [
    [0x0900, 0x097F, 'deva'], [0x0980, 0x09FF, 'beng'], [0x0A80, 0x0AFF, 'gu'], [0x0B00, 0x0B7F, 'or'],
    [0x0B80, 0x0BFF, 'ta'], [0x0C00, 0x0C7F, 'te'], [0x0C80, 0x0CFF, 'kn'], [0x0D00, 0x0D7F, 'ml'],
  ];
  // Common words that tell Marathi from Hindi, and Assamese from Bengali (same script).
  const MARATHI_MARKS = ['आहे', 'नको', 'पाहिजे', 'हवे', 'हवं', 'द्या', 'नाही', 'आम्ही', 'मला', 'तुम्ही', 'करा', 'पाठवा', 'किती'];
  const HINDI_MARKS = ['है', 'नहीं', 'चाहिए', 'दो', 'भेज', 'मुझे', 'आप', 'क्या', 'हाँ', 'हां', 'कितना', 'मैं'];
  const ASSAMESE_MARKS = ['নালাগে', 'হয়', 'দিয়ক', 'মোক', 'আপুনি', 'কিমান', 'নাই', 'পঠিয়াই'];

  /* Which language is this sentence written in? Returns a code or null (English letters = unknown).
   * Needs at least 2 words in the script, so one brand name written in Hindi does not switch the call. */
  function detectScript(tokens, current) {
    const count = {};
    for (const w of tokens) {
      const c = w.codePointAt(0);
      const hit = SCRIPTS.find(([a, b]) => c >= a && c <= b);
      if (hit) count[hit[2]] = (count[hit[2]] || 0) + 1;
    }
    const best = Object.keys(count).sort((a, b) => count[b] - count[a])[0];
    if (!best || count[best] < 2) return null;
    const has = (list) => tokens.some((w) => list.some((m) => w.startsWith(m)));
    if (best === 'deva') {
      if (current === 'mr' || current === 'hi') return has(MARATHI_MARKS) && !has(HINDI_MARKS) ? 'mr' : has(HINDI_MARKS) && !has(MARATHI_MARKS) ? 'hi' : current;
      return has(MARATHI_MARKS) && !has(HINDI_MARKS) ? 'mr' : 'hi';
    }
    if (best === 'beng') {
      if (tokens.some((w) => /[ৰৱ]/.test(w)) || has(ASSAMESE_MARKS)) return 'as'; // ৰ ৱ only exist in Assamese
      return current === 'as' ? 'as' : 'bn';
    }
    return best;
  }

  // Common English words. A Latin-letter sentence with several of these and no Hinglish is English (CS05).
  const ENGLISH_WORDS = new Set(('i you me my we the is are am can could will would please want need what how when which this that it of for ' +
    'to and have has does send give tell about with there your us much many any some be not dont do just also from give can\'t won\'t ' +
    'is it okay right now today tomorrow call').split(' '));
  const HINGLISH_WORDS = new Set('hai ka ki ke kya nahi nahin bhej bhejo chahiye mein me karo kar haan han bhai ji kitna kitne aur toh to wala wali hoon ho raha rahe abhi bas'.split(' '));
  function looksEnglish(tokens) {
    const words = tokens.filter((w) => isLatin(w) && !/^\d/.test(w));
    if (words.length < 3) return false;
    if (words.some((w) => HINGLISH_WORDS.has(w) && w !== 'to' && w !== 'me')) return false;
    const eng = words.filter((w) => ENGLISH_WORDS.has(w)).length;
    return eng >= 3 && eng / words.length >= 0.4;
  }

  // ---------- 3. word lists from all languages, merged once ----------

  /* Merges lang/common.js with every language file, so a "yes" in Tamil is understood
   * even in a Hindi call (retailers mix languages freely). Built once and cached. */
  let LEX = null;
  function lexicon(common, packs) {
    if (LEX && LEX.packs === packs) return LEX;
    const add = (obj, src) => { for (const k in src) obj[k] = (obj[k] || []).concat(src[k]); return obj; };
    const words = add({}, common.WORDS);
    const numbers = Object.assign({}, common.NUMBERS);
    const units = add({}, common.UNITS);
    const brand = Object.assign({}, common.PRODUCT_WORDS.brand);
    const line = Object.assign({}, common.PRODUCT_WORDS.line);
    const category = Object.assign({}, common.PRODUCT_WORDS.category);
    const small = common.PRODUCT_WORDS.small.slice(), large = common.PRODUCT_WORDS.large.slice();
    const sw = add({}, common.SWITCH);
    const joiners = common.JOINERS.slice();
    for (const code in packs) {
      const w = packs[code].words || {};
      add(words, w.intents || {});
      Object.assign(numbers, w.numbers || {});
      add(units, w.units || {});
      Object.assign(brand, w.brand || {});
      Object.assign(line, w.line || {});
      Object.assign(category, w.category || {});
      small.push(...(w.small || [])); large.push(...(w.large || []));
      joiners.push(...(w.joiners || []));
      if (w.switchTo) add(sw, w.switchTo);
    }
    // Pre-split every phrase into words once, so matching is fast.
    const prep = (list) => list.map((p) => normalise(p).split(' ')).filter((p) => p[0]);
    const intents = {};
    for (const k in words) intents[k] = prep(words[k]);
    const switches = {};
    for (const k in sw) switches[k] = prep(sw[k]);
    const unitOf = [];
    for (const u in units) for (const p of prep(units[u])) unitOf.push([p, u]);
    const productOf = [];
    for (const k in brand) productOf.push([normalise(k).split(' '), 'brand', brand[k]]);
    for (const k in line) productOf.push([normalise(k).split(' '), 'line', line[k]]);
    for (const k in category) productOf.push([normalise(k).split(' '), 'category', category[k]]);
    for (const k of small) productOf.push([normalise(k).split(' '), 'small', true]);
    for (const k of large) productOf.push([normalise(k).split(' '), 'large', true]);
    productOf.sort((a, b) => b[0].length - a[0].length); // longest phrase first ("peanut butter" before "peanut")
    const numberOf = Object.keys(numbers).map((k) => [normalise(k).split(' '), numbers[k]]).sort((a, b) => b[0].length - a[0].length);
    LEX = { packs, intents, switches, unitOf, productOf, numberOf, joiners: new Set(joiners.map(normalise)), otherwise: prep(common.WORDS.otherwise), ambiguous: common.AMBIGUOUS_NUMBER_WORDS, time: common.TIME_WORDS };
    return LEX;
  }

  // ---------- matching helpers ----------

  /* Does word w match list word p? Exact match, or — for Indian scripts — w starts with p,
   * because Tamil/Telugu/Kannada/Malayalam add endings to words ("பாராசூட்டை" = "Parachute" + ending). */
  function wordEq(w, p, loose) {
    if (w === p) return true;
    // Only for list words of 4+ letters, so a short word like Gujarati "ના" (no) cannot match "નાની" (small).
    if (!isLatin(p) && p.length >= 4 && w.startsWith(p)) return true;
    return !!loose && p.length >= 5 && w.startsWith(p) && w.length - p.length <= 2; // "parachutes"
  }
  // Position where phrase (array of words) starts inside tokens, or -1.
  function findPhrase(tokens, phrase, from, loose) {
    for (let i = from || 0; i + phrase.length <= tokens.length; i++) {
      let ok = true;
      for (let j = 0; j < phrase.length && ok; j++) ok = wordEq(tokens[i + j], phrase[j], loose);
      if (ok) return i;
    }
    return -1;
  }
  const hasAny = (tokens, phrases) => phrases.some((p) => findPhrase(tokens, p) >= 0);
  const firstIndex = (tokens, phrases) => phrases.reduce((m, p) => { const i = findPhrase(tokens, p); return i >= 0 && (m < 0 || i < m) ? i : m; }, -1);

  // ---------- 4. callback time ----------

  /* "after 5 pm" / "5 baje ke baad" / "kal shaam" -> "today 17:00" / "tomorrow evening".
   * An hour from 1 to 7 without am/pm is taken as afternoon/evening (shops call in the day). */
  function parseTime(tokens, raw) {
    const t = raw;
    const tomorrow = hasAny(tokens, [['tomorrow'], ['kal'], ['நாளை'], ['రేపు'], ['ನಾಳೆ'], ['നാളെ'], ['उद्या'], ['કાલે'], ['আগামীকাল'], ['কাল'], ['କାଲି'], ['কাইলৈ']]);
    const m = t.match(/(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|baje|bje|o'?clock|बजे|மணி|గంటలకు|ಗಂಟೆ|മണി|વાગ્યે|টায়|ଟା|বজাত)?/);
    let when = null;
    if (m && (m[3] || /after|baad|ke baad|के बाद|பிறகு|తర్వాత|ನಂತರ|ശേഷം|नंतर|પછી|পরে|ପରେ|পিছত/.test(t))) {
      let h = parseInt(m[1], 10);
      if (m[3] === 'pm' && h < 12) h += 12; else if (!m[3] || m[3] !== 'am') { if (h >= 1 && h <= 7) h += 12; }
      if (h >= 0 && h <= 23) when = String(h).padStart(2, '0') + ':' + (m[2] || '00');
    }
    if (!when) {
      if (/evening|shaam|sham|शाम|संध्याकाळ|மாலை|సాయంత్రం|ಸಂಜೆ|വൈകുന്നേരം|સાંજે|সন্ধ্যা|ସନ୍ଧ୍ୟା|সন্ধিয়া/.test(t)) when = 'evening';
      else if (/morning|subah|सुबह|सकाळी|காலை|ఉదయం|ಬೆಳಿಗ್ಗೆ|രാവിലെ|સવારે|সকাল|ସକାଳ|পুৱা/.test(t)) when = 'morning';
      else if (/afternoon|dopahar|दोपहर|दुपारी|மதியம்|మధ్యాహ్నం|ಮಧ್ಯಾಹ್ನ|ഉച്ച|બપોરે|দুপুর|ଦ୍ୱିପହର|দুপৰীয়া/.test(t)) when = 'afternoon';
    }
    if (!when && !tomorrow) return null;
    return (tomorrow ? 'tomorrow' : 'today') + (when ? ' ' + when : '');
  }

  // Words that come after an hour ("5 baje", "5 pm"), in each language.
  // "5%" / "5 percent" is a discount size, not a quantity.
  const PERCENT_AFTER = /^(%|percent|pct|pratishat|प्रतिशत|टक्के|ટકા|শতাংশ|ଶତକଡ଼ା|சதவீதம்|శాతం|ಶೇಕಡಾ|ശതമാനം)$/;
  const TIME_AFTER = /^(am|pm|baje|bje|oclock|o'clock|बजे|வாஜே|மணிக்கு|மணி|గంటలకు|గంటల|ಗಂಟೆಗೆ|ಗಂಟೆ|മണിക്ക്|മണി|वाजता|વાગ્યે|টায়|টার|ଟାରେ|ଟା|বজাত)$/;

  // First-word answers (see parse): yes / no said the short way, in Latin letters or as the mic writes them.
  const FIRST_YES = new Set(['ho', 'hoy', 'hoi', 'ji', 'jee', 'hmm', 'hm', 'hmmm', 'barobar', 'हो', 'होय', 'जी', 'हम्म', 'हम', 'हं', 'हूं', 'बरोबर']);
  const FIRST_NO = new Set(['na', 'naa', 'nahi', 'ना', 'नको', 'नाही']);

  // ---------- 5. the main function ----------

  /* parse(text, { lang, common, packs, catalog }) -> parsed turn (see top of file). */
  function parse(text, ctx) {
    const L = lexicon(ctx.common, ctx.packs);
    const norm = normalise(text);
    const tokens = tokenize(norm);
    const out = { raw: text, norm, tokens, intents: new Set(), items: [], bareQty: null, bareUnit: null, switchTo: null,
      script: null, english: false, time: null, conditional: null, sizeOnly: null, sizeQtys: [], numbers: [] };
    if (!tokens.length) return out;

    // Language: an explicit request ("Tamil mein bolo") wins; else a change of script; else an English sentence.
    for (const code in L.switches) if (hasAny(tokens, L.switches[code]) && code !== ctx.lang) {
      // "hindi nahi aati" means "I don't know Hindi" -> listed under 'en', so it is not a request FOR Hindi.
      if (code === 'hi' && hasAny(tokens, L.switches.en)) continue;
      out.switchTo = code;
    }
    out.script = detectScript(tokens, ctx.lang);
    out.english = looksEnglish(tokens);
    if (!out.switchTo && out.script && out.script !== ctx.lang) out.switchTo = out.script;
    if (!out.switchTo && out.english && ctx.lang !== 'en') out.switchTo = 'en';

    // Intents: every meaning whose phrase appears in the sentence.
    for (const k in L.intents) if (hasAny(tokens, L.intents[k])) out.intents.add(k);
    // Short answers people open with: "ho" / "हो" (Marathi yes), "ji", "hmm", "na" / "ना" (no).
    // Only as the FIRST word: inside a sentence they mean something else ("kya ho gaya", "hai na").
    if (!out.intents.has('no') && FIRST_YES.has(tokens[0])) out.intents.add('yes');
    else if (!out.intents.has('yes') && FIRST_NO.has(tokens[0])) out.intents.add('no');
    if (out.intents.has('busy') || out.intents.has('ownerAway') || out.intents.has('human')) out.time = parseTime(tokens, norm);

    // --- find every number, unit, size and product word with its position in the sentence ---
    const marks = [];                        // {i, end, type, ...}
    const used = new Array(tokens.length).fill(false);
    const take = (i, n) => { for (let k = i; k < i + n; k++) used[k] = true; };

    // products first (so "do" in "set wet" style phrases is not read as a number)
    for (const [phrase, field, value] of L.productOf) {
      let from = 0, i;
      while ((i = findPhrase(tokens, phrase, from, field === 'brand' || field === 'line')) >= 0) {
        if (!used.slice(i, i + phrase.length).some(Boolean)) { marks.push({ i, end: i + phrase.length, type: 'prod', field, value }); take(i, phrase.length); }
        from = i + 1;
      }
    }
    // units
    const unitAt = (i) => { for (const [p, u] of L.unitOf) if (findPhrase(tokens.slice(i, i + p.length), p) === 0) return [u, p.length]; return null; };
    // numbers: digits or number words
    for (let i = 0; i < tokens.length; i++) {
      if (used[i]) continue;
      let n = null, len = 1;
      if (/^\d+(\.\d+)?$/.test(tokens[i])) n = parseFloat(tokens[i]);
      // Number words must match exactly (Tamil "ஒன்னும்" = "nothing" starts with "ஒன்னு" = "one").
      else for (const [p, v] of L.numberOf) if (p.every((w, k) => tokens[i + k] === w)) { n = v; len = p.length; break; }
      if (n === null) continue;
      // "5 baje" / "5 pm" is a time, not a quantity: leave it to parseTime().
      if (TIME_AFTER.test(tokens[i + len] || '')) { take(i, len + 1); i += len; continue; }
      if (PERCENT_AFTER.test(tokens[i + len] || '')) { take(i, len + 1); i += len; continue; }
      const after = unitAt(i + len);
      // Hindi "do" (= 2) is also "give"; "char"/"teen"/"saath" also have other meanings. Count them only before a unit/product.
      if (len === 1 && L.ambiguous.has(tokens[i])) {
        const nextIsProd = marks.some((m) => m.type === 'prod' && m.i === i + 1);
        if (!after && !nextIsProd) continue;
      }
      take(i, len);
      if (after) {
        const [u, ulen] = after;
        take(i + len, ulen);
        if (['ml', 'litre', 'kg', 'g'].includes(u)) {
          const base = u === 'litre' || u === 'kg' ? n * 1000 : n;
          marks.push({ i, end: i + len + ulen, type: 'size', base, kind: u === 'ml' || u === 'litre' ? 'vol' : 'wt', amount: n, unit: u });
        } else marks.push({ i, end: i + len + ulen, type: 'qty', n, unit: u });
      } else marks.push({ i, end: i + len, type: 'qty', n, unit: null });
      i += len - 1;
    }
    // A unit word with no number ("ek box" handled above; "box mein do" -> still flag the box unit)
    for (let i = 0; i < tokens.length; i++) if (!used[i]) { const u = unitAt(i); if (u && (u[0] === 'box')) { marks.push({ i, end: i + u[1], type: 'unitOnly', unit: 'box' }); take(i, u[1]); } }
    marks.sort((a, b) => a.i - b.i);
    out.numbers = marks.filter((m) => m.type === 'qty').map((m) => m.n);

    // --- conditional quantity (W3): "rate kam karoge toh 20, warna 10" -> use 10, remember 20 ---
    const oIdx = firstIndex(tokens, L.otherwise);
    if (oIdx >= 0 && out.intents.has('discount')) {
      const before = marks.filter((m) => m.type === 'qty' && m.i < oIdx);
      const afterQ = marks.find((m) => m.type === 'qty' && m.i > oIdx);
      if (before.length && afterQ) {
        const ifQ = before[before.length - 1];
        out.conditional = { ifQty: ifQ.n, elseQty: afterQ.n };
        marks.splice(marks.indexOf(ifQ), 1);
      }
    }

    // --- split into segments at "and"/commas/"but", then pair products with sizes and quantities ---
    const breaks = new Set([',', 'but', 'lekin', 'par', 'ab', 'phir', 'magar']);
    const segOf = new Array(tokens.length).fill(0);
    let seg = 0;
    for (let i = 0; i < tokens.length; i++) { if (breaks.has(tokens[i]) || L.joiners.has(tokens[i])) seg++; segOf[i] = seg; }
    const segments = {};
    for (const m of marks) (segments[segOf[m.i]] = segments[segOf[m.i]] || []).push(m);

    for (const s in segments) {
      const ms = segments[s];
      const segTokens = tokens.filter((_, i) => segOf[i] === +s);
      // A complaint about a past order ("5 piece kam aaye the") is not a new order line (W2).
      if (hasAny(segTokens, L.intents.complaint || [])) continue;

      // Merge neighbouring product words into one product ("saffola" + "gold" -> Saffola Gold).
      const prods = [];
      for (const m of ms.filter((x) => x.type === 'prod')) {
        const last = prods[prods.length - 1];
        // "naariyal tel wala BADA dabba": a size word describes the product named before it, even a
        // few words later. (On its own it would become a separate, unknown product.)
        if (last && (m.field === 'large' || m.field === 'small')) { last.q[m.field] = m.value; last.end = Math.max(last.end, m.end); continue; }
        if (last && m.i - last.end <= 1 && !(m.field === 'brand' && last.q.brand && last.q.brand !== m.value)) {
          last.q[m.field] = m.value; last.end = m.end;
        } else prods.push({ i: m.i, end: m.end, q: { [m.field]: m.value } });
      }
      const qtys = ms.filter((x) => x.type === 'qty');
      const sizes = ms.filter((x) => x.type === 'size');
      const boxWord = ms.some((x) => x.type === 'unitOnly');

      // "Parachute 500 ml 12 AUR 200 ml 8": a size with no product, right after a product in the same
      // sentence, is another pack of that product (as people say it), with its own quantity.
      const prev = out.items[out.items.length - 1];
      if (!prods.length && sizes.length === 1 && prev && ctx.catalog) {
        const q = Object.assign({}, prev.q, { size: { base: sizes[0].base, kind: sizes[0].kind } });
        delete q.large; delete q.small;
        const matches = ctx.catalog.match(q);
        if (Array.isArray(matches) && matches.length === 1) {
          const n = qtys[0];
          let qty = n ? n.n : null, unit = n ? (n.unit || 'piece') : null;
          if (unit === 'dozen' && qty !== null) { qty = qty * 12; unit = 'piece'; }
          out.items.push({ q, qty, unit, matches, converted: null, text: segTokens.join(' ') });
          continue;
        }
      }
      if (!prods.length) {
        // Sizes with their own quantity and no product ("500 ml ke 15 aur 200 ml ke 10"): the dialogue
        // matches them to the product being talked about.
        if (sizes.length === 1) {
          const n = qtys[0];
          let qty = n ? n.n : null, unit = n ? (n.unit || 'piece') : null;
          if (unit === 'dozen' && qty !== null) { qty *= 12; unit = 'piece'; }
          out.sizeQtys.push({ base: sizes[0].base, kind: sizes[0].kind, qty, unit });
        }
        // No product: a size alone ("500 ml") answers "which size?"; a number alone answers "how many?"
        if (sizes.length && !out.sizeOnly) out.sizeOnly = { base: sizes[0].base, kind: sizes[0].kind };
        if (qtys.length && out.bareQty === null) { out.bareQty = qtys[0].n; out.bareUnit = qtys[0].unit || (boxWord ? 'box' : null); }
        continue;
      }
      // Each size/quantity goes to the closest product before it (or after it if none before).
      const owner = (m) => {
        let best = null;
        for (const p of prods) if (p.i <= m.i) best = p;
        return best || prods[0];
      };
      for (const p of prods) { p.qty = null; p.unit = null; p.size = null; }
      for (const z of sizes) { const p = owner(z); if (!p.size) p.size = z; }
      for (const q of qtys) { const p = owner(q); if (p.qty === null) { p.qty = q.n; p.unit = q.unit; } }
      if (boxWord) for (const p of prods) if (!p.unit) p.unit = 'box';

      for (const p of prods) {
        const q = Object.assign({}, p.q);
        // "Parachute 500 wala 10" -> 500 is the pack size, not a quantity, when such a pack exists.
        if (!p.size && p.qty !== null && ctx.catalog) {
          const family = ctx.catalog.match(Object.assign({}, q));
          const fam = Array.isArray(family) ? family : family.list;
          const segQ = qtys.filter((x) => owner(x) === p);
          const packHit = (n) => fam.find((f) => f.pack.amount === n && n >= 40);
          if (segQ.length >= 2 && packHit(segQ[0].n)) { const hit = packHit(segQ[0].n); p.size = { base: hit.pack.base, kind: hit.pack.kind }; p.qty = segQ[1].n; p.unit = segQ[1].unit; }
          else if (segQ.length === 1 && packHit(p.qty) && /^(wala|wali|vala|vali|waala|waali|wale|vale)$/.test(tokens[segQ[0].end] || '')) { const hit = packHit(p.qty); p.size = { base: hit.pack.base, kind: hit.pack.kind }; p.qty = null; p.unit = null; }
        }
        if (p.size) q.size = { base: p.size.base, kind: p.size.kind };
        let qty = p.qty, unit = p.unit || (qty !== null ? 'piece' : null);
        if (unit === 'dozen' && qty !== null) { qty = qty * 12; unit = 'piece'; } // a dozen is always 12
        if (qty !== null && !Number.isInteger(qty)) unit = 'fraction';
        let matches = ctx.catalog ? ctx.catalog.match(q) : [];
        let converted = null;
        // "Saffola Gold 10 litre": no 10-litre pack, so it means ten 1-litre packs (README rule).
        if (ctx.catalog && q.size && Array.isArray(matches) && !matches.length && qty === null) {
          const fam = ctx.catalog.match(Object.assign({}, q, { size: null }));
          const list = (Array.isArray(fam) ? fam : fam.list).filter((f) => f.pack.kind === q.size.kind && q.size.base % f.pack.base === 0)
            .sort((a, b) => a.pack.base - b.pack.base);
          if (list.length) { matches = [list[0]]; qty = q.size.base / list[0].pack.base; unit = 'piece'; converted = { said: p.size.amount + ' ' + p.size.unit, packs: qty, pack: list[0].Pack_Size }; }
        }
        out.items.push({ q, qty, unit, matches, converted, text: tokens.slice(p.i, p.end).join(' ') });
      }
    }
    // "naariyal tel wala bada dabba ... , 6 piece": one product without a number, and a number said
    // in PIECES elsewhere in the sentence -> that is its quantity (pieces win over the "dabba" word).
    if (out.items.length === 1 && out.items[0].qty === null && out.bareQty !== null && out.bareUnit === 'piece' && !out.conditional) {
      out.items[0].qty = out.bareQty; out.items[0].unit = 'piece';
      out.bareQty = null; out.bareUnit = null;
    }
    // "20 Livon if discount, otherwise 10": the 10 may sit after a comma, away from the product.
    // With one product and no number of its own, the "otherwise" number is its quantity.
    if (out.conditional && out.items.length === 1 && out.items[0].qty === null) {
      out.items[0].qty = out.conditional.elseQty;
      if (out.bareQty === out.conditional.elseQty) { out.bareQty = null; out.bareUnit = null; }
    }
    return out;
  }

  return { parse, normalise, detectScript, looksEnglish, parseTime, _reset: () => { LEX = null; } };
});
