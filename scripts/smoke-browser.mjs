import { chromium } from 'playwright-core';

const key = process.env.SMOKE_KEY ?? 'gsb-font-scale-40-g12-483a81c8e132';
const base = process.env.SMOKE_BASE ?? 'http://127.0.0.1:43210';
const executablePath = '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const env = {
  ...process.env,
  LD_LIBRARY_PATH: `/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu${process.env.LD_LIBRARY_PATH ? `:${process.env.LD_LIBRARY_PATH}` : ''}`,
};

const browser = await chromium.launch({
  headless: true,
  executablePath,
  env,
  args: ['--disable-dev-shm-usage', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--no-proxy-server'],
});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on('console', (message) => console.log('CONSOLE', message.type(), message.text()));
page.on('pageerror', (error) => console.log('PAGEERROR', error.stack ?? error.message));
page.on('requestfailed', (request) => console.log('REQFAIL', request.url(), request.failure()?.errorText));
page.on('response', (response) => {
  const url = response.url();
  if (url.includes('/api/') || url.includes('/releases/') || url.includes('/dist/') || url.endsWith('.css')) {
    console.log('RESP', response.status(), url);
  }
});

await page.goto(`${base}/?manifest=${key}&from=11&to=12`, { waitUntil: 'domcontentloaded', timeout: 30000 });
await new Promise((resolve) => setTimeout(resolve, 6000));
const state = await page.evaluate(() => ({
  ready: window.__FONT_DEMO_READY__,
  boot: window.__BOOT_ID__,
  storeKeys: Object.keys(window.__FONT_RELEASE_AUDIT__ ?? {}),
  initial: window.__FONT_RELEASE_AUDIT__?.initial
    ? {
        ok: window.__FONT_RELEASE_AUDIT__.initial.ok,
        target: window.__FONT_RELEASE_AUDIT__.initial.targetGenerationIndex,
        activeCount: window.__FONT_RELEASE_AUDIT__.initial.activeCount,
        errors: window.__FONT_RELEASE_AUDIT__.initial.errors,
        mismatches: window.__FONT_RELEASE_AUDIT__.initial.mismatches,
      }
    : null,
  manifestMeta: document.getElementById('manifest-meta')?.textContent,
  status: document.getElementById('status-pill')?.textContent,
  auditText: document.getElementById('audit-json')?.textContent?.slice(0, 3000),
  bodyText: document.body.innerText.slice(0, 2500),
}));
console.log('STATE', JSON.stringify(state, null, 2));
await page.screenshot({ path: 'artifacts/smoke-browser.png', fullPage: true });
await browser.close();
