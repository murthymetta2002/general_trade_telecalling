# Worker setup (free Cloudflare account, about 10 minutes)

## Quick path with the command line (this deployment)
`worker/wrangler.toml` is already set up for https://murthymetta2002.github.io/general_trade_telecalling/
(Worker `gt-voice-agent`, `ALLOWED_ORIGINS`, D1 binding `ORDERS`). From the repository root:
```bash
npx wrangler login                                                  # opens the browser once
npx wrangler d1 create gt-orders                                    # copy the database_id into worker/wrangler.toml
npx wrangler d1 execute gt-orders --remote --config worker/wrangler.toml --file worker/schema.sql
npx wrangler d1 execute gt-orders --remote --config worker/wrangler.toml --file worker/seed.sql
npx wrangler secret put SARVAM_API_KEY --config worker/wrangler.toml  # paste the key at the prompt
npx wrangler secret put GEMINI_API_KEY --config worker/wrangler.toml
npx wrangler deploy --config worker/wrangler.toml                   # prints https://gt-voice-agent.<subdomain>.workers.dev
```
Put the printed address in `config.js` (`worker:`), then push. Keys for local runs go in `worker/.dev.vars`
(`SARVAM_API_KEY=...` lines; ignored by git), read by both `wrangler dev` and `scripts/dev_server.mjs`.

## Dashboard path

The Worker keeps the API keys off the public page. The page works without it (rules + browser voice);
with it you also get LLM mode, Sarvam voices for every language, and Sarvam speech-to-text.

1. Sign up at https://dash.cloudflare.com (free plan is enough).
2. **Workers & Pages → Create → Create Worker** → name it `gt-voice-agent` → **Deploy**.
3. **Edit code** → delete the sample → paste all of `worker/worker.js` → **Deploy**.
4. **Settings → Variables and Secrets → Add**:
   - `SARVAM_API_KEY` — type **Secret**
   - `GEMINI_API_KEY` — type **Secret** (optional backup)
   - `ALLOWED_ORIGINS` — type Text, e.g. `https://<your-github-user>.github.io,http://localhost:8765`
5. Open `https://gt-voice-agent.<your-subdomain>.workers.dev/health` — it should show
   `{"ok":true,"llm":true,"tts":true,"stt":true}` (true/false only; keys are never shown).
6. Put that address in `config.js` → `worker: 'https://gt-voice-agent.<your-subdomain>.workers.dev'`.

**Orders table (optional, the stand-in for the distributor's order system).** Without it the call
still works and the order stays in the Record tab. With wrangler (`npm i -g wrangler`, `wrangler login`):
```bash
wrangler d1 create gt-orders
wrangler d1 execute gt-orders --remote --file worker/schema.sql
wrangler d1 execute gt-orders --remote --file worker/seed.sql   # prices, shops, stock to check orders against
```
then bind it to the Worker as `ORDERS` (**Settings → Bindings → D1 database**, or a `[[d1_databases]]`
block in `wrangler.toml`). `/health` then shows `"orders":true`. `ORDERS_DAILY_CAP` (default `2000`)
limits new orders a day, so the public demo cannot be used to fill the table.

To test the order system on a local copy (CI does this on every push), see section 6 of the main
README: it uses `tests/wrangler.order_test.toml`, so it needs no account. Load `seed.sql` again
before each run: it resets the stock the test takes.

Optional text variables: `GEMINI_MODEL` (default `gemini-flash-lite-latest`), `GEMINI_TTS_MODEL`
(default `gemini-3.1-flash-tts-preview`), `GEMINI_VOICE` (default `Kore`), `TTS_SPEAKER` (default `priya`),
`TTS_DAILY_CHARS` (default `150000`: Sarvam voice characters a day). Optional KV binding `USAGE`
makes the daily count exact across Worker instances.

## When the Sarvam credit runs out
Nothing breaks. The voice steps down by itself: Sarvam → Gemini voice (`/tts-stream`, same Worker,
uses the Gemini key) → the browser's own voice → the English meaning. Sarvam answering "no credit"
(402/403/429) is skipped for 10 minutes; the daily cap and the cache (a line said before costs nothing)
make the credit last. The AI does the same: Sarvam → Gemini → the rules, which can run a whole call alone.

## Running it on your own computer
`node scripts/dev_server.mjs` serves the page on http://localhost:8765 together with this Worker,
reading the keys from a local `.env` file outside the repository (see the top of that script).

Cost control: only sites in `ALLOWED_ORIGINS` can use it (the order routes too), inputs are size-capped, and Sarvam
stops at the credit you top up (no surprise bills). Rotate the keys after the challenge.
