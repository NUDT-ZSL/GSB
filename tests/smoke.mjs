// 真实 Chromium 冒烟：验证首屏读数、面板切换与遥测事件完整性。
import { chromium } from 'playwright';

const executablePath =
  process.env.CHROMIUM_PATH ??
  '/home/liang/.cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell';

const browser = await chromium.launch({
  executablePath,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server'],
  env: { ...process.env },
});
const page = await browser.newPage({ viewport: { width: 1024, height: 768 }, deviceScaleFactor: 2 });
const consoleErrors = [];
page.on('console', (message) => {
  if (message.type() === 'error') consoleErrors.push(message.text());
});
page.on('pageerror', (error) => consoleErrors.push(String(error)));

await page.goto('http://127.0.0.1:4321/?scale=baseline&audit=smoke', { waitUntil: 'domcontentloaded' });
await page.waitForFunction(() => window.__AUDIT__ !== undefined, { timeout: 8000 });

const build = await page.evaluate(() => window.__AUDIT__.getBuild());
console.log('BUILD', JSON.stringify(build));

const firstValues = await page.$$eval('.readout-value', (nodes) => nodes.map((node) => node.textContent));
console.log('FIRST PANEL VALUES', JSON.stringify(firstValues));

await page.click('[data-panel-id="thermal-1"]');
await page.waitForFunction(
  () => {
    const events = window.__AUDIT__.getEvents();
    return events.filter((event) => event.type === 'panel_ready').length >= 2;
  },
  { timeout: 5000 },
);
await page.click('[data-panel-id="scope-1"]');
await page.waitForFunction(
  () => window.__AUDIT__.getEvents().filter((event) => event.type === 'panel_ready').length >= 3,
  { timeout: 5000 },
);

const summary = await page.evaluate(() => {
  const events = window.__AUDIT__.getEvents();
  const count = (type) => events.filter((event) => event.type === type).length;
  const worker = (type) =>
    events.filter((event) => event.type === 'worker_event' && event.event.type === type).length;
  return {
    panelReady: count('panel_ready'),
    invalidated: count('object_invalidated'),
    returned: count('object_ownership_returned'),
    postInvalidation: events.filter(
      (event) => event.type === 'object_use' && event.valid === false,
    ).length,
    compute: worker('compute'),
    cacheHit: worker('cache_hit'),
    transferred: worker('object_transferred'),
  };
});
console.log('SUMMARY', JSON.stringify(summary));
console.log('CONSOLE_ERRORS', JSON.stringify(consoleErrors));
await browser.close();
