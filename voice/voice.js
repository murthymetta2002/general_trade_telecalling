/* ------------------------------------------------------------------------------------------
 * voice/voice.js — the agent's voice (text to speech) and the shopkeeper's mic (speech to text).
 *
 *   GT.Voice.speak(text, 'ta-IN')  -> Promise, resolves when done (or skipped)
 *   GT.Voice.listen('ta-IN')       -> Promise<{ text, confidence }>
 *   GT.Voice.stop()                -> stop talking (the shopkeeper starts speaking = barge-in)
 *   GT.Voice.canListen()           -> is there any way to hear the user in this browser?
 *
 * Speaking, in order of preference (each step is tried only if the one before cannot speak, so the
 * agent never goes quiet when a paid service runs out of credit):
 *   1. Sarvam's Indian voice through our Worker (sounds human). The first sentence is fetched on its
 *      own so speech starts sooner; every line is kept in memory, so a repeated line is not paid twice.
 *      Two failures in a row, or the Worker saying "no credit / daily limit", switch Sarvam off for
 *      10 minutes.
 *  1b. Gemini's voice through the same Worker, streamed: it starts after about a second. Used when
 *      Sarvam is off; switched off the same way if it fails.
 *   2. the browser's own voice for that language (free, instant), a FEMALE voice when there is one
 *      (the agent speaks as a woman: "bol rahi hoon"), slightly slower than normal. Chrome's own
 *      Google voice (e.g. "Google हिन्दी") is preferred: it reads Indian scripts reliably.
 *      Self-check: a voice that "finishes" a sentence far faster than it could be said has skipped
 *      the letters (Chrome on newer Macs: the Hindi voice Lekha says nothing in Devanagari). That
 *      voice is then left out and the sentence is said again by the next one; when no voice is
 *      left, Hindi/Marathi are said in Latin letters ("main bol rahi hoon"), which it can read.
 * Before the browser speaks, voice/speech_text.js rewrites the line for the voice: brand names in the
 * language's own script, no punctuation read out, one sentence at a time.
 *   3. a voice of a language with the same script: Marathi -> Hindi voice (both Devanagari),
 *      Assamese -> Bengali voice (the Assamese letter ৰ is swapped for র so it can be read)
 *   4. nothing — the line is still on screen, the call goes on
 * (A Mac has Hindi, Bengali, Tamil, Telugu, Kannada voices; Gujarati, Malayalam and Odia need Sarvam.)
 *
 * Listening:
 *   1. the browser's speech recognition (Chrome, Edge, Safari)
 *   2. if the browser has none or it fails: record the mic and send it to Sarvam through the Worker
 *
 * Every step has a time limit, so a stuck voice or mic can never freeze the call.
 * ------------------------------------------------------------------------------------------ */
(function (root) {
  'use strict';
  const GT = (root.GT = root.GT || {});
  const synth = root.speechSynthesis;
  const Rec = root.SpeechRecognition || root.webkitSpeechRecognition;
  const worker = () => ((GT.config && GT.config.worker) || '').replace(/\/$/, '');

  // Same-script stand-ins when the browser has no voice / recogniser for a language.
  const SPEAK_FALLBACK = { 'mr-IN': { locale: 'hi-IN', fix: (t) => t }, 'as-IN': { locale: 'bn-IN', fix: (t) => t.replace(/ৰ/g, 'র') } };
  const LISTEN_FALLBACK = { 'as-IN': 'bn-IN' };

  let audio = null;        // the <audio> element playing a Worker voice, so stop() can cut it
  let recognizer = null;   // the running browser recogniser, so stopListening() can end it
  let recorder = null;     // the running MediaRecorder (Worker speech-to-text)

  const timeout = (ms, value) => new Promise((res) => setTimeout(() => res(value), ms));

  // ===================== speaking =====================

  // Browsers load their voice list late; wait for it once (at most 1.5 s).
  let voicesReady = null;
  function voices() {
    if (!synth) return Promise.resolve([]);
    if (!voicesReady) {
      voicesReady = synth.getVoices().length ? Promise.resolve()
        : Promise.race([new Promise((res) => synth.addEventListener('voiceschanged', res, { once: true })), timeout(1500)]);
    }
    return voicesReady.then(() => synth.getVoices());
  }

  // Voice names that are female / male on Mac, Windows (Edge), Chrome and Android.
  const FEMALE = /lekha|veena|isha|kalpana|swara|neerja|heera|aditi|raveena|piya|vani|geeta|soumya|sangeeta|shruti|pallavi|ananya|kavya|tanishaa|female|google/i;
  const MALE = /rishi|hemant|prabhat|ravi|madhur|valluvar|mohan|gagan|pradeep|bashkar|sameer|aarav|kunal|male\b/i;

  // Voices found to skip the letters (see the self-check in speakLines), by name, and per
  // language the voice that then says Hindi/Marathi in Latin letters.
  const silent = new Set();
  const latinVoice = {};
  const verified = new Set();   // voices heard speaking an Indian script properly: no need to check again
  let queued = [];         // the pieces being spoken; kept so Chrome cannot drop them before "end"

  // Browser voices for 'ta-IN', best first: same language, female, Chrome's Google voice,
  // "natural"/online quality. Voices found silent are left out. Empty when there are none.
  async function browserVoices(locale) {
    const all = await voices();
    const norm = (l) => (l || '').replace('_', '-').toLowerCase();
    const want = norm(locale), lang = want.split('-')[0];
    const scored = [];
    for (const v of all) {
      const l = norm(v.lang);
      if (l.split('-')[0] !== lang || silent.has(v.name)) continue;
      let score = l === want ? 20 : 10;
      if (FEMALE.test(v.name) && !/\bmale\b/i.test(v.name)) score += 10;
      if (MALE.test(v.name)) score -= 10;
      if (/google/i.test(v.name) && !v.localService) score += 6;
      if (/natural|neural|online|enhanced|premium/i.test(v.name)) score += 4;
      scored.push([score, v]);
    }
    return scored.sort((a, b) => b[0] - a[0]).map((x) => x[1]);
  }
  const browserVoice = async (locale) => (await browserVoices(locale))[0] || null;

  // Line -> pieces ready for the voice (see voice/speech_text.js): sentences joined up to ~140
  // characters, commas kept as pauses (Chrome silently stops very long utterances).
  function sentences(text, locale, opts) {
    return GT.SpeechText ? GT.SpeechText.forVoice(text, locale, opts) : [text];
  }

  // Did the voice skip the sentence? Real speech takes ~60 ms or more per letter; a voice that
  // cannot read the script "ends" in a few ms. Only letters of Indian scripts count (Latin and
  // digits are read by every voice), and only sentences long enough to judge.
  function skipped(text, ms) {
    const letters = (text.match(/[\u0900-\u0dff]/g) || []).length;
    return letters >= 4 && ms < letters * 40;
  }

  // Speak one sentence with a browser voice. Resolves on end, on error, or after a time limit
  // worked out from the length (some browsers never fire "end").
  // Speak pieces back to back with one voice: all are queued at once, so there is no gap between
  // them. Resolves when the last one ends, with how long the FIRST one took (ms, for the self-check).
  function sayWithBrowser(pieces, voice) {
    const t0 = Date.now();
    let firstMs = 1e9;
    const len = pieces.join(' ').length;
    return Promise.race([
      new Promise((res) => {
        queued = pieces.map((text, i) => {
          const u = new SpeechSynthesisUtterance(text);
          u.voice = voice;
          u.lang = voice.lang;
          u.rate = 0.95;          // a little slower: calmer, easier to follow on a busy shop floor
          if (i === 0) u.onend = u.onerror = () => { firstMs = Date.now() - t0; if (pieces.length === 1) res(firstMs); };
          if (i === pieces.length - 1 && i > 0) u.onend = u.onerror = () => res(firstMs);
          return u;
        });
        queued.forEach((u) => synth.speak(u));
      }),
      timeout(3000 + len * 120, 1e9).then(() => firstMs),
    ]);
  }

  /* Say a line sentence by sentence with the best browser voice for the locale, with the
   * self-check: a sentence a voice skipped is said again by the next voice, and when none is
   * left, in Latin letters by the first one (Hindi/Marathi only). Returns false when the browser
   * has no voice at all for the locale. `alive()` is false once the line was stopped/replaced. */
  // Returns 'spoken', 'none' (no voice for the locale) or 'silent' (every voice skipped the script).
  async function speakLines(text, locale, alive) {
    const lang = locale.slice(0, 2);
    let cands = await browserVoices(locale);
    if (!cands.length && !latinVoice[lang]) return 'none';
    for (;;) {
      if (!alive()) return 'spoken';
      const latin = !cands.length;                          // only the Latin-letters voice is left
      const v = latin ? latinVoice[lang] : cands[0];
      const list = sentences(text, locale, latin ? { latin: true } : undefined);
      if (!list.length) return 'spoken';
      // A voice not yet heard on this script says the first piece alone, to check it really speaks.
      const check = !latin && !verified.has(v.name);
      const ms = await sayWithBrowser(check ? list.slice(0, 1) : list, v);
      if (!check) return 'spoken';
      if (!alive()) return 'spoken';
      if (!skipped(list[0], ms)) {
        verified.add(v.name);
        if (list.length > 1) await sayWithBrowser(list.slice(1), v);
        return 'spoken';
      }
      silent.add(v.name);                                   // this voice cannot read this script
      cands = await browserVoices(locale);
      if (!cands.length) {
        if (lang !== 'hi' && lang !== 'mr') return 'silent';
        latinVoice[lang] = v;                               // no voice left: Hindi/Marathi in Latin letters
      }
    }
  }

  // ---------- the Worker's voices (Sarvam, then Gemini) ----------
  // What the Worker can do, asked once from /health (4 s limit): {tts: Sarvam voice, tts2: Gemini voice}.
  let health = null;
  function workerHealth() {
    if (!worker()) return Promise.resolve({});
    if (!health) {
      health = Promise.race([fetch(worker() + '/health').then((r) => r.json()), timeout(4000, {})]).catch(() => ({}));
    }
    return health;
  }
  // A voice that keeps failing (or has no credit left) is switched off for 10 minutes.
  const down = { sarvam: 0, gemini: 0 }, fails = { sarvam: 0, gemini: 0 };
  const isUp = (v) => Date.now() > down[v];
  function failed(v, final) {
    fails[v]++;
    if (final || fails[v] >= 2) { down[v] = Date.now() + 10 * 60 * 1000; fails[v] = 0; }
  }
  const sarvamOn = async () => !!(await workerHealth()).tts && isUp('sarvam');
  const geminiOn = async () => !!(await workerHealth()).tts2 && isUp('gemini');

  // Sarvam: POST /tts {text, lang} -> {audio: base64 mp3}. Kept in memory by line, so a repeated
  // line ("anything else?") is played again without asking (or paying) for it.
  const clips = new Map();
  async function sarvamClip(text, locale) {
    const key = locale + '|' + text;
    if (clips.has(key)) return clips.get(key);
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 8000);
    try {
      const r = await fetch(worker() + '/tts', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text, lang: locale }), signal: ctrl.signal });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        // 422 = language Sarvam has no voice for (Assamese): not a failure of the service.
        if (r.status !== 422) failed('sarvam', /credit|limit/.test(j.error || ''));
        return null;
      }
      const j = await r.json();
      if (!j.audio) { failed('sarvam'); return null; }
      fails.sarvam = 0;
      const url = `data:${j.mime || 'audio/mpeg'};base64,` + j.audio;
      if (clips.size > 300) clips.delete(clips.keys().next().value);
      clips.set(key, url);
      return url;
    } catch (e) { failed('sarvam'); return null; } finally { clearTimeout(t); }
  }
  function play(url, alive) {
    if (!alive()) return Promise.resolve();
    audio = new Audio(url);
    return new Promise((res) => { audio.onended = audio.onerror = res; audio.play().catch(res); });
  }
  // The first sentence on its own (fetched first, so speaking starts sooner), then the rest.
  function firstAndRest(text) {
    const m = text.match(/^(.{20,}?[.?!।॥])\s+(\S[\s\S]*)$/);
    return m ? [m[1], m[2]] : [text];
  }
  async function sayWithSarvam(text, locale, alive) {
    const parts = firstAndRest(text);
    const clipsP = parts.map((p) => sarvamClip(p, locale));        // both requested at once
    for (let i = 0; i < parts.length; i++) {
      const url = await clipsP[i];
      if (!url) return i === 0 ? false : 'partial:' + parts.slice(i).join(' ');
      await play(url, alive);
      if (!alive()) return true;
    }
    return true;
  }

  // Gemini: POST /tts-stream -> server-sent events, each carrying a piece of raw 16-bit audio.
  // Each piece is scheduled right after the previous one, so the line plays while it arrives.
  let ctx = null, geminiStop = null;
  function audioCtx() {
    const AC = root.AudioContext || root.webkitAudioContext;
    if (!AC) return null;
    if (!ctx) ctx = new AC();
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    return ctx;
  }
  async function sayWithGemini(text, alive) {
    const ac = audioCtx();
    if (!ac) return false;
    const ctrl = new AbortController();
    const sources = [];
    geminiStop = () => { ctrl.abort(); sources.forEach((x) => { try { x.stop(); } catch (e) { /* already ended */ } }); };
    const first = setTimeout(() => ctrl.abort(), 6000);              // no sound within 6 s: give up
    let at = 0, got = false;
    try {
      const r = await fetch(worker() + '/tts-stream', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text }), signal: ctrl.signal });
      if (!r.ok || !r.body) { failed('gemini'); return false; }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done || !alive()) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop();                                          // keep a half-received line
        for (const line of lines) {
          if (!line.startsWith('data:')) continue;
          let j;
          try { j = JSON.parse(line.slice(5)); } catch (e) { continue; }
          const parts = (j.candidates && j.candidates[0] && j.candidates[0].content && j.candidates[0].content.parts) || [];
          for (const p of parts) {
            if (!p.inlineData || !p.inlineData.data) continue;
            const rate = Number((/rate=(\d+)/.exec(p.inlineData.mimeType || '') || [])[1]) || 24000;
            const bytes = Uint8Array.from(atob(p.inlineData.data), (c) => c.charCodeAt(0));
            const pcm = new Int16Array(bytes.buffer, 0, bytes.length >> 1);
            const buffer = ac.createBuffer(1, pcm.length, rate);
            const ch = buffer.getChannelData(0);
            for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
            const src = ac.createBufferSource();
            src.buffer = buffer;
            src.connect(ac.destination);
            if (!got) { clearTimeout(first); at = ac.currentTime + 0.05; got = true; }
            src.start(at);
            at += buffer.duration;
            sources.push(src);
          }
        }
      }
      if (!got) { failed('gemini'); return false; }
      fails.gemini = 0;
      // Resolve when the last piece has been heard (or the line was stopped).
      while (alive() && ac.currentTime < at) await timeout(100);
      return true;
    } catch (e) {
      if (!got && alive()) failed('gemini');
      return got;
    } finally { clearTimeout(first); geminiStop = null; }
  }

  let speakId = 0;   // a newer speak() call cancels an older one still running
  // opts.en: the English meaning of the line, said when no voice can say the call language.
  async function speak(text, locale, opts) {
    stop();
    const id = ++speakId;
    if (!text) return { spoken: false };

    const alive = () => id === speakId;     // false once stopped or replaced by a newer line
    // 1. Sarvam (human-sounding Indian voice); it reads punctuation as pauses, so it gets the line as it is.
    //    If it stops part-way (credit ran out mid-line), the rest goes to the next voice.
    if ((await sarvamOn()) && alive()) {
      const r = await sayWithSarvam(text, locale, alive);
      if (r === true) return { spoken: true, by: 'sarvam' };
      if (typeof r === 'string') text = r.slice(8);
    }
    // 1b. Gemini's voice, streamed (Assamese is left to the browser: Gemini does not list it).
    if (alive() && locale !== 'as-IN' && (await geminiOn()) && alive() && (await sayWithGemini(text, alive))) return { spoken: true, by: 'gemini' };
    if (!alive()) return { spoken: false };
    if (!synth) return { spoken: false, reason: 'no speech in this browser' };
    // 2. The browser's own voice for the language.
    let r = await speakLines(text, locale, alive);
    if (r === 'spoken') return { spoken: true, by: 'browser' };
    // 3. A voice of a language with the same script (Marathi -> Hindi, Assamese -> Bengali).
    const fb = SPEAK_FALLBACK[locale];
    if (fb && alive()) {
      const r2 = await speakLines(fb.fix(text), fb.locale, alive);
      if (r2 === 'spoken') return { spoken: true, by: 'browser-' + fb.locale.slice(0, 2) };
    }
    // 4. No voice can say this language here (e.g. Odia on a Mac): say the English meaning,
    //    so the shopkeeper still hears the agent, as a human caller would switch language.
    if (opts && opts.en && alive() && (await speakLines(opts.en, 'en-IN', alive)) === 'spoken') return { spoken: true, by: 'browser-en' };
    return { spoken: false, reason: 'no voice for ' + locale };
  }

  // Stop talking now (used when the shopkeeper presses the mic, or a new line starts).
  function stop() {
    speakId++;
    if (synth) synth.cancel();
    if (audio) { audio.pause(); audio = null; }
    if (geminiStop) geminiStop();
  }

  // Call from a click (the Call button): browsers only allow sound that a click started.
  function unlock() { audioCtx(); }

  // Which way this page will speak a language: shown on screen so testers know what to expect.
  /* Which voice will speak this language here, for the line under the call header.
   * { kind, name, lang }:  sarvam | gemini | native (a browser voice of the language itself)
   *   latin    that voice could not read the script, so the line is spoken in Latin letters
   *   fallback a voice of a language with the same script (Marathi -> Hindi, Assamese -> Bengali)
   *   none     no voice: the English meaning is spoken */
  async function voiceFor(locale) {
    if (await sarvamOn()) return { kind: 'sarvam', name: 'Sarvam' };
    if (locale !== 'as-IN' && (await geminiOn())) return { kind: 'gemini', name: 'Gemini' };
    const v = await browserVoice(locale);
    if (v) return { kind: 'native', name: v.name };
    const lv = latinVoice[locale.slice(0, 2)];
    if (lv) return { kind: 'latin', name: lv.name };
    const fb = SPEAK_FALLBACK[locale];
    const fv = fb && ((await browserVoice(fb.locale)) || latinVoice[fb.locale.slice(0, 2)]);
    if (fv) return { kind: 'fallback', name: fv.name, lang: fb.locale.slice(0, 2) };
    return { kind: 'none' };
  }

  // ===================== listening =====================

  // Browser speech recognition, one sentence. Rejects with the browser's error code.
  function listenBrowser(locale) {
    return new Promise((resolve, reject) => {
      const r = new Rec();
      recognizer = r;
      r.lang = locale;
      r.interimResults = false;
      r.maxAlternatives = 1;
      let done = false;
      const finish = (fn, v) => { if (!done) { done = true; recognizer = null; clearTimeout(t); fn(v); } };
      const t = setTimeout(() => { r.abort(); finish(reject, 'timeout'); }, 12000);   // nobody spoke
      r.onresult = (e) => {
        const best = e.results[0][0];
        // confidence 0 means the browser did not give one: leave it unknown, not "low"
        finish(resolve, { text: best.transcript, confidence: best.confidence > 0 ? best.confidence : undefined, by: 'browser' });
      };
      r.onerror = (e) => finish(reject, e.error || 'error');
      r.onend = () => finish(reject, 'no-speech');
      r.start();
    });
  }

  // Record the mic (until stopListening() or 8 s) and send it to Sarvam via the Worker.
  // POST /stt?lang=ta-IN with the audio as the body -> {text, lang}
  async function listenWorker(locale) {
    if (!worker() || !root.MediaRecorder || !navigator.mediaDevices) throw 'no-worker';
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const chunks = [];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => chunks.push(e.data);
    const stopped = new Promise((res) => { recorder.onstop = res; });
    recorder.start();
    const t = setTimeout(() => recorder && recorder.state === 'recording' && recorder.stop(), 8000);
    await stopped;
    clearTimeout(t);
    stream.getTracks().forEach((tr) => tr.stop());
    recorder = null;
    const blob = new Blob(chunks, { type: chunks[0] ? chunks[0].type : 'audio/webm' });
    const r = await Promise.race([
      fetch(worker() + '/stt?lang=' + encodeURIComponent(locale), { method: 'POST', headers: { 'content-type': blob.type }, body: blob }),
      timeout(10000, null),
    ]);
    if (!r || !r.ok) throw 'stt-failed';
    const j = await r.json();
    return { text: j.text || '', confidence: j.confidence > 0 ? j.confidence : undefined, by: 'sarvam' };
  }

  /* Hear one sentence. Tries the browser in the call language, then a close language
   * (Assamese -> Bengali), then the Worker. "Nobody spoke" is not retried. */
  async function listen(locale) {
    stop();   // barge-in: the agent stops talking when the shopkeeper starts
    if (Rec) {
      try {
        return await listenBrowser(locale);
      } catch (err) {
        if (err === 'no-speech' || err === 'timeout' || err === 'aborted') throw err;
        if (err === 'language-not-supported' && LISTEN_FALLBACK[locale]) {
          try { return await listenBrowser(LISTEN_FALLBACK[locale]); } catch (e) { /* fall through to the Worker */ }
        }
        if (err === 'not-allowed') throw err;   // mic blocked: the user must allow it
      }
    }
    return listenWorker(locale);
  }

  // End listening early (second press on the mic button).
  function stopListening() {
    if (recognizer) recognizer.stop();
    if (recorder && recorder.state === 'recording') recorder.stop();
  }

  const canListen = () => !!Rec || (!!worker() && !!root.MediaRecorder);

  // Some built-in browsers (the Claude desktop app's) always speak with the computer's default voice,
  // whatever voice the page picks. The page then tells the tester to open it in Chrome or Edge.
  const fixedVoice = () => typeof navigator !== 'undefined' && /\bClaude\/\d/.test(navigator.userAgent || '');

  GT.Voice = { speak, stop, unlock, listen, stopListening, canListen, voiceFor, fixedVoice };
})(typeof self !== 'undefined' ? self : this);
