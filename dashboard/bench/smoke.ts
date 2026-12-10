import { chromium } from 'playwright';

const libDir = `${process.cwd()}/.locallibs/usr/lib/x86_64-linux-gnu`;
process.env.LD_LIBRARY_PATH = `${libDir}:${process.env.LD_LIBRARY_PATH ?? ''}`;

const browser = await chromium.launch({
  headless: true,
  env: { ...process.env, LD_LIBRARY_PATH: process.env.LD_LIBRARY_PATH },
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server'],
});
const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
const errors: string[] = [];
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()); });
page.on('pageerror', (err) => errors.push(String(err)));
page.on('requestfailed', (req) => errors.push(`REQFAIL ${req.url()} ${req.failure()?.errorText}`));

await page.goto('http://127.0.0.1:8080/?scale=base', { waitUntil: 'domcontentloaded', timeout: 10000 });
await page.waitForTimeout(3000);
const bodyHtml = await page.content();
console.log('bodylen', bodyHtml.length);
await page.waitForFunction(() => (window as unknown as { __appReady?: boolean }).__appReady === true, { timeout: 15000 });
const tti = await page.evaluate(() => (window as unknown as { __ttiMs: number }).__ttiMs);
const floors = await page.locator('.floor-row').count();
const heads = await page.locator('.building-head h2').allTextContents();
const noRec = await page.locator('.no-record').count();
console.log(JSON.stringify({ tti, floors, heads, noRec, errors }, null, 2));
await browser.close();
