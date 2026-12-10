/* config.js — the one setting the live page needs.
 *
 * worker: address of our Cloudflare Worker (worker/worker.js, deployed with worker/wrangler.toml).
 * It holds the API keys and gives the page: /llm (AI understanding), /tts (Sarvam voice),
 * /tts-stream (Gemini voice, the backup), /stt (Sarvam speech-to-text), /orders (D1 order table).
 * Only https://murthymetta2002.github.io may use it (ALLOWED_ORIGINS in worker/wrangler.toml).
 * This address is not a secret — the keys stay inside the Worker and never reach the browser.
 * Leave it empty and the page still works fully: rules for understanding, the browser's own
 * voice and speech recognition.
 *
 * After `npx wrangler deploy --config worker/wrangler.toml`, paste the URL it prints here, e.g.
 *   worker: 'https://gt-voice-agent.<your-subdomain>.workers.dev', */
window.GT = window.GT || {};
window.GT.config = {
  worker: 'https://gt-voice-agent.murthymetta2002.workers.dev',
};
