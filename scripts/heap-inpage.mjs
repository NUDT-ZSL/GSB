import { chromium } from 'playwright-core';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const outDir = join(root, 'artifacts/heap-diagnose');
mkdirSync(outDir, { recursive: true });
const rounds = Number(process.env.ROUNDS || 20);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function heapCount(page, cdp) {
  await cdp.send('HeapProfiler.enable');
  await cdp.send('HeapProfiler.collectGarbage').catch(() => undefined);
  await page.evaluate(async () => { if (globalThis.gc) globalThis.gc(); await new Promise((r) => setTimeout(r, 80)); if (globalThis.gc) globalThis.gc(); });
  const chunks = [];
  const onChunk = (event) => chunks.push(event.chunk);
  cdp.on('HeapProfiler.addHeapSnapshotChunk', onChunk);
  await cdp.send('HeapProfiler.takeHeapSnapshot', { reportProgress: false });
  cdp.off('HeapProfiler.addHeapSnapshotChunk', onChunk);
  await cdp.send('HeapProfiler.disable');
  const snapshot = JSON.parse(chunks.join(''));
  const stride = snapshot.snapshot.meta.node_fields.length;
  const typeIndex = snapshot.snapshot.meta.node_fields.indexOf('type');
  const nameIndex = snapshot.snapshot.meta.node_fields.indexOf('name');
  const types = snapshot.snapshot.meta.node_types[0];
  const typeCounts = {};
  const nameCounts = new Map();
  for (let i = 0; i < snapshot.nodes.length; i += stride) {
    const type = types[snapshot.nodes[i + typeIndex]];
    typeCounts[type] = (typeCounts[type] || 0) + 1;
    const name = snapshot.strings[snapshot.nodes[i + nameIndex]] || '';
    nameCounts.set(name, (nameCounts.get(name) || 0) + 1);
  }
  return { count: snapshot.nodes.length / stride, typeCounts, topNames: [...nameCounts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 60) };
}

const browser = await chromium.launch({
  executablePath: '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  headless: true,
  env: { ...process.env, LD_LIBRARY_PATH: `/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu:${process.env.LD_LIBRARY_PATH || ''}` },
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--js-flags=--expose-gc'],
});
try {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  const cdp = await page.context().newCDPSession(page);
  await page.goto('http://127.0.0.1:8158/standard/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('[data-testid="enter-media"]');
  const before = await heapCount(page, cdp);
  await page.evaluate(async (total) => {
    const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    for (let round = 1; round <= total; round += 1) {
      window.__GSB_BRIDGE__.setRound(round);
      document.querySelector('[data-testid="enter-media"]').click();
      while (!window.__GSB_BRIDGE__.ready || window.__GSB_BRIDGE__.ready.round !== round) await wait(10);
      await wait(120);
      document.querySelector('[data-testid="exit-media"]').click();
      while (window.__GSB_BRIDGE__.disposedRound !== round) await wait(10);
      await wait(100);
    }
  }, rounds);
  await sleep(500);
  const after = await heapCount(page, cdp);
  const result = { driver: 'inpage', rounds, before, after };
  writeFileSync(join(outDir, 'heap-inpage-latest.json'), JSON.stringify(result, null, 2));
  console.log('BEFORE', before.count, JSON.stringify(before.typeCounts));
  console.log('AFTER', after.count, JSON.stringify(after.typeCounts));
  console.log('TOP_AFTER', after.topNames.slice(0, 35).map(([name, count]) => `${count}:${name.slice(0, 80)}`).join('\n'));
} finally {
  await browser.close();
}
