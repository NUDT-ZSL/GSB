// 生成交付证据截图：桌面头条矛盾包、桌面越界隔离包、平板视口。
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const OUT = join(ROOT, 'artifacts', 'screenshots');
mkdirSync(OUT, { recursive: true });
const CHROME = '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const LIB = '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu';

const server = spawn(process.execPath, [join(HERE, 'serve.mjs'), 'dist', '0'], { cwd: ROOT, stdio: ['ignore', 'pipe', 'ignore'] });
let baseUrl;
await new Promise((resolveReady, reject) => {
  server.stdout.on('data', (chunk) => {
    const match = chunk.toString().match(/SERVE_READY http:\/\/127\.0\.0\.1:(\d+)\//);
    if (match) { baseUrl = `http://127.0.0.1:${match[1]}`; resolveReady(); }
  });
  setTimeout(() => reject(new Error('server timeout')), 10000);
});

const browser = await chromium.launch({
  executablePath: CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--disable-setuid-sandbox'],
  env: { ...process.env, LD_LIBRARY_PATH: existsSync(join(LIB, 'libnss3.so')) ? LIB : '' },
});

const desktop = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await desktop.newPage();
await page.goto(`${baseUrl}/web/index.html`, { waitUntil: 'networkidle' });
await page.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 15000 });
await page.evaluate(() => window.__DISPATCH__.selectPackage('PKG-005'));
await page.waitForFunction(() => document.querySelector('#announcement-preview')?.dataset.pending === 'false', null, { timeout: 5000 });
await page.waitForTimeout(600);
await page.screenshot({ path: join(OUT, 'desktop-pkg005-contradiction.png'), fullPage: true });
await page.locator('.exit-bar').screenshot({ path: join(OUT, 'desktop-exit-bar.png') });
await page.locator('.carrier-grid').screenshot({ path: join(OUT, 'desktop-pkg005-carriers.png') });

await page.evaluate(() => window.__DISPATCH__.selectPackage('PKG-025'));
await page.waitForTimeout(400);
await page.screenshot({ path: join(OUT, 'desktop-pkg025-reject-quarantine.png'), fullPage: true });

await page.evaluate(() => window.__DISPATCH__.selectPackage('PKG-003'));
await page.waitForFunction(() => Array.from(document.querySelectorAll('#note-editor img')).every((i) => i.complete && i.naturalWidth > 0), null, { timeout: 5000 }).catch(() => {});
await page.waitForTimeout(400);
await page.screenshot({ path: join(OUT, 'desktop-pkg003-image-only.png'), fullPage: true });
await desktop.close();

const tablet = await browser.newContext({ viewport: { width: 768, height: 1024 }, hasTouch: true, deviceScaleFactor: 2 });
const tabletPage = await tablet.newPage();
await tabletPage.goto(`${baseUrl}/web/index.html?announce=defer`, { waitUntil: 'domcontentloaded' });
await tabletPage.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 15000 });
await tabletPage.waitForTimeout(1200);
await tabletPage.screenshot({ path: join(OUT, 'tablet-768.png'), fullPage: false });
await tablet.close();

await browser.close();
server.kill('SIGTERM');
console.log(`screenshots written to ${OUT}`);
process.exit(0);
