// 内存探针：全新 Chromium 加载四倍批并执行 120 次切换，分类采样各进程 RSS。
import { spawn } from 'node:child_process';
import { execSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const CHROME = '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const LIB = '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu';

const server = spawn(process.execPath, [join(HERE, 'serve.mjs'), 'dist', '0'], { cwd: ROOT, stdio: ['ignore', 'pipe', 'ignore'] });
let baseUrl;
await new Promise((resolveReady, reject) => {
  server.stdout.on('data', (chunk) => {
    const m = chunk.toString().match(/SERVE_READY http:\/\/127\.0\.0\.1:(\d+)\//);
    if (m) { baseUrl = `http://127.0.0.1:${m[1]}`; resolveReady(); }
  });
  setTimeout(() => reject(new Error('server timeout')), 10000);
});

const leanArgs = [
  '--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--disable-setuid-sandbox',
  '--disable-extensions', '--disable-background-networking', '--disable-default-apps',
  '--disable-component-update', '--disable-sync', '--no-first-run', '--no-default-browser-check',
  '--disable-software-rasterizer', '--disable-background-timer-throttling',
  '--js-flags=--max-old-space-size=384',
];
const browser = await chromium.launch({
  executablePath: CHROME, headless: true, args: leanArgs,
  env: { ...process.env, LD_LIBRARY_PATH: existsSync(join(LIB, 'libnss3.so')) ? LIB : '' },
});
const mainPid = (() => {
  const out = execSync('ps -eo pid=,ppid=,args=', { encoding: 'utf8' });
  for (const line of out.trim().split('\n')) {
    const m = line.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/);
    if (m && m[3].startsWith(CHROME) && m[3].includes('--headless') && !m[3].includes('--type=')) return Number(m[1]);
  }
  return null;
})();
console.log('mainPid', mainPid, 'baseUrl', baseUrl);

const peaks = { tree: 0, renderer: 0, browserMain: 0 };
const rolePeak = {};
const sampler = setInterval(() => {
  const out = execSync('ps -eo pid=,ppid=,rss=,args=', { encoding: 'utf8' });
  const rows = out.trim().split('\n').map((line) => {
    const m = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
    return m ? { pid: +m[1], ppid: +m[2], rss: +m[3], args: m[4] } : null;
  }).filter(Boolean);
  const desc = new Set([mainPid]);
  let changed = true;
  while (changed) { changed = false; for (const r of rows) if (!desc.has(r.pid) && desc.has(r.ppid)) { desc.add(r.pid); changed = true; } }
  let tree = 0;
  for (const r of rows) {
    if (!desc.has(r.pid)) continue;
    tree += r.rss;
    let role = 'other';
    if (r.pid === mainPid) role = 'browser-main';
    else if (r.args.includes('--type=renderer')) role = 'renderer';
    else if (r.args.includes('--type=gpu-process')) role = 'gpu';
    else if (r.args.includes('--type=utility')) role = 'utility';
    else if (r.args.includes('--type=zygote')) role = 'zygote';
    rolePeak[role] = Math.max(rolePeak[role] ?? 0, r.rss);
    if (role === 'renderer') peaks.renderer = Math.max(peaks.renderer, r.rss);
    if (role === 'browser-main') peaks.browserMain = Math.max(peaks.browserMain, r.rss);
  }
  peaks.tree = Math.max(peaks.tree, tree);
}, 200);

const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();
const t0 = Date.now();
await page.goto(`${baseUrl}/web/index.html?batch=./data-scale4/batch.json`, { waitUntil: 'domcontentloaded' });
await page.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 20000 });
console.log('ready at', Date.now() - t0, 'ms');
await page.evaluate(() => window.__DISPATCH__.timedAdjudication());
for (let i = 0; i < 120; i += 1) await page.evaluate((id) => window.__DISPATCH__.selectPackage(id), `PKG-4X-${String(i + 1).padStart(3, '0')}`);
await page.waitForFunction(() => window.__DISPATCH__.boardRendered() === true, null, { timeout: 10000 }).catch(() => {});
await new Promise((r) => setTimeout(r, 4000));
clearInterval(sampler);
console.log('PEAKS MiB', JSON.stringify({
  tree: +(peaks.tree / 1024).toFixed(1),
  renderer: +(peaks.renderer / 1024).toFixed(1),
  browserMain: +(peaks.browserMain / 1024).toFixed(1),
  roles: Object.fromEntries(Object.entries(rolePeak).map(([k, v]) => [k, +(v / 1024).toFixed(1)])),
}, null, 2));
await context.close();
await browser.close();
server.kill('SIGTERM');
process.exit(0);
