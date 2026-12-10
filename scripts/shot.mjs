import { chromium } from '@playwright/test';
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(ROOT, 'artifacts', 'shots');
mkdirSync(OUT, { recursive: true });

const server = spawn(process.execPath, [join(ROOT, 'scripts/serve.mjs')], {
  cwd: ROOT,
  env: { ...process.env, PORT: '4181' },
  stdio: 'ignore',
});

async function waitReady() {
  for (let i = 0; i < 50; i += 1) {
    try {
      const response = await fetch('http://127.0.0.1:4181/');
      if (response.ok) return;
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
  }
  throw new Error('server not ready');
}

await waitReady();

const libDir = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';
const browser = await chromium.launch({
  headless: true,
  executablePath: '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  env: {
    ...process.env,
    HOME: '/home/liang',
    LD_LIBRARY_PATH: `${libDir}:${process.env.LD_LIBRARY_PATH ?? ''}`,
  },
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
await page.goto('http://127.0.0.1:4181/');
await page.getByTestId('load-500').click();
await page.waitForSelector('tr[data-row-index="500"]');
await page.waitForTimeout(300);
await page.screenshot({ path: join(OUT, '01-overview.png') });

await page.locator('[data-filter="quarantine"]').click();
await page.waitForTimeout(200);
await page.screenshot({ path: join(OUT, '02-quarantine-filter.png') });

await page.locator('[data-filter="all"]').click();
await page.getByTestId('detail-open-31').click();
await page.waitForSelector('.drawer');
await page.waitForTimeout(200);
await page.screenshot({ path: join(OUT, '03-detail-drawer.png') });
await page.getByRole('button', { name: '关闭详情' }).click();

await page.getByTestId('open-spec').click();
await page.waitForSelector('.modal');
await page.waitForTimeout(200);
await page.screenshot({ path: join(OUT, '04-spec.png') });

await browser.close();
server.kill();
console.log('[shot] screenshots written to', OUT);
