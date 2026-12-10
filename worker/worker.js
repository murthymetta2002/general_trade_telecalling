/* ------------------------------------------------------------------------------------------
 * worker/worker.js — our small server on Cloudflare Workers (free plan).
 *
 * Why it exists: the page is public on GitHub Pages, so it must never contain an API key.
 * The keys are stored in Cloudflare as secrets; the page calls this Worker, the Worker adds the
 * key and calls the AI / voice service, and only the result goes back to the page.
 *
 * Routes:
 *   GET  /health  -> {llm, tts, stt}: which services have a key (true/false, never the key)
 *   POST /llm     {system, user}  -> {content, provider, ms}
 *                 Sarvam sarvam-105b with thinking off (fast, all 10 languages); Gemini if Sarvam fails
 *   POST /tts     {text, lang}    -> {audio (base64 mp3), mime, provider}   Sarvam Bulbul voice
 *   POST /tts-stream {text, lang} -> Gemini voice as a stream of audio pieces (server-sent events);
 *                 the page uses it when Sarvam cannot speak (credit used up, failing, over the cap)
 *   POST /stt?lang=hi-IN  (raw audio in the body) -> {text, lang}  Sarvam Saaras speech-to-text
 *   POST /orders  {order}         -> {dms_ref, received_at, duplicate}   stores a confirmed order once
 *   GET  /orders?limit=10         -> {orders, today}   latest orders, newest first (Manager tab)
 *                 /orders is our stand-in for the distributor's order system: a Cloudflare D1
 *                 (SQLite) database, see worker/schema.sql. Each order is checked against the
 *                 system's own prices, shops and stock (worker/seed.sql); the order and the stock it
 *                 takes are written in one transaction, so two calls can never take the same units.
 *                 A retried post returns the first receipt.
 *
 * Never stuck on one paid service:
 *   - Sarvam answering "no credit / too many requests" (402, 403, 429) is skipped for 10 minutes, and
 *     /health says so, so the page goes straight to the next voice instead of waiting each time.
 *   - TTS_DAILY_CHARS (default 150000) caps the Sarvam characters a day, so a demo or a stranger
 *     cannot use up the credit. Counted per Worker instance (plus a KV store named USAGE if bound).
 *   - Each Sarvam voice line is cached by its text and language (Cloudflare cache, 7 days): a line
 *     said again costs nothing.
 *
 * Secrets / settings (Cloudflare dashboard -> the Worker -> Settings -> Variables and Secrets):
 *   SARVAM_API_KEY   (secret)   needed for /llm, /tts, /stt
 *   GEMINI_API_KEY   (secret)   optional backup for /llm
 *   ALLOWED_ORIGINS  (text)     who may call us, e.g. "https://<user>.github.io,http://localhost:8765"
 *   ORDERS           (D1 binding) the orders table; ORDERS_DAILY_CAP (text, default 2000) orders a day
 *   GEMINI_MODEL, GEMINI_TTS_MODEL, GEMINI_VOICE, TTS_SPEAKER, TTS_DAILY_CHARS
 *                    (text, optional) to change the models / voices / cap without editing code
 *
 * Protection: only allowed websites can call it, request sizes are capped, every outside call has a
 * time limit, and errors never echo the key or the provider's raw message.
 * ------------------------------------------------------------------------------------------ */

const SARVAM = 'https://api.sarvam.ai';
const GEMINI = 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions';

// Sarvam's voice has no Assamese; Odia is "od-IN" on their side.
const TTS_LANGS = { 'bn-IN': 1, 'en-IN': 1, 'gu-IN': 1, 'hi-IN': 1, 'kn-IN': 1, 'ml-IN': 1, 'mr-IN': 1, 'od-IN': 1, 'pa-IN': 1, 'ta-IN': 1, 'te-IN': 1 };
const toSarvamLang = (l) => (l === 'or-IN' ? 'od-IN' : l);

export default {
  async fetch(req, env) {
    const origin = req.headers.get('origin') || '';
    const allowed = (env.ALLOWED_ORIGINS || '').split(',').map((s) => s.trim()).filter(Boolean);
    const okOrigin = allowed.includes(origin);
    const cors = okOrigin ? { 'access-control-allow-origin': origin, 'access-control-allow-methods': 'GET,POST,OPTIONS', 'access-control-allow-headers': 'content-type', vary: 'origin' } : {};
    const json = (obj, status) => new Response(JSON.stringify(obj), { status: status || 200, headers: { 'content-type': 'application/json', ...cors } });

    if (req.method === 'OPTIONS') return new Response(null, { status: okOrigin ? 204 : 403, headers: cors });
    const path = new URL(req.url).pathname;
    if (path === '/health') {
      const sarvamTts = !!env.SARVAM_API_KEY && !blocked('tts') && (await charsLeft(env)) > 0;
      return json({ ok: true, llm: !!(env.SARVAM_API_KEY || env.GEMINI_API_KEY), tts: sarvamTts, tts2: !!env.GEMINI_API_KEY, stt: !!env.SARVAM_API_KEY, orders: !!env.ORDERS });
    }
    if (!okOrigin) return json({ error: 'origin not allowed' }, 403);   // stops other websites spending our credit

    try {
      if (path === '/llm' && req.method === 'POST') return json(await llm(await req.json(), env));
      if (path === '/tts' && req.method === 'POST') return json(await tts(await req.json(), env));
      if (path === '/tts-stream' && req.method === 'POST') return await ttsStream(await req.json(), env, cors);
      if (path === '/stt' && req.method === 'POST') return json(await stt(req, env));
      if (path === '/orders' && req.method === 'POST') return json(await saveOrder(req, env));
      if (path === '/orders' && req.method === 'GET') return json(await listOrders(new URL(req.url), env));
      return json({ error: 'not found' }, 404);
    } catch (e) {
      // Short, safe message only (no keys, no provider details).
      return json({ error: e && e.public ? e.message : 'service unavailable' }, (e && e.status) || 502);
    }
  },
};

function fail(message, status) { const e = new Error(message); e.public = true; e.status = status; return e; }

async function withLimit(url, opts, ms) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), ms);
  try { return await fetch(url, { ...opts, signal: ctrl.signal }); } finally { clearTimeout(t); }
}

// ---------- staying away from a paid service that has run out ----------
// Sarvam says 402 / 403 / 429 when the credit is used up or we call too often: skip it for 10 minutes.
const blockedUntil = { tts: 0, llm: 0 };
const blocked = (what) => Date.now() < blockedUntil[what];
function noteFailure(what, status) { if (status === 402 || status === 403 || status === 429) blockedUntil[what] = Date.now() + 10 * 60 * 1000; }

// Daily cap on Sarvam voice characters (TTS_DAILY_CHARS). In memory per Worker instance, and in the
// KV store USAGE when one is bound (then the count is shared by all instances).
const usage = { day: '', chars: 0 };
const today = () => new Date().toISOString().slice(0, 10);
async function charsLeft(env) {
  const cap = Number(env.TTS_DAILY_CHARS) || 150000;
  if (usage.day !== today()) { usage.day = today(); usage.chars = 0; }
  let used = usage.chars;
  if (env.USAGE) used = Math.max(used, Number(await env.USAGE.get('tts:' + today())) || 0);
  return cap - used;
}
async function countChars(env, n) {
  usage.chars += n;
  if (env.USAGE) await env.USAGE.put('tts:' + today(), String(usage.chars), { expirationTtl: 2 * 86400 });
}

// ---------- /llm : Sarvam first, Gemini as backup ----------
async function llm(body, env) {
  const system = String(body.system || ''), user = String(body.user || '');
  // Understanding wants steady answers (0.2); re-saying a line naturally wants a little variety (up to 0.8).
  const temperature = Math.min(0.8, Math.max(0, Number(body.temperature) || 0.2));
  if (!user || system.length + user.length > 12000) throw fail('bad request', 400);
  const messages = [{ role: 'system', content: system }, { role: 'user', content: user }];
  const t0 = Date.now();

  if (env.SARVAM_API_KEY && !blocked('llm')) {
    try {
      const r = await withLimit(SARVAM + '/v1/chat/completions', {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'api-subscription-key': env.SARVAM_API_KEY },
        // reasoning_effort null = thinking off: about 1 s instead of several
        body: JSON.stringify({ model: 'sarvam-105b', messages, temperature, max_tokens: 400, reasoning_effort: null }),
      }, 6000);
      if (r.ok) {
        const j = await r.json();
        const content = j.choices && j.choices[0] && j.choices[0].message && j.choices[0].message.content;
        if (content) return { content, provider: 'sarvam', ms: Date.now() - t0 };
      } else noteFailure('llm', r.status);
    } catch (e) { /* timed out or failed: try Gemini */ }
  }
  if (env.GEMINI_API_KEY) {
    const r = await withLimit(GEMINI, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: 'Bearer ' + env.GEMINI_API_KEY },
      body: JSON.stringify({ model: env.GEMINI_MODEL || 'gemini-flash-lite-latest', messages, temperature }),
    }, 9000);
    if (r.ok) {
      const j = await r.json();
      const content = j.choices && j.choices[0] && j.choices[0].message && j.choices[0].message.content;
      if (content) return { content, provider: 'gemini', ms: Date.now() - t0 };
    }
  }
  throw fail('ai unavailable', 503);
}

// ---------- /tts : Sarvam Bulbul ----------
async function tts(body, env) {
  if (!env.SARVAM_API_KEY) throw fail('no voice key', 503);
  const text = String(body.text || '').slice(0, 1000);
  const lang = toSarvamLang(String(body.lang || ''));
  if (!text) throw fail('bad request', 400);
  if (!TTS_LANGS[lang]) throw fail('language not supported', 422);   // e.g. Assamese: the page uses its own fallback
  const speaker = env.TTS_SPEAKER || 'priya';

  // Said before? Then it is in the cache and costs nothing.
  const cache = typeof caches !== 'undefined' ? caches.default : null;
  const key = new Request('https://tts.cache/' + (await sha(speaker + '|' + lang + '|' + text)));
  if (cache) { const hit = await cache.match(key); if (hit) return Object.assign(await hit.json(), { cached: true }); }

  if (blocked('tts')) throw fail('voice credit unavailable', 503);
  if ((await charsLeft(env)) < text.length) throw fail('daily voice limit reached', 503);
  const r = await withLimit(SARVAM + '/text-to-speech', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'api-subscription-key': env.SARVAM_API_KEY },
    body: JSON.stringify({ text, language_code: lang, model: 'bulbul:v3', speaker, output_audio_codec: 'mp3', speech_sample_rate: 22050 }),
  }, 8000);
  if (!r.ok) { noteFailure('tts', r.status); throw fail('voice failed', 502); }
  const j = await r.json();
  await countChars(env, text.length);
  const out = { audio: (j.audios || []).join(''), mime: 'audio/mpeg', provider: 'sarvam' };
  if (cache && out.audio) await cache.put(key, new Response(JSON.stringify(out), { headers: { 'cache-control': 'max-age=604800' } }));
  return out;
}

// ---------- /tts-stream : Gemini voice, streamed ----------
// The page's second voice. Google sends the speech in small pieces (raw 16-bit audio, 24 kHz) as
// server-sent events; we pass the stream straight through so the page can start playing after
// about a second instead of waiting for the whole line.
async function ttsStream(body, env, cors) {
  if (!env.GEMINI_API_KEY) throw fail('no voice key', 503);
  const text = String(body.text || '').slice(0, 1000);
  if (!text) throw fail('bad request', 400);
  const model = env.GEMINI_TTS_MODEL || 'gemini-3.1-flash-tts-preview';
  const r = await withLimit(`https://generativelanguage.googleapis.com/v1beta/models/${model}:streamGenerateContent?alt=sse`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-goog-api-key': env.GEMINI_API_KEY },
    body: JSON.stringify({
      contents: [{ parts: [{ text }] }],
      generationConfig: { responseModalities: ['AUDIO'], speechConfig: { voiceConfig: { prebuiltVoiceConfig: { voiceName: env.GEMINI_VOICE || 'Kore' } } } },
    }),
  }, 8000);
  if (!r.ok || !r.body) throw fail('voice failed', 502);
  return new Response(r.body, { headers: { 'content-type': 'text/event-stream', 'cache-control': 'no-store', ...cors } });
}

async function sha(text) {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

// ---------- /stt : Sarvam Saaras ----------
async function stt(req, env) {
  if (!env.SARVAM_API_KEY) throw fail('no speech key', 503);
  const lang = toSarvamLang(new URL(req.url).searchParams.get('lang') || 'unknown');
  const audio = await req.arrayBuffer();
  if (!audio.byteLength || audio.byteLength > 2_000_000) throw fail('bad audio', 400);   // ~ under 30 s
  const type = req.headers.get('content-type') || 'audio/webm';
  const form = new FormData();
  form.append('file', new Blob([audio], { type }), 'speech.' + (type.includes('ogg') ? 'ogg' : type.includes('mp4') ? 'm4a' : 'webm'));
  form.append('model', 'saaras:v3');
  form.append('language_code', lang);
  const r = await withLimit(SARVAM + '/speech-to-text', { method: 'POST', headers: { 'api-subscription-key': env.SARVAM_API_KEY }, body: form }, 10000);
  if (!r.ok) throw fail('speech failed', 502);
  const j = await r.json();
  return { text: j.transcript || '', lang: j.language_code || null };
}

// ---------- /orders : a stand-in for the distributor's order system (Cloudflare D1, SQLite) ----------
// The page posts the order record once the retailer has said yes to the read-back. We never trust
// the page: we check the order's shape and arithmetic, then check it again against our own copy of
// the masters (worker/seed.sql): the shop's distributor, each line's billing price and the
// distributor's stock. Only then is it stored. The idempotency key is UNIQUE in the table, so a post
// that is retried (network error, double send) gets the first receipt back, never a second order.
const ORDER_ID = /^ORD-R\d{3}-[A-Z0-9]{4,12}$/;
const ORDER_KEY = /^[A-Za-z0-9_-]{4,64}:v\d{1,4}$/;

function checkOrder(o) {
  const lines = Array.isArray(o.lines) ? o.lines : [];
  const lineOk = (l) => /^P\d{3}$/.test(l.sku) && Number.isInteger(l.qty) && l.qty > 0 && l.qty <= 10000 && Number.isFinite(l.price) && l.price > 0;
  return ORDER_ID.test(o.order_id) && ORDER_KEY.test(o.idempotency_key) && /^R\d{3}$/.test(o.retailer_id) && /^D\d{3}$/.test(o.distributor_id)
    && lines.length >= 1 && lines.length <= 25 && lines.every(lineOk)
    && o.total_inr === lines.reduce((sum, l) => sum + l.qty * l.price, 0);
}

async function saveOrder(req, env) {
  if (!env.ORDERS) throw fail('order store not set up', 503);
  const text = await req.text();
  if (text.length > 20000) throw fail('bad order', 400);
  let o; try { o = JSON.parse(text); } catch (e) { throw fail('bad order', 400); }
  if (!o || !checkOrder(o)) throw fail('bad order', 400);

  // Already received? Same receipt again, nothing new is written.
  const seen = await env.ORDERS.prepare('SELECT dms_ref, received_at FROM orders WHERE idempotency_key = ?').bind(o.idempotency_key).first();
  if (seen) return { ok: true, duplicate: true, dms_ref: seen.dms_ref, received_at: seen.received_at };

  await checkAgainstMasters(o, env);

  // A cap on new orders a day, so the public demo cannot be used to fill the database.
  const day = await env.ORDERS.prepare('SELECT COUNT(*) AS n FROM orders WHERE received_at >= ?').bind(today()).first();
  if (day && day.n >= (Number(env.ORDERS_DAILY_CAP) || 2000)) throw fail('daily order limit reached', 429);

  const dmsRef = 'DMS-' + o.distributor_id + '-' + crypto.randomUUID().slice(0, 6).toUpperCase();
  const receivedAt = new Date().toISOString();
  const lines = JSON.stringify(o.lines.map((l) => ({ sku: l.sku, qty: l.qty, price: l.price })));
  // One transaction (a D1 batch): the order row, and the stock each line takes. If two calls race for
  // the last units, the CHECK on the stock table fails for the second and nothing of it is written.
  // If the same order arrives twice at once, the second hits the unique key: also nothing written.
  const hour = feedHour();
  const take = 'UPDATE stock SET taken = (CASE WHEN feed = ?1 THEN taken ELSE 0 END) + ?2, feed = ?1 WHERE distributor_id = ?3 AND sku = ?4';
  try {
    await env.ORDERS.batch([
      env.ORDERS.prepare(
        `INSERT INTO orders (order_id, idempotency_key, dms_ref, retailer_id, distributor_id, total_inr, lines_json, status, created_at, received_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, 'received_by_distributor', ?, ?)`)
        .bind(o.order_id, o.idempotency_key, dmsRef, o.retailer_id, o.distributor_id, o.total_inr, lines, String(o.created_at || receivedAt).slice(0, 40), receivedAt),
      ...o.lines.map((l) => env.ORDERS.prepare(take).bind(hour, l.qty, o.distributor_id, l.sku)),
    ]);
  } catch (e) {
    const row = await env.ORDERS.prepare('SELECT dms_ref, received_at FROM orders WHERE idempotency_key = ?').bind(o.idempotency_key).first();
    if (row) return { ok: true, duplicate: true, dms_ref: row.dms_ref, received_at: row.received_at };
    if (/CHECK/i.test(String(e && e.message))) throw fail('not enough stock left at the distributor', 409);
    throw fail('order id already used', 409);                        // same order id, different key
  }
  return { ok: true, duplicate: false, dms_ref: dmsRef, received_at: receivedAt };
}

// The demo's stock feed is the workbook, read again every hour: within the hour, orders take from it.
// (In production the distributor's feed arrives every few minutes and already counts its orders.)
function feedHour() { return new Date().toISOString().slice(0, 13); }

// The shop must belong to this distributor, every price must be the billing price, and no line may
// be above the stock left at the distributor. A wrong order is refused with the reason, nothing is stored.
async function checkAgainstMasters(o, env) {
  const shop = await env.ORDERS.prepare('SELECT distributor_id FROM retailers WHERE retailer_id = ?').bind(o.retailer_id).first();
  if (!shop) throw fail('unknown shop', 400);
  if (shop.distributor_id !== o.distributor_id) throw fail('not this shop\'s distributor', 400);
  for (const l of o.lines) {
    const row = await env.ORDERS.prepare(
      `SELECT p.billing_price AS price, s.units - (CASE WHEN s.feed = ? THEN s.taken ELSE 0 END) AS left
       FROM prices p LEFT JOIN stock s ON s.sku = p.sku AND s.distributor_id = ? WHERE p.sku = ?`)
      .bind(feedHour(), o.distributor_id, l.sku).first();
    if (!row) throw fail('unknown product ' + l.sku, 400);
    if (row.price !== l.price) throw fail('price of ' + l.sku + ' is not the billing price', 400);
    if (!(row.left >= l.qty)) throw fail('not enough ' + l.sku + ' left at the distributor', 409);
  }
}

async function listOrders(url, env) {
  if (!env.ORDERS) throw fail('order store not set up', 503);
  const limit = Math.min(20, Math.max(1, Number(url.searchParams.get('limit')) || 10));
  const rows = await env.ORDERS.prepare(
    `SELECT dms_ref, order_id, retailer_id, distributor_id, total_inr, json_array_length(lines_json) AS lines, received_at
     FROM orders ORDER BY received_at DESC LIMIT ?`).bind(limit).all();
  const day = await env.ORDERS.prepare('SELECT COUNT(*) AS n, COALESCE(SUM(total_inr), 0) AS value FROM orders WHERE received_at >= ?').bind(today()).first();
  return { orders: rows.results || [], today: { orders: day.n, value_inr: day.value } };
}
