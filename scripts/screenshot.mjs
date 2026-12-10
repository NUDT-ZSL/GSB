import { execFileSync, spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const root = join(scriptDir, '..');
const outputDir = join(root, 'artifacts', 'screenshots');
mkdirSync(outputDir, { recursive: true });
const port = Number(process.env.SCREENSHOT_PORT ?? 4230);
const baseUrl = `http://127.0.0.1:${port}`;
const legendVersion = process.env.LEGEND_VERSION ?? 'v1';

execFileSync(process.execPath, ['scripts/switch-legend.mjs', legendVersion, '--target=dist'], { cwd: root, stdio: 'pipe' });
const server = spawn(process.execPath, ['scripts/serve.mjs'], {
  cwd: root,
  env: { ...process.env, PORT: String(port), TMPDIR: join(root, '.tmp') },
  stdio: 'ignore',
});
await new Promise((resolve, reject) => {
  const timer = setInterval(async () => {
    try {
      const response = await fetch(`${baseUrl}/__gsb/health`);
      if (response.ok) { clearInterval(timer); resolve(); }
    } catch {}
  }, 100);
  setTimeout(() => { clearInterval(timer); reject(new Error('screenshot server timeout')); }, 15000);
});

const browser = await chromium.launch({
  headless: true,
  executablePath: '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server'],
  env: {
    ...process.env,
    HOME: '/home/liang',
    TMPDIR: join(root, '.tmp'),
    LD_LIBRARY_PATH: `/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu:${process.env.LD_LIBRARY_PATH ?? ''}`,
  },
});

async function shot(name, path, viewport, fullPage = false) {
  const context = await browser.newContext({ viewport, deviceScaleFactor: 1, hasTouch: viewport.width < 1000 });
  const page = await context.newPage();
  await page.goto(`${baseUrl}${path}`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('html[data-gsb-ready="true"]', { timeout: 12000 });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await page.waitForTimeout(350);
  const file = join(outputDir, `${legendVersion}-${name}.png`);
  await page.screenshot({ path: file, fullPage });
  console.log(file);
  await context.close();
}

try {
  await shot('desktop-single', '/profile?profile=single-segment&scale=2', { width: 1440, height: 900 });
  await shot('desktop-duplicate', '/profile?profile=duplicate-marks&scale=2', { width: 1440, height: 900 });
  await shot('desktop-empty', '/profile?profile=empty-profile&scale=1', { width: 1440, height: 900 });
  await shot('tablet-duplicate', '/profile?profile=duplicate-marks&scale=2', { width: 820, height: 1180 });
  await shot('desktop-legend', '/legend', { width: 1440, height: 1200 }, true);
} finally {
  await browser.close().catch(() => {});
  server.kill('SIGTERM');
  setTimeout(() => server.kill('SIGKILL'), 500);
}
