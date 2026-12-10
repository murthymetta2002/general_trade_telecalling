/* ------------------------------------------------------------------------------------------
 * voice/speech_text.js — turns a line on screen into a line the VOICE can say well
 *
 *   GT.SpeechText.forVoice("Saffola Gold 5 litre 12 पीस, MRP 220 रुपये?", 'hi-IN')
 *     -> ["सफोला गोल्ड 5 लीटर 12 पीस, एमआरपी 220 रुपये।"]   (pieces of up to ~140 characters)
 *
 * Why: an Indian-language voice stumbles on English words inside its own script ("Saffola Gold")
 * and some voices read punctuation out loud ("comma", "question mark"). So, before speaking:
 *   1. brand and pack words are written in the call language's own script
 *      (one Devanagari list; other scripts are made from it, see toScript below)
 *   2. "%" becomes the word for percent; symbols are dropped
 *   3. the line is cut into sentences; exclamation marks, quotes and symbols are removed; a question
 *      keeps its "?" (the voice raises its pitch), commas stay (every voice treats them as a short pause), and sentences are joined into pieces
 *      of up to ~140 characters, each ending in a full stop or "?"
 * The screen keeps the original line; only what is spoken changes.
 * ------------------------------------------------------------------------------------------ */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else { root.GT = root.GT || {}; root.GT.SpeechText = factory(); }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // Words from the product list (Product_Master) and the agent's lines, in Devanagari.
  // Longer phrases first, so "coconut oil" wins over "oil".
  const WORDS = [
    ['peanut butter', 'पीनट बटर'], ['coconut oil', 'कोकोनट ऑयल'], ['hair gel', 'हेयर जेल'], ['hair cream', 'हेयर क्रीम'],
    ['aloe vera', 'एलो वेरा'], ['set wet', 'सेट वेट'], ['marico', 'मैरिको'], ['mitra', 'मित्रा'], ['parachute', 'पैराशूट'],
    ['saffola', 'सफोला'], ['livon', 'लिवॉन'], ['nihar', 'निहार'], ['naturals', 'नेचुरल्स'], ['advansed', 'एडवांस्ड'],
    ['jasmine', 'जैस्मिन'], ['gold', 'गोल्ड'], ['active', 'एक्टिव'], ['coconut', 'कोकोनट'], ['oil', 'ऑयल'], ['oats', 'ओट्स'],
    ['masala', 'मसाला'], ['honey', 'हनी'], ['serum', 'सीरम'], ['gel', 'जेल'], ['cream', 'क्रीम'], ['deodorant', 'डियोडरंट'],
    ['hair', 'हेयर'], ['litre', 'लीटर'], ['ml', 'एमएल'], ['kg', 'किलो'], ['g', 'ग्राम'], ['mrp', 'एमआरपी'], ['ai', 'एआई'],
    ['ok', 'ओके'],
  ];
  const PERCENT = { en: ' percent', hi: ' प्रतिशत', mr: ' टक्के', bn: ' শতাংশ', as: ' শতাংশ', ta: ' சதவீதம்', te: ' శాతం',
    kn: ' ಶೇಕಡಾ', ml: ' ശതമാനം', gu: ' ટકા', or: ' ପ୍ରତିଶତ' };

  // Indian scripts are laid out in the same order in Unicode, so a Devanagari letter moves to
  // another script by adding a fixed offset (क U+0915 -> க U+0B95 is +0x280). A few letters a
  // script does not have are first replaced by the closest one it does have.
  const OFFSET = { bn: 0x80, as: 0x80, gu: 0x180, or: 0x200, ta: 0x280, te: 0x300, kn: 0x380, ml: 0x400 };
  const BEFORE = {
    all: { 'ऑ': 'ओ', 'ॉ': 'ो' },                                  // the English "o" in "ऑयल": most scripts lack it
    bn: { 'व': 'ब' }, as: { 'व': 'ब' },
    ta: { 'ख': 'क', 'ग': 'क', 'घ': 'क', 'छ': 'च', 'झ': 'ज', 'ठ': 'ट', 'ड': 'ट', 'ढ': 'ट', 'थ': 'त', 'द': 'त', 'ध': 'त',
      'फ': 'प', 'ब': 'प', 'भ': 'प', 'ं': 'म्', '़': '' },
    ml: { '़': '' }, te: { '़': '' },
  };
  function toScript(deva, lang) {
    if (lang === 'hi' || lang === 'mr') return deva;
    const off = OFFSET[lang];
    if (!off) return null;
    let t = deva;
    if (lang !== 'gu') for (const [a, b] of Object.entries(BEFORE.all)) t = t.split(a).join(b);
    for (const [a, b] of Object.entries(BEFORE[lang] || {})) t = t.split(a).join(b);
    // Hindi drops the "a" after a word's last consonant ("लिवॉन" = livon). Tamil, Telugu, Kannada,
    // Malayalam and Odia would say it ("livona"), so the last consonant gets the no-vowel mark (्).
    if (['ta', 'te', 'kn', 'ml', 'or'].includes(lang)) t = t.replace(/([\u0915-\u0939])(?=\s|$)/g, '$1\u094D');
    return [...t].map((ch) => {
      const c = ch.codePointAt(0);
      return c >= 0x0900 && c <= 0x097f ? String.fromCodePoint(c + off) : ch;
    }).join('');
  }

  // Cache of word lists per language: [[RegExp, spoken form], ...]
  const cache = {};
  function wordsFor(lang) {
    if (!cache[lang]) {
      cache[lang] = WORDS.map(([en, deva]) => {
        const said = toScript(deva, lang);
        // whole words only; "g" only right after a number ("500 g"), so it never eats other words
        const re = en === 'g' ? /(\d)\s*g\b/gi : new RegExp('\\b' + en.replace(' ', '\\s+') + '\\b', 'gi');
        return [re, en === 'g' ? '$1 ' + said : said];
      });
    }
    return cache[lang];
  }

  /* Hindi / Marathi written in Latin letters ("मैं बोल रही हूँ" -> "main bol rahi hoon").
   * Used only as a last resort: some browsers (Chrome on newer Macs) have a Hindi voice that
   * silently skips every Devanagari letter but reads Latin letters, so it can still say this.
   * Each consonant carries an "a" unless a vowel sign or ् follows; that "a" is dropped at the end
   * of a word and between two pronounced syllables ("करते" = kar-te, not ka-ra-te), as Hindi does. */
  const CONS = { 'क': 'k', 'ख': 'kh', 'ग': 'g', 'घ': 'gh', 'ङ': 'n', 'च': 'ch', 'छ': 'chh', 'ज': 'j', 'झ': 'jh', 'ञ': 'n',
    'ट': 't', 'ठ': 'th', 'ड': 'd', 'ढ': 'dh', 'ण': 'n', 'त': 't', 'थ': 'th', 'द': 'd', 'ध': 'dh', 'न': 'n', 'प': 'p',
    'फ': 'ph', 'ब': 'b', 'भ': 'bh', 'म': 'm', 'य': 'y', 'र': 'r', 'ल': 'l', 'ळ': 'l', 'व': 'v', 'श': 'sh', 'ष': 'sh',
    'स': 's', 'ह': 'h' };
  const NUKTA = { 'क': 'q', 'ख': 'kh', 'ग': 'g', 'ज': 'z', 'ड': 'r', 'ढ': 'rh', 'फ': 'f' };   // क़ ज़ ड़ फ़ ...
  const VOWEL = { 'अ': 'a', 'आ': 'aa', 'इ': 'i', 'ई': 'ee', 'उ': 'u', 'ऊ': 'oo', 'ऋ': 'ri', 'ए': 'e', 'ऐ': 'ai',
    'ओ': 'o', 'औ': 'au', 'ऑ': 'o' };
  const SIGN = { 'ा': 'aa', 'ि': 'i', 'ी': 'ee', 'ु': 'u', 'ू': 'oo', 'ृ': 'ri', 'े': 'e', 'ै': 'ai', 'ो': 'o', 'ौ': 'au', 'ॉ': 'o' };
  const DIGIT = (ch) => String(ch.codePointAt(0) - 0x0966);
  function wordToLatin(w) {
    const syl = [];                         // { c: consonant(s), v: vowel, inherent: is v the built-in "a" }
    const ch = [...w];
    for (let i = 0; i < ch.length; i++) {
      const x = ch[i];
      if (CONS[x]) {
        let c = CONS[x];
        if (ch[i + 1] === '़') { c = NUKTA[x] || c; i++; }
        const next = ch[i + 1];
        if (next === '्') { syl.push({ c, v: '', inherent: false }); i++; }
        else if (SIGN[next]) { syl.push({ c, v: SIGN[next], inherent: false }); i++; }
        else syl.push({ c, v: 'a', inherent: true });
      } else if (VOWEL[x]) syl.push({ c: '', v: VOWEL[x], inherent: false });
      else if (x === 'ं' || x === 'ँ') { const n = ch[i + 1] && /[पफबभम]/.test(ch[i + 1]) ? 'm' : 'n'; if (syl.length) syl[syl.length - 1].v += n; else syl.push({ c: '', v: n }); }
      else if (x === 'ः') { if (syl.length) syl[syl.length - 1].v += 'h'; }
      else if (/[०-९]/.test(x)) syl.push({ c: DIGIT(x), v: '', inherent: false });
      else syl.push({ c: x, v: '', inherent: false });
    }
    // drop the built-in "a": at the end of a word of 2+ syllables, and in V C(a) C V
    const n = syl.length;
    if (n > 1 && syl[n - 1].inherent) syl[n - 1].v = '';
    for (let i = n - 2; i > 0; i--) {
      if (syl[i].inherent && syl[i - 1].v && syl[i + 1].c && syl[i + 1].v) syl[i].v = '';
    }
    // long vowels are written double inside a word, single at its end ("baar", but "liya", "rahi")
    const out = syl.map((s) => s.c + s.v).join('');
    return out.replace(/aa$/, 'a').replace(/ee$/, 'i').replace(/ee(n)$/, 'i$1');
  }
  // English shop words keep their English spelling, so the voice says them as people do.
  const LOAN = { 'पीस': 'piece', 'ऑर्डर': 'order', 'डिस्ट्रीब्यूटर': 'distributor', 'स्टॉक': 'stock', 'रेट': 'rate',
    'बिलिंग': 'billing', 'मार्जिन': 'margin', 'प्रोडक्ट': 'product', 'सेल्स': 'sales', 'ऑफिसर': 'officer', 'कॉल': 'call',
    'नोट': 'note', 'डिलीवरी': 'delivery', 'ट्रायल': 'trial', 'टोटल': 'total', 'लीटर': 'litre', 'एमआरपी': 'MRP' };
  function toLatin(text) {
    text = String(text).replace(/[\u0900-\u0963\u0966-\u097f]+/g, (w) => LOAN[w] || w);
    return String(text).replace(/[\u0900-\u0963\u0966-\u097f]+/g, wordToLatin);
  }

  /* Text for the voice, as a list of sentences. locale is like 'hi-IN'.
   * opts.latin: Hindi/Marathi in Latin letters, English words kept as they are (see toLatin). */
  function forVoice(text, locale, opts) {
    const lang = String(locale || 'en').slice(0, 2);
    const latin = !!(opts && opts.latin) && (lang === 'hi' || lang === 'mr');
    let t = String(text || '');
    t = t.replace(/(\d),(?=\d{3}\b)/g, '$1');                 // 1,640 -> 1640
    t = t.replace(/(\d)\s*%/g, '$1' + (latin ? (lang === 'mr' ? ' takke' : ' pratishat') : (PERCENT[lang] || PERCENT.en)));
    t = t.replace(/₹\s*(\d+)/g, '$1');
    if (latin) t = toLatin(t);
    else if (lang === 'hi' || lang === 'mr' || OFFSET[lang]) {
      for (const [re, said] of wordsFor(lang)) t = t.replace(re, said);
    }
    // sentences, each remembering whether it was a question (a voice raises its pitch for "?")
    const sentences = (t.match(/[^.?!।॥]+[.?!।॥]*/g) || [])
      .map((s) => ({ q: /\?/.test(s), s: s.replace(/[.?!।॥]+$/, '') }))
      .map(({ q, s }) => [q, s.replace(/[;:]+/g, ',')                     // a colon / semicolon is a pause, like a comma
        .replace(/["“”'‘’()[\]{}*_#/\\|<>~`^=+-]+/g, ' ')        // symbols are never read out
        .replace(/\s*,[\s,]*/g, ', ').replace(/^[\s,]+|[\s,]+$/g, '').replace(/\s+/g, ' ').trim()])
      .filter(([, s]) => s);
    // Sentences are joined into pieces of up to ~140 characters, each sentence ending in a full stop
    // (the Hindi danda for Devanagari). Fewer, longer pieces flow like one person talking; commas stay
    // as short pauses. Chrome cuts very long pieces off, so a piece never grows past the limit.
    const stop = (lang === 'hi' || lang === 'mr') && !latin ? '।' : '.';
    const out = [];
    for (const [q, s] of sentences) {
      const piece = s + (q ? '?' : stop), last = out.length - 1;
      if (last >= 0 && (out[last] + ' ' + piece).length <= 140) out[last] += ' ' + piece;
      else out.push(piece);
    }
    return out;
  }

  return { forVoice, toScript, toLatin };
});
