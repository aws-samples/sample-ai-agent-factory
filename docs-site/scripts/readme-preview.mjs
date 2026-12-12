/**
 * Renders readme/site-home.jpg: the first screen of the built site's Home page, which the repository
 * README shows under its link to the documentation. Run after a change to that screen:
 * `npm run build && node scripts/readme-preview.mjs`.
 *
 * The page is read from dist through a local server on a free port, under the path GitHub Pages serves
 * it from, so the picture is the page a reader gets and nothing is fetched from the network. The
 * constellation behind the hero takes its seed from Math.random; here that is a fixed sequence, and
 * motion is reduced, so two runs on one build write the same picture. The seed is one that leaves the
 * words of the screen clear of the constellation's nodes.
 */
import { once } from 'node:events';
import { createServer } from 'node:http';
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const siteRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const dist = path.join(siteRoot, 'dist');
const target = path.join(siteRoot, 'readme', 'site-home.jpg');
const BASE = '/sample-ai-agent-factory/';
// Wide enough for the two motion controls at the lower right to stand side by side.
const VIEWPORT = { width: 1440, height: 810 };
const SCALE = 2;
const SEED = 16;
/** @type {Record<string, string>} */
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.woff2': 'font/woff2', '.json': 'application/json', '.txt': 'text/plain; charset=utf-8',
};

if (!existsSync(path.join(dist, 'index.html'))) {
  console.error('readme preview: dist/index.html is missing; run `npm run build` first');
  process.exit(1);
}

/**
 * Every file under a folder, those of the folders inside it included.
 * @param {string} folder
 * @returns {string[]}
 */
function filesUnder(folder) {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(folder, entry.name);
    if (entry.isDirectory()) return filesUnder(file);
    return entry.isFile() ? [file] : [];
  });
}

// The files of dist, listed once, each under the address GitHub Pages serves it at; a folder answers with
// its index.html. The server only looks an address up in this list, so no part of a request names a file.
/** @type {Map<string, string>} */
const served = new Map();
for (const file of filesUnder(dist)) {
  const urlPath = BASE + path.relative(dist, file).split(path.sep).join('/');
  served.set(urlPath, file);
  if (path.basename(file) === 'index.html') served.set(urlPath.slice(0, -'index.html'.length), file);
}

const server = createServer((request, response) => {
  const file = served.get(new URL(request.url ?? '/', 'http://localhost').pathname);
  if (file === undefined) {
    response.writeHead(404).end();
    return;
  }
  response.writeHead(200, { 'content-type': TYPES[path.extname(file)] ?? 'application/octet-stream' });
  response.end(readFileSync(file));
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
const address = server.address();
if (address === null || typeof address === 'string') {
  console.error('readme preview: the local server did not report a port');
  process.exit(1);
}
const { port } = address;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: VIEWPORT, deviceScaleFactor: SCALE, colorScheme: 'dark', reducedMotion: 'reduce' });
// mulberry32 with a fixed seed in place of Math.random, before any script of the page runs.
await page.addInitScript((seed) => {
  let state = seed;
  Math.random = () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}, SEED);
/** @type {string[]} */
const failed = [];
page.on('requestfailed', (request) => failed.push(request.url()));
page.on('response', (response) => { if (response.status() >= 400) failed.push(`${response.status()} ${response.url()}`); });
await page.goto(`http://127.0.0.1:${port}${BASE}`, { waitUntil: 'networkidle' });
await page.waitForFunction('document.fonts.status === "loaded"');
await page.waitForTimeout(800);
// The first screen ends where the pinned stage of the story ends: the header's height below the window.
const stage = await page.locator('[data-story-viewport]').boundingBox();
const height = stage ? Math.round(stage.y + stage.height) : 0;
const picture = height > 0
  ? await page.screenshot({ type: 'jpeg', quality: 86, fullPage: true, clip: { x: 0, y: 0, width: VIEWPORT.width, height } })
  : null;
await browser.close();
server.close();

if (failed.length > 0 || picture === null) {
  console.error(`readme preview: the page did not load cleanly:\n  ${failed.join('\n  ') || 'the story stage was not found'}`);
  process.exit(1);
}
mkdirSync(path.dirname(target), { recursive: true });
writeFileSync(target, picture);
console.log(`readme preview: wrote ${path.relative(siteRoot, target)} (${VIEWPORT.width * SCALE} x ${height * SCALE}, ${picture.length} bytes)`);
