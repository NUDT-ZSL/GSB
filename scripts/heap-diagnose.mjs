import { chromium } from 'playwright-core';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const outDir = join(root, 'artifacts/heap-diagnose');
mkdirSync(join(outDir, 'fontconfig'), { recursive: true });
const fontConfig = join(outDir, 'fontconfig/fonts.conf');
writeFileSync(fontConfig, `<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><dir>/home/liang/.local/share/fonts</dir><dir>/usr/share/fonts</dir><cachedir>${join(outDir, 'fontconfig/cache')}</cachedir></fontconfig>`, 'utf8');

const rounds = Number(process.env.ROUNDS || 20);
const withCheck = process.env.WITH_CHECK !== '0';
const baseUrl = process.env.BASE_URL || 'http://127.0.0.1:8158';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function heapStats(page, cdp, savePath = '') {
  await cdp.send('HeapProfiler.enable').catch(() => undefined);
  await cdp.send('HeapProfiler.collectGarbage').catch(() => undefined);
  await page.evaluate(async () => {
    if (globalThis.gc) globalThis.gc();
    await new Promise((resolve) => setTimeout(resolve, 80));
    if (globalThis.gc) globalThis.gc();
  });
  await cdp.send('HeapProfiler.collectGarbage').catch(() => undefined);
  const chunks = [];
  const onChunk = (event) => chunks.push(event.chunk);
  cdp.on('HeapProfiler.addHeapSnapshotChunk', onChunk);
  await cdp.send('HeapProfiler.takeHeapSnapshot', { reportProgress: false });
  cdp.off('HeapProfiler.addHeapSnapshotChunk', onChunk);
  await cdp.send('HeapProfiler.disable').catch(() => undefined);
  const snapshot = JSON.parse(chunks.join(''));
  if (savePath) writeFileSync(savePath, JSON.stringify(snapshot));
  const meta = snapshot.snapshot.meta;
  const stride = meta.node_fields.length;
  const typeIndex = meta.node_fields.indexOf('type');
  const nameIndex = meta.node_fields.indexOf('name');
  const nodeTypes = meta.node_types[0];
  const typeCounts = {};
  const nameCounts = new Map();
  for (let index = 0; index < snapshot.nodes.length; index += stride) {
    const type = nodeTypes[snapshot.nodes[index + typeIndex]];
    typeCounts[type] = (typeCounts[type] || 0) + 1;
    const name = snapshot.strings[snapshot.nodes[index + nameIndex]] || '';
    nameCounts.set(name, (nameCounts.get(name) || 0) + 1);
  }
  const topNames = [...nameCounts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 100);
  return { objectCount: snapshot.nodes.length / stride, typeCounts, topNames };
}

async function roundProbe(page) {
  return page.evaluate(() => {
    const blocks = [...document.querySelectorAll('[data-content-block]')].map((element) => ({
      id: element.dataset.contentBlock,
      textLength: (element.textContent || '').trim().length,
    }));
    const canvas = document.querySelector('[data-testid="media-canvas"]');
    const context = canvas.getContext('2d', { willReadFrequently: true });
    const data = context.getImageData(0, 0, canvas.width, canvas.height).data;
    let sum = 0;
    let count = 0;
    for (let i = 0; i < data.length; i += 4 * 37) {
      sum += (data[i] + data[i + 1] + data[i + 2]) / 3;
      count += 1;
    }
    return { blocks, mean: sum / count, residency: window.__GSB_BRIDGE__.snapshotResidency() };
  });
}

const browser = await chromium.launch({
  executablePath: '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  headless: true,
  env: {
    ...process.env,
    LD_LIBRARY_PATH: `/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu:${process.env.LD_LIBRARY_PATH || ''}`,
    FONTCONFIG_FILE: fontConfig,
  },
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--js-flags=--expose-gc', '--disable-background-timer-throttling'],
});
try {
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 400, downloadThroughput: 125000, uploadThroughput: 125000 });
  await page.goto(`${baseUrl}/standard/`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('[data-testid="enter-media"]');
  const checkpoints = (process.env.CHECKPOINTS || '5,10,20').split(',').map(Number).filter((round) => round <= rounds);
  const results = [];
  for (let round = 1; round <= rounds; round += 1) {
    await page.setViewportSize(round % 2 ? { width: 1920, height: 1080 } : { width: 1024, height: 768 });
    await page.evaluate((value) => window.__GSB_BRIDGE__.setRound(value), round);
    await page.evaluate(() => document.querySelector('[data-testid="enter-media"]').click());
    await page.waitForFunction((value) => window.__GSB_BRIDGE__?.ready?.round === value, round, { timeout: 8000 });
    await sleep(140);
    if (withCheck) await roundProbe(page);
    await page.evaluate(() => document.querySelector('[data-testid="exit-media"]').click());
    await page.waitForSelector('[data-testid="enter-media"]');
    await page.waitForFunction((value) => window.__GSB_BRIDGE__?.disposedRound === value, round, { timeout: 3000 });
    await sleep(100);
    if (checkpoints.includes(round)) {
      const savePath = process.env.SAVE_SNAPSHOT && round === Number(process.env.SAVE_AT_ROUND || rounds)
        ? join(outDir, `heap-round-${round}.json`)
        : '';
      const stats = await heapStats(page, cdp, savePath);
      results.push({ round, withCheck, ...stats });
      console.log('CHECKPOINT', round, stats.objectCount, JSON.stringify(stats.typeCounts));
      try {
        await cdp.send('DOM.enable');
        const detached = await cdp.send('DOM.getDetachedDOMNodes');
        console.log('DETACHED_NODES', JSON.stringify(detached).slice(0, 12000));
      } catch (error) {
        console.log('DETACHED_QUERY_ERROR', error.message);
      }
    }
  }
  writeFileSync(join(outDir, `heap-${Date.now()}.json`), JSON.stringify({ rounds, withCheck, results }, null, 2));
  writeFileSync(join(outDir, 'heap-latest.json'), JSON.stringify({ rounds, withCheck, results }, null, 2));
  console.log('HEAP_DIAG_DONE', join(outDir, 'heap-latest.json'));
  await context.close();
} finally {
  await browser.close();
}
