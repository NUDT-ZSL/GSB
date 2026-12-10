import { ensureServer, launchBrowser, WIDE, LAPTOP, NORMAL_NET, newThrottledContext, waitForServer, ROOT } from './lib.js';
import { resolve } from 'node:path';

await ensureServer();
await waitForServer();
const browser = await launchBrowser();
for (const [vp, scale] of [[WIDE, 'scale3x'], [LAPTOP, 'scale3x']] as const) {
  const { context, page } = await newThrottledContext(browser, NORMAL_NET, vp);
  await page.goto(`http://127.0.0.1:8080/?scale=${scale}`, { waitUntil: 'commit' });
  await page.waitForFunction(() => (window as unknown as { __appReady?: boolean }).__appReady === true);
  await page.waitForTimeout(1600);
  await page.screenshot({ path: resolve(ROOT, 'reports', `dashboard-${vp.name}-scale3x.png`) });
  await page.close().catch(() => undefined);
  await context.close().catch(() => undefined);
}
await browser.close().catch(() => undefined);
process.exit(0);
console.log('scale3x screenshots written');
