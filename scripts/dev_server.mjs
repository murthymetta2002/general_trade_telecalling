/* ------------------------------------------------------------------------------------------
 * scripts/dev_server.mjs — run the whole thing on your own computer, keys included.
 *
 *   node scripts/dev_server.mjs            then open http://localhost:8765
 *
 * It serves the page (like GitHub Pages) and runs worker/worker.js itself under /api (like
 * Cloudflare), so Sarvam's voice and the AI work locally before the Worker is deployed.
 *
 * Keys: read from a .env file OUTSIDE this repository (never committed, never sent to the page):
 *   ENV_FILE=/path/to/.env node scripts/dev_server.mjs
 * Default: ../Marico/.env next to this repository. The file holds lines like SARVAM_API_KEY=...
 * The page gets config.js with worker = http://localhost:8765/api; the real config.js is not changed.
 * ------------------------------------------------------------------------------------------ */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.env.PORT) || 8765;
const ORIGIN = `http://localhost:${PORT}`;
// Fallback: worker/.dev.vars (ignored by git, never served: dot-files are refused below), the same file `wrangler dev` reads.
const ENV_FILE = process.env.ENV_FILE || [path.join(ROOT, '..', 'Marico', '.env'), path.join(ROOT, 'worker', '.dev.vars')].find((f) => fs.existsSync(f)) || '';

// Keys from the .env file (KEY=value lines). Only their presence is ever printed.
const env = { ALLOWED_ORIGINS: ORIGIN };
if (fs.existsSync(ENV_FILE)) {
  for (const line of fs.readFileSync(ENV_FILE, 'utf8').split('\n')) {
    const m = line.match(/^\s*([A-Z_]+)\s*=\s*(.*)\s*$/);
    if (m) env[m[1]] = m[2].replace(/^["']|["']$/g, '');
  }
}
console.log('keys:', ['SARVAM_API_KEY', 'GEMINI_API_KEY'].map((k) => `${k} ${env[k] ? 'found' : 'missing'}`).join(', '));

// worker.js is written for Cloudflare (an ES module); load the same file here.
const src = fs.readFileSync(path.join(ROOT, 'worker', 'worker.js'), 'utf8');
const worker = (await import('data:text/javascript,' + encodeURIComponent(src))).default;

const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon' };

http.createServer(async (req, res) => {
  const url = new URL(req.url, ORIGIN);
  try {
    // /api/... -> the Worker (same code as on Cloudflare).
    if (url.pathname.startsWith('/api/')) {
      const chunks = [];
      for await (const c of req) chunks.push(c);
      const headers = new Headers(req.headers);
      if (!headers.get('origin')) headers.set('origin', ORIGIN);     // same-page requests may omit it
      const r = await worker.fetch(new Request(ORIGIN + url.pathname.slice(4) + url.search, {
        method: req.method, headers, body: ['GET', 'HEAD', 'OPTIONS'].includes(req.method) ? undefined : Buffer.concat(chunks),
      }), env);
      res.writeHead(r.status, Object.fromEntries(r.headers));
      if (r.body) for await (const c of r.body) res.write(c);          // streams (Gemini voice) pass through
      return res.end();
    }
    // config.js: point the page at the local Worker.
    if (url.pathname === '/config.js') {
      res.writeHead(200, { 'content-type': 'text/javascript', 'cache-control': 'no-store' });
      return res.end(`window.GT = window.GT || {};\nwindow.GT.config = { worker: '${ORIGIN}/api' };\n`);
    }
    // Everything else: files from the repository.
    let file = path.normalize(path.join(ROOT, decodeURIComponent(url.pathname)));
    if (!file.startsWith(ROOT) || /[\\/]\./.test(file.slice(ROOT.length))) { res.writeHead(403); return res.end(); }   // no ../ or dot-files
    if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'index.html');
    if (!fs.existsSync(file)) { res.writeHead(404); return res.end('not found'); }
    res.writeHead(200, { 'content-type': TYPES[path.extname(file)] || 'application/octet-stream', 'cache-control': 'no-store' });
    fs.createReadStream(file).pipe(res);
  } catch (e) {
    console.error(e);
    if (!res.headersSent) res.writeHead(500);
    res.end();
  }
}).listen(PORT, () => console.log(`open ${ORIGIN}`));
