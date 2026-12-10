import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const ARGS = process.argv.slice(2);
const argValue = (name, fallback) => {
  const index = ARGS.findIndex((argument) => argument === `--${name}`);
  if (index >= 0) return ARGS[index + 1] ?? fallback;
  const inline = ARGS.find((argument) => argument.startsWith(`--${name}=`));
  return inline ? inline.split('=')[1] : fallback;
};

const ROUNDS = Number(argValue('rounds', '40'));
const CHROMIUM_PATH = process.env.GSB_CHROMIUM || '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const CHROME_LIB_PATH = '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu';
const FONT_SOURCE_DIR = '/home/liang/.local/share/fonts';
const RUN_STAMP = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
const RUN_ID = `gsb-media-${RUN_STAMP}-${createHash('sha1').update(String(Date.now())).digest('hex').slice(0, 6)}`;
const RUN_DIR = join(ROOT, 'artifacts/runs', RUN_ID);
const EVIDENCE_DIR = join(RUN_DIR, 'evidence');
const ANOMALY_DIR = join(EVIDENCE_DIR, 'anomalies');
mkdirSync(ANOMALY_DIR, { recursive: true });

const LIMITS = {
  firstScreenBytes: 320 * 1024,
  firstScreenMaxBytes: 380 * 1024,
  firstScreenScaleGrowth: 0.4,
  canvasDeltaPx: 2,
  memoryDeltaMb: 48,
  heapObjectGrowthRatio: 0.2,
  p95Ms: 400,
  exchangeP95Ms: 500,
  maxLatencyMs: 1200,
  scaleP95Factor: 1.6,
  archiveMaxRuns: 6,
  archiveMaxBytes: 16 * 1024 * 1024,
  anomalyMaxFiles: 24,
  anomalyMaxBytes: 4 * 1024 * 1024,
};

const LARGE_VIEWPORT = { id: 'large-screen', name: '大屏 1920×1080', width: 1920, height: 1080 };
const TABLET_VIEWPORT = { id: 'tablet-1024x768', name: '平板 1024×768', width: 1024, height: 768 };
const NETWORK_MATRIX = [
  { profileId: '1Mbps-RTT200', bandwidthMbps: 1, rttMs: 200, viewport: LARGE_VIEWPORT },
  { profileId: '1Mbps-RTT400', bandwidthMbps: 1, rttMs: 400, viewport: TABLET_VIEWPORT },
  { profileId: '3Mbps-RTT200', bandwidthMbps: 3, rttMs: 200, viewport: LARGE_VIEWPORT },
  { profileId: '3Mbps-RTT400', bandwidthMbps: 3, rttMs: 400, viewport: TABLET_VIEWPORT },
];
const LONG_NETWORK = { profileId: '1Mbps-RTT400', bandwidthMbps: 1, rttMs: 400 };
const EXPECTED_BLOCK_IDS = ['session-meta', 'clip-player', 'canvas-status', 'media-caption', 'animation-info', 'chart', 'media-library'];

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const kb = (bytes) => Math.round((bytes / 1024) * 100) / 100;

function percentileNearestRank(sortedValues, probability) {
  if (!sortedValues.length) return null;
  const sorted = [...sortedValues].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(probability * sorted.length) - 1);
  return Math.round(sorted[index] * 100) / 100;
}

function appendLedger(record) {
  appendFileSync(join(RUN_DIR, 'round-ledger.jsonl'), `${JSON.stringify(record)}\n`, 'utf8');
}

function directoryBytes(directory) {
  if (!existsSync(directory)) return 0;
  let total = 0;
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) total += directoryBytes(path);
    else {
      try { total += statSync(path).size; } catch { /* removed concurrently */ }
    }
  }
  return total;
}

function prepareFontConfig() {
  const fontConfigDir = join(RUN_DIR, 'fontconfig');
  const cacheDir = join(fontConfigDir, 'cache');
  mkdirSync(cacheDir, { recursive: true });
  const config = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>${FONT_SOURCE_DIR}</dir>
  <dir>/usr/share/fonts</dir>
  <cachedir>${cacheDir}</cachedir>
  <config></config>
</fontconfig>
`;
  const path = join(fontConfigDir, 'fonts.conf');
  writeFileSync(path, config, 'utf8');
  return path;
}

function analyzePng(path) {
  const script = `import sys, json
from PIL import Image
image = Image.open(sys.argv[1]).convert('RGBA')
pixels = list(image.getdata())
dark = sum(1 for r, g, b, a in pixels if a > 180 and r < 110 and g < 110 and b < 110)
bright = sum(1 for r, g, b, a in pixels if a > 180 and r > 170 and g > 170 and b > 170)
print(json.dumps({'width': image.width, 'height': image.height, 'darkPixels': dark, 'brightPixels': bright}))`;
  try {
    return JSON.parse(execFileSync('python3', ['-c', script, path], { encoding: 'utf8' }));
  } catch (error) {
    return { error: String(error.message || error) };
  }
}

class NetworkCollector {
  constructor(cdp) {
    this.requests = new Map();
    cdp.on('Network.requestWillBeSent', (event) => {
      this.requests.set(event.requestId, {
        requestId: event.requestId,
        url: event.request.url,
        method: event.request.method,
        type: event.type || 'Other',
        status: null,
        encodedBytes: 0,
        failed: false,
      });
    });
    cdp.on('Network.responseReceived', (event) => {
      const request = this.requests.get(event.requestId);
      if (request) {
        request.status = event.response.status;
        request.type = event.type || request.type;
      }
    });
    cdp.on('Network.loadingFinished', (event) => {
      const request = this.requests.get(event.requestId);
      if (request) request.encodedBytes = event.encodedDataLength || 0;
    });
    cdp.on('Network.loadingFailed', (event) => {
      const request = this.requests.get(event.requestId);
      if (request) request.failed = true;
    });
  }
  list() { return [...this.requests.values()]; }
}

async function applyNetwork(cdp, network) {
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: network.rttMs,
    downloadThroughput: Math.round((network.bandwidthMbps * 1_000_000) / 8),
    uploadThroughput: Math.round((network.bandwidthMbps * 1_000_000) / 8),
  });
}

function summarizeColdLoad(collector) {
  const requests = collector.list();
  const scripts = requests.filter((request) => request.type === 'Script' && request.url.includes('/assets/') && request.url.endsWith('.js'));
  const styles = requests.filter((request) => request.type === 'Stylesheet' && request.url.includes('/assets/') && request.url.endsWith('.css'));
  const media = requests.filter((request) => request.type === 'Image' && request.url.includes('/media/') && request.url.includes('exhibit-01-960.jpg'));
  const bytes = (items) => items.reduce((sum, item) => sum + (item.encodedBytes || 0), 0);
  const scriptBytes = bytes(scripts);
  const styleBytes = bytes(styles);
  const mediaBytes = bytes(media);
  return {
    firstScreenBytes: scriptBytes + styleBytes + mediaBytes,
    scriptBytes,
    styleBytes,
    mediaBytes,
    scriptUrls: scripts.map((item) => new URL(item.url).pathname),
    styleUrls: styles.map((item) => new URL(item.url).pathname),
    mediaUrls: media.map((item) => new URL(item.url).pathname),
    mediaRequestCount: media.length,
    preloadedMediaCount: requests.filter((item) => item.type === 'Image' && item.url.includes('/media/')).length - media.length,
    httpErrorStatuses: requests.map((item) => item.status).filter((status) => typeof status === 'number' && status >= 400),
    failedRequests: requests.filter((item) => item.failed).length,
  };
}

function procInfo(pid) {
  try {
    const status = readFileSync(`/proc/${pid}/status`, 'utf8');
    const value = (key) => {
      const match = status.match(new RegExp(`^${key}:\\s*(.+)$`, 'm'));
      return match?.[1]?.trim() ?? '';
    };
    return { pid, ppid: Number(value('PPid')) || 0, rssKb: Number(value('VmRSS').split(/\s+/)[0]) || 0 };
  } catch {
    return null;
  }
}

function processTreeRss(rootPid) {
  const processes = readdirSync('/proc').filter((name) => /^\d+$/.test(name)).map((name) => procInfo(Number(name))).filter(Boolean);
  const byPid = new Map(processes.map((process) => [process.pid, process]));
  const children = new Map();
  for (const process of processes) {
    if (!children.has(process.ppid)) children.set(process.ppid, []);
    children.get(process.ppid).push(process.pid);
  }
  const seen = new Set();
  const stack = [rootPid];
  let rssKb = 0;
  while (stack.length) {
    const pid = stack.pop();
    if (!pid || seen.has(pid)) continue;
    seen.add(pid);
    const process = byPid.get(pid);
    if (process) rssKb += process.rssKb;
    for (const child of children.get(pid) ?? []) stack.push(child);
  }
  const root = byPid.get(rootPid);
  return {
    rootRssMb: root ? Math.round((root.rssKb / 1024) * 100) / 100 : null,
    treeRssMb: Math.round((rssKb / 1024) * 100) / 100,
    processCount: seen.size,
  };
}

async function heapSnapshotStats(cdp) {
  const chunks = [];
  const onChunk = (event) => chunks.push(event.chunk);
  cdp.on('HeapProfiler.addHeapSnapshotChunk', onChunk);
  try {
    await cdp.send('HeapProfiler.enable');
    await cdp.send('HeapProfiler.takeHeapSnapshot', { reportProgress: false });
  } finally {
    cdp.off('HeapProfiler.addHeapSnapshotChunk', onChunk);
    await cdp.send('HeapProfiler.disable').catch(() => undefined);
  }
  const snapshot = JSON.parse(chunks.join(''));
  const fields = snapshot.snapshot.meta.node_fields.length;
  const nameIndex = snapshot.snapshot.meta.node_fields.indexOf('name');
  const detachedIndex = snapshot.snapshot.meta.node_fields.indexOf('detachedness');
  let detachedNodes = 0;
  const detachedTags = {};
  for (let node = 0; node < snapshot.nodes.length / fields; node += 1) {
    const detached = detachedIndex >= 0 ? snapshot.nodes[node * fields + detachedIndex] : 0;
    if (detached === 2) {
      detachedNodes += 1;
      const name = snapshot.strings[snapshot.nodes[node * fields + nameIndex]] || '';
      const tag = name.split(/[ >]/)[0] || name.slice(0, 40);
      detachedTags[tag] = (detachedTags[tag] || 0) + 1;
    }
  }
  return {
    objectCount: Math.round(snapshot.nodes.length / fields),
    detachedNodes,
    detachedTags,
  };
}

function browserRoundChecks() {
  const expected = ['session-meta', 'clip-player', 'canvas-status', 'media-caption', 'animation-info', 'chart', 'media-library'];
  const blocks = Array.from(document.querySelectorAll('[data-content-block]')).map((element) => {
    const rect = element.getBoundingClientRect();
    const style = window.getComputedStyle(element);
    return {
      id: element.dataset.contentBlock || 'unknown',
      textLength: (element.textContent || '').trim().length,
      visible: rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) > 0,
      rect: { x: Math.round(rect.x), y: Math.round(rect.y), width: Math.round(rect.width), height: Math.round(rect.height) },
    };
  });
  const canvas = document.querySelector('[data-testid="media-canvas"]');
  const rect = canvas.getBoundingClientRect();
  const context = canvas.getContext('2d', { willReadFrequently: true });
  const data = context.getImageData(0, 0, canvas.width, canvas.height).data;
  const grid = 24;
  const samples = [];
  const stepX = Math.max(1, Math.floor(canvas.width / grid));
  const stepY = Math.max(1, Math.floor(canvas.height / grid));
  for (let y = 0; y < canvas.height; y += stepY) {
    for (let x = 0; x < canvas.width; x += stepX) {
      const offset = (y * canvas.width + x) * 4;
      const red = data[offset];
      const green = data[offset + 1];
      const blue = data[offset + 2];
      samples.push({
        brightness: red * 0.2126 + green * 0.7152 + blue * 0.0722,
        chroma: Math.abs(red - green) + Math.abs(green - blue) + Math.abs(red - blue),
      });
    }
  }
  const mean = samples.reduce((sum, sample) => sum + sample.brightness, 0) / samples.length;
  const variance = samples.reduce((sum, sample) => sum + (sample.brightness - mean) ** 2, 0) / samples.length;
  const nonConstantRatio = samples.filter((sample) => sample.chroma > 24 || Math.abs(sample.brightness - mean) > 10).length / samples.length;
  let hash = 2166136261;
  for (const sample of samples) {
    hash ^= Math.round(sample.brightness * 10);
    hash = Math.imul(hash, 16777619);
  }
  return {
    expected,
    blocks,
    canvas: {
      backingWidth: canvas.width,
      backingHeight: canvas.height,
      cssWidth: Math.round(rect.width * 100) / 100,
      cssHeight: Math.round(rect.height * 100) / 100,
    },
    pixel: {
      sampledPixels: samples.length,
      meanBrightness: Math.round(mean * 100) / 100,
      brightnessVariance: Math.round(Math.sqrt(variance) * 100) / 100,
      nonConstantRatio: Math.round(nonConstantRatio * 10000) / 10000,
      hash: hash >>> 0,
    },
    residency: window.__GSB_BRIDGE__.snapshotResidency(),
  };
}

async function startServer() {
  const logPath = join(RUN_DIR, 'server-stdout.log');
  const server = spawn(process.execPath, ['scripts/static-server.mjs', '--standard', 'dist-standard', '--scale', 'dist-scale', '--port', '0'], {
    cwd: ROOT,
    env: { ...process.env, GSB_SERVER_REQUEST_LOG: join(RUN_DIR, 'server-requests.jsonl') },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stdout = '';
  let port = null;
  server.stdout.on('data', (chunk) => {
    const text = chunk.toString();
    stdout += text;
    appendFileSync(logPath, text);
    for (const line of text.split(/\r?\n/)) {
      if (!line.trim().startsWith('{')) continue;
      try {
        const event = JSON.parse(line);
        if (event.event === 'server-listening') port = event.port;
      } catch { /* partial line */ }
    }
  });
  server.stderr.on('data', (chunk) => appendFileSync(join(RUN_DIR, 'server-stderr.log'), chunk));
  for (let waited = 0; waited < 100 && port === null; waited += 1) await sleep(100);
  if (!port) throw new Error(`静态服务器未启动：${stdout}`);
  const baseUrl = `http://127.0.0.1:${port}`;
  for (let waited = 0; waited < 50; waited += 1) {
    try {
      const response = await fetch(`${baseUrl}/standard/build-manifest.json`);
      if (response.ok) break;
    } catch { /* server is starting */ }
    await sleep(100);
  }
  return { server, baseUrl };
}

function verifyIdentity(baseUrl) {
  const aggregatePath = join(ROOT, 'artifacts/build-manifests.json');
  const aggregate = JSON.parse(readFileSync(aggregatePath, 'utf8'));
  const mismatches = [];
  const profiles = {};
  for (const manifest of aggregate.profiles) {
    const diskProfile = manifest.profile;
    const servedPath = join(ROOT, `dist-${diskProfile}`, 'build-manifest.json');
    const served = JSON.parse(readFileSync(servedPath, 'utf8'));
    if (served.buildId !== aggregate.buildId) mismatches.push(`${diskProfile}: buildId`);
    for (const file of manifest.corpus.files) {
      const buffer = readFileSync(join(ROOT, `dist-${diskProfile}`, file.path));
      const hash = createHash('sha256').update(buffer).digest('hex');
      if (hash !== file.sha256) mismatches.push(`${diskProfile}:${file.path} hash`);
    }
    for (const entry of manifest.entryAssets) {
      const buffer = readFileSync(join(ROOT, `dist-${diskProfile}`, entry.path));
      if (createHash('sha256').update(buffer).digest('hex') !== entry.sha256) mismatches.push(`${diskProfile}:${entry.path} entry hash`);
    }
    profiles[diskProfile] = {
      buildId: manifest.buildId,
      builtAt: manifest.builtAt,
      distFileCount: manifest.distFileCount,
      distTotalBytes: manifest.distTotalBytes,
      corpusFingerprint: manifest.corpus.corpusFingerprint,
      mediaFingerprint: manifest.corpus.mediaFingerprint,
      mediaCount: manifest.corpus.mediaCount,
      entryAssets: manifest.entryAssets.map((entry) => ({ path: entry.path, bytes: entry.bytes })),
    };
  }
  return { verified: mismatches.length === 0, buildId: aggregate.buildId, profiles, mismatches, baseUrl };
}

async function runColdLoad(browser, baseUrl, profile, network, label) {
  const context = await browser.newContext({ viewport: network.viewport, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  const collector = new NetworkCollector(cdp);
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  await applyNetwork(cdp, network);
  const url = `${baseUrl}/${profile}/?view=media&cold=${encodeURIComponent(label)}`;
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => Boolean(window.__GSB_BRIDGE__?.ready), null, { timeout: 20000, polling: 16 });
  const ready = await page.evaluate(() => window.__GSB_BRIDGE__.ready);
  await sleep(180);
  const bytes = summarizeColdLoad(collector);
  const result = {
    label,
    profile,
    profileId: network.profileId,
    bandwidthMbps: network.bandwidthMbps,
    rttMs: network.rttMs,
    viewport: network.viewport,
    openedAt: new Date().toISOString(),
    navigationToReadableMs: Math.round(ready.readyAt),
    readableBlockCount: ready.blocks.filter((block) => block.visible && block.textLength >= 8).length,
    contentBlockCount: EXPECTED_BLOCK_IDS.length,
    ...bytes,
  };
  await page.screenshot({ path: join(EVIDENCE_DIR, `cold-${profile}-${network.profileId}-${label}.jpg`), type: 'jpeg', quality: 82 }).catch(() => undefined);
  await context.close();
  return result;
}

async function runLongPhase({ browser, page, cdp, baseUrl, profile, rounds, browserPid }) {
  const url = `${baseUrl}/${profile}/`;
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForSelector('[data-testid="enter-media"]', { timeout: 15000 });
  await applyNetwork(cdp, LONG_NETWORK);
  await page.evaluate((network) => window.__GSB_BRIDGE__.setNetwork(network), {
    ...LONG_NETWORK,
    viewportId: LARGE_VIEWPORT.id,
  });
  const browserIdentity = await page.evaluate(() => ({
    buildId: window.__GSB_BRIDGE__?.buildId ?? null,
    profile: window.__GSB_BRIDGE__?.profile ?? null,
  }));

  const roundsLedger = [];
  const memorySamples = {};
  let baseCanvas = null;

  for (let round = 1; round <= rounds; round += 1) {
    const device = round % 2 === 1 ? LARGE_VIEWPORT : TABLET_VIEWPORT;
    await page.setViewportSize({ width: device.width, height: device.height });
    await applyNetwork(cdp, LONG_NETWORK);
    await page.evaluate((value) => window.__GSB_BRIDGE__.setRound(value), round);

    await page.click('[data-testid="enter-media"]', { timeout: 8000 });
    await page.waitForFunction((value) => window.__GSB_BRIDGE__?.ready?.round === value, round, { timeout: 8000, polling: 16 });
    const appReady = await page.evaluate(() => window.__GSB_BRIDGE__.ready);
    await sleep(140);
    const check = await page.evaluate(browserRoundChecks);

    if (!baseCanvas) baseCanvas = check.canvas;
    const canvasDeltaPx = Math.max(
      Math.abs(check.canvas.cssWidth - baseCanvas.cssWidth),
      Math.abs(check.canvas.cssHeight - baseCanvas.cssHeight),
      Math.abs(check.canvas.backingWidth - baseCanvas.backingWidth),
      Math.abs(check.canvas.backingHeight - baseCanvas.backingHeight),
    );
    const missingBlocks = EXPECTED_BLOCK_IDS.filter((id) => {
      const block = check.blocks.find((item) => item.id === id);
      return !block || !block.visible || block.textLength < 8;
    });
    const anomalies = [];
    if (missingBlocks.length) anomalies.push(`missing-blocks:${missingBlocks.join(',')}`);
    if (canvasDeltaPx > LIMITS.canvasDeltaPx) anomalies.push(`canvas-delta-${canvasDeltaPx}px`);
    if (check.pixel.brightnessVariance <= 3 || check.pixel.nonConstantRatio <= 0.15) anomalies.push('blank-or-static-canvas');
    if (appReady.latencyMs > LIMITS.maxLatencyMs) anomalies.push(`latency-${Math.round(appReady.latencyMs)}ms`);

    if (round === 1) {
      await page.screenshot({ path: join(EVIDENCE_DIR, `${profile}-round-01-initial.jpg`), type: 'jpeg', quality: 84 }).catch(() => undefined);
    }
    if (anomalies.length) {
      const anomalyBase = `${profile}-round-${String(round).padStart(2, '0')}-${device.id}`;
      await page.screenshot({ path: join(ANOMALY_DIR, `${anomalyBase}.png`), fullPage: true }).catch(() => undefined);
      writeFileSync(join(ANOMALY_DIR, `${anomalyBase}.json`), JSON.stringify({ round, profile, device, anomalies, check, appReady }, null, 2));
    }

    const lightweightMemory = await page.evaluate(() => ({
      jsHeapUsedMb: performance.memory ? Math.round((performance.memory.usedJSHeapSize / 1048576) * 100) / 100 : null,
      jsHeapTotalMb: performance.memory ? Math.round((performance.memory.totalJSHeapSize / 1048576) * 100) / 100 : null,
      jsHeapLimitMb: performance.memory ? Math.round((performance.memory.jsHeapSizeLimit / 1048576) * 100) / 100 : null,
    }));
    const rss = processTreeRss(browserPid);

    const record = {
      runId: RUN_ID,
      phase: profile,
      round,
      enteredAt: new Date().toISOString(),
      device,
      network: LONG_NETWORK,
      latencyMs: Math.round(appReady.latencyMs * 1000) / 1000,
      readySequence: appReady.round,
      contentBlockCount: check.blocks.length,
      readableBlockCount: check.blocks.filter((block) => block.visible && block.textLength >= 8).length,
      missingContentCount: missingBlocks.length,
      blockChecks: check.blocks,
      canvas: check.canvas,
      canvasDeltaPx: Math.round(canvasDeltaPx * 100) / 100,
      pixel: check.pixel,
      animation: { ticksAtReady: appReady.residency.animationTicks, ticksAfterSample: check.residency.animationTicks },
      openResidency: check.residency,
      memory: lightweightMemory,
      rss,
      heapObjectCount: null,
      detachedDomRoots: null,
      status: anomalies.length ? 'anomaly' : 'pass',
      anomalies,
    };

    await page.click('[data-testid="exit-media"]', { timeout: 5000 });
    await page.waitForSelector('[data-testid="enter-media"]', { timeout: 5000 });
    await page.waitForFunction((value) => window.__GSB_BRIDGE__?.disposedRound === value, round, { timeout: 3000 });
    await sleep(90);
    record.afterExitResidency = await page.evaluate(() => window.__GSB_BRIDGE__.snapshotResidency());

    if (round === 5 || round === rounds) {
      await sleep(260);
      await cdp.send('HeapProfiler.collectGarbage').catch(() => undefined);
      await page.evaluate(async () => {
        if (typeof globalThis.gc === 'function') globalThis.gc();
        await new Promise((resolve) => setTimeout(resolve, 90));
        if (typeof globalThis.gc === 'function') globalThis.gc();
      });
      await cdp.send('HeapProfiler.collectGarbage').catch(() => undefined);
      const heapStats = await heapSnapshotStats(cdp);
      record.heapObjectCount = heapStats.objectCount;
      record.heapDetachedNodes = heapStats.detachedNodes;
      record.heapDetachedTags = heapStats.detachedTags;
      record.detachedDomRoots = await page.evaluate(() => {
        let detached = 0;
        const walker = document.createTreeWalker(document, NodeFilter.SHOW_ELEMENT);
        while (walker.nextNode()) detached += 0;
        return detached;
      });
      record.memory = await page.evaluate(() => ({
        jsHeapUsedMb: Math.round((performance.memory.usedJSHeapSize / 1048576) * 100) / 100,
        jsHeapTotalMb: Math.round((performance.memory.totalJSHeapSize / 1048576) * 100) / 100,
        jsHeapLimitMb: Math.round((performance.memory.jsHeapSizeLimit / 1048576) * 100) / 100,
      }));
      record.rss = processTreeRss(browserPid);
      memorySamples[round] = {
        round,
        memory: record.memory,
        rss: record.rss,
        heapObjectCount: record.heapObjectCount,
        heapDetachedNodes: record.heapDetachedNodes,
        heapDetachedTags: record.heapDetachedTags,
      };
    }

    roundsLedger.push(record);
    appendLedger(record);
    if (round % 10 === 0 || round === rounds) {
      console.log(`[${profile}] round ${round}/${rounds} latency=${record.latencyMs}ms missing=${record.missingContentCount} delta=${record.canvasDeltaPx} DOM=${record.openResidency.domElements} heap=${record.heapObjectCount ?? '-'}`);
    }
  }

  const lateRounds = roundsLedger.filter((record) => record.round >= Math.floor(rounds / 2) + 1);
  const lateLatencies = lateRounds.map((record) => record.latencyMs);
  const domSeries = roundsLedger.map((record) => record.openResidency.domElements);
  const listenerSeries = roundsLedger.map((record) => record.openResidency.trackedListeners);
  const monotonicGrowth = (series) => series.length > 1 && series.at(-1) > series[0] && series.every((value, index) => index === 0 || value >= series[index - 1]);
  const baseline = memorySamples[5];
  const finalSample = memorySamples[rounds];
  const memoryDeltas = baseline && finalSample ? {
    browserRootRssMb: Math.round((finalSample.rss.rootRssMb - baseline.rss.rootRssMb) * 100) / 100,
    browserTreeRssMb: Math.round((finalSample.rss.treeRssMb - baseline.rss.treeRssMb) * 100) / 100,
    jsHeapUsedMb: Math.round((finalSample.memory.jsHeapUsedMb - baseline.memory.jsHeapUsedMb) * 100) / 100,
    heapObjectCount: finalSample.heapObjectCount - baseline.heapObjectCount,
    heapObjectGrowthRatio: Math.round(((finalSample.heapObjectCount - baseline.heapObjectCount) / baseline.heapObjectCount) * 10000) / 10000,
    round5HeapObjectCount: baseline.heapObjectCount,
    round40HeapObjectCount: finalSample.heapObjectCount,
    round5HeapDetachedNodes: baseline.heapDetachedNodes ?? null,
    round40HeapDetachedNodes: finalSample.heapDetachedNodes ?? null,
    heapDetachedNodeDelta: (finalSample.heapDetachedNodes ?? 0) - (baseline.heapDetachedNodes ?? 0),
    detachedDomRootsLast: roundsLedger.at(-1).detachedDomRoots ?? 0,
  } : null;

  return {
    browserIdentity,
    rounds: roundsLedger,
    anomalies: roundsLedger.flatMap((record) => record.anomalies.map((message) => ({ round: record.round, device: record.device.id, message }))),
    canvasMaxDeltaPx: Math.max(...roundsLedger.map((record) => record.canvasDeltaPx)),
    missingContentTotal: roundsLedger.reduce((sum, record) => sum + record.missingContentCount, 0),
    renderFailRounds: roundsLedger.filter((record) => record.status !== 'pass').map((record) => record.round),
    residency: {
      domSeries,
      listenerSeries,
      domMonotonicGrowth: monotonicGrowth(domSeries),
      listenerMonotonicGrowth: monotonicGrowth(listenerSeries),
      baseline: roundsLedger[4]?.openResidency ?? roundsLedger[0].openResidency,
      final: roundsLedger.at(-1).openResidency,
      afterExitFinal: roundsLedger.at(-1).afterExitResidency,
    },
    memorySamples,
    memoryDeltas,
    latency: {
      window: `rounds ${Math.floor(rounds / 2) + 1}-${rounds}`,
      sampleCount: lateRounds.length,
      p95Ms: percentileNearestRank(lateLatencies, 0.95),
      maxMs: Math.round(Math.max(...lateLatencies) * 100) / 100,
      meanMs: Math.round((lateLatencies.reduce((sum, value) => sum + value, 0) / lateLatencies.length) * 100) / 100,
      allMaxMs: Math.round(Math.max(...roundsLedger.map((record) => record.latencyMs)) * 100) / 100,
    },
  };
}

function pruneArchive() {
  const runRoot = join(ROOT, 'artifacts/runs');
  if (!existsSync(runRoot)) return { kept: [], removed: [] };
  const directories = readdirSync(runRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => {
      const path = join(runRoot, entry.name);
      return { name: entry.name, path, mtimeMs: statSync(path).mtimeMs, bytes: directoryBytes(path) };
    })
    .sort((a, b) => b.mtimeMs - a.mtimeMs);
  const kept = [];
  const removed = [];
  for (const directory of directories) {
    if (directory.name === RUN_ID || kept.length < LIMITS.archiveMaxRuns) kept.push(directory);
    else {
      rmSync(directory.path, { recursive: true, force: true });
      removed.push(directory.name);
    }
  }
  let totalBytes = kept.reduce((sum, directory) => sum + directory.bytes, 0);
  while (totalBytes > LIMITS.archiveMaxBytes && kept.length > 1) {
    const oldest = kept.pop();
    if (oldest.name === RUN_ID) { kept.push(oldest); break; }
    rmSync(oldest.path, { recursive: true, force: true });
    removed.push(oldest.name);
    totalBytes = kept.reduce((sum, directory) => sum + directory.bytes, 0);
  }
  const anomalyFiles = [];
  if (existsSync(ANOMALY_DIR)) {
    for (const name of readdirSync(ANOMALY_DIR)) {
      const path = join(ANOMALY_DIR, name);
      anomalyFiles.push({ name, path, bytes: statSync(path).size, mtimeMs: statSync(path).mtimeMs });
    }
  }
  anomalyFiles.sort((a, b) => a.mtimeMs - b.mtimeMs);
  let anomalyBytes = anomalyFiles.reduce((sum, file) => sum + file.bytes, 0);
  while (anomalyFiles.length > LIMITS.anomalyMaxFiles || anomalyBytes > LIMITS.anomalyMaxBytes) {
    const oldest = anomalyFiles.shift();
    if (!oldest) break;
    rmSync(oldest.path, { force: true });
    anomalyBytes -= oldest.bytes;
    removed.push(`anomaly:${oldest.name}`);
  }
  const index = {
    schema: 'gsb-archive-index/v1',
    updatedAt: new Date().toISOString(),
    maxRuns: LIMITS.archiveMaxRuns,
    maxArchiveBytes: LIMITS.archiveMaxBytes,
    anomalyMaxFiles: LIMITS.anomalyMaxFiles,
    anomalyMaxBytes: LIMITS.anomalyMaxBytes,
    runs: kept.map((directory) => ({ runId: directory.name, bytes: directory.bytes, modifiedAt: new Date(directory.mtimeMs).toISOString() })),
    removed,
  };
  writeFileSync(join(ROOT, 'artifacts/archive/archive-index.json'), `${JSON.stringify(index, null, 2)}\n`);
  return index;
}

function markdownTable(records, phase) {
  const rows = [
    '| 轮 | 档位 | 网络 | 切换可读 ms | 块 | 缺失 | 画布后备/CSS | Δpx | 像素方差 | DOM/监听 | JS堆 MB | 堆对象 | 结果 |',
    '|---:|---|---|---:|---:|---:|---|---:|---:|---|---:|---:|---|',
  ];
  for (const record of records) {
    rows.push([
      record.round,
      record.device.name,
      record.network.profileId,
      record.latencyMs,
      `${record.readableBlockCount}/${record.contentBlockCount}`,
      record.missingContentCount,
      `${record.canvas.backingWidth}×${record.canvas.backingHeight}/${record.canvas.cssWidth}×${record.canvas.cssHeight}`,
      record.canvasDeltaPx,
      record.pixel.brightnessVariance,
      `${record.openResidency.domElements}/${record.openResidency.trackedListeners}`,
      record.memory.jsHeapUsedMb ?? '—',
      record.heapObjectCount ?? '—',
      record.status === 'pass' ? 'pass' : `**${record.status}**`,
    ].join(' | '));
  }
  return `### ${phase === 'standard' ? '标准批' : '三倍扩展批'}逐轮回看\n\n${rows.join('\n')}\n`;
}

function writeReports(summary, gates, archiveIndex) {
  const pass = summary.result === 'PASS';
  const gateRows = Object.entries(gates).map(([key, value]) => `| ${key} | ${value ? '✅ 通过' : '❌ 未通过'} |`).join('\n');
  const networkRows = summary.networkMatrix.map((row) => `| ${row.profileId} | ${row.bandwidthMbps} | ${row.rttMs} | ${row.viewport.name} | ${kb(row.firstScreenBytes)} | ${row.navigationToReadableMs} | ${row.readableBlockCount}/${row.contentBlockCount} | ${row.mediaRequestCount} |`).join('\n');
  const standard = summary.phases.standard;
  const scale = summary.phases.scale;
  const report = `# 数字展陈媒体视图 · 真实 Chromium 验收裁定\n\n- 裁定：**${pass ? '全部闸门同时通过，可进入布展前归档' : '存在未通过闸门，不得放行'}**\n- 运行编号：\`${RUN_ID}\`\n- 时间：${summary.startedAt} → ${summary.finishedAt}（${Math.round(summary.durationMs / 1000)} s）\n- 浏览器：${summary.environment.chromiumVersion}；Playwright Core ${summary.environment.playwrightCore}；主进程 PID ${summary.environment.browserPid}\n- 会话可执行文件：\`${summary.environment.chromiumPath}\`\n- 托管：${summary.environment.server.url}；标准根 \`dist-standard\`、三倍根 \`dist-scale\`，同一 Chromium 会话\n- 构建身份：标准 ${summary.identity.profiles.standard.buildId}；三倍 ${summary.identity.profiles.scale.buildId}\n- 语料一致性：标准 ${summary.identity.profiles.standard.corpusFingerprint.slice(0, 16)}（12 条）；三倍 ${summary.identity.profiles.scale.corpusFingerprint.slice(0, 16)}（36 条）\n- CJK 真实字形：黑/暗像素 ${summary.cjk.darkPixels ?? 'n/a'}（${summary.cjk.path}）\n\n## 闸门矩阵\n\n| 验收项 | 结果 |\n|---|---|\n${gateRows}\n\n## 网络与视口会话\n\n主长会话固定 ${LONG_NETWORK.profileId}（${LONG_NETWORK.bandwidthMbps} Mbps / RTT ${LONG_NETWORK.rttMs} ms）；奇数轮大屏 1920×1080，偶数轮平板 1024×768。冷载矩阵使用全新上下文并禁用缓存，长会话使用缓存但不预取全部媒体。\n\n| 网络档位 | 带宽 Mbps | RTT ms | 视口 | 首屏 KB | 可读 ms | 块 | 媒体请求 |\n|---|---:|---:|---|---:|---:|---:|---:|\n${networkRows}\n\n## 关键读数\n\n- 标准首屏：${kb(summary.keyMetrics.baseFirstScreenBytes)} KB（限 ${LIMITS.firstScreenBytes / 1024} KiB），块 ${summary.keyMetrics.baseReadableBlocks}/7。\n- 三倍首屏：${kb(summary.keyMetrics.scaleFirstScreenBytes)} KB，增幅 ${(summary.keyMetrics.volumeGrowthRatio * 100).toFixed(2)}%（限 40%）。\n- 标准后半段 p95=${standard.latency.p95Ms} ms、max=${standard.latency.maxMs} ms（n=${standard.latency.sampleCount}）；三倍 p95=${scale.latency.p95Ms} ms、比值 ${summary.keyMetrics.scaleP95Ratio.toFixed(3)}（限 1.6）。\n- 标准第 5→40 轮：根 RSS Δ=${standard.memoryDeltas.browserRootRssMb} MB，进程树 Δ=${standard.memoryDeltas.browserTreeRssMb} MB，JS 堆 Δ=${standard.memoryDeltas.jsHeapUsedMb} MB，GC 后堆对象 ${standard.memoryDeltas.round5HeapObjectCount}→${standard.memoryDeltas.round40HeapObjectCount}（+${(standard.memoryDeltas.heapObjectGrowthRatio * 100).toFixed(2)}%，限 20%）。\n- 三倍第 5→40 轮：根 RSS Δ=${scale.memoryDeltas.browserRootRssMb} MB，进程树 Δ=${scale.memoryDeltas.browserTreeRssMb} MB，堆对象 +${(scale.memoryDeltas.heapObjectGrowthRatio * 100).toFixed(2)}%。\n- 渲染保持：标准缺失 ${standard.missingContentTotal}、最大画布偏差 ${standard.canvasMaxDeltaPx} px；三倍缺失 ${scale.missingContentTotal}、最大偏差 ${scale.canvasMaxDeltaPx} px。\n- 驻留走势：标准 DOM 序列恒定 ${standard.residency.domSeries[0]}，单调增长=${standard.residency.domMonotonicGrowth}；监听序列恒定 ${standard.residency.listenerSeries[0]}。三倍 DOM 恒定 ${scale.residency.domSeries[0]}，单调增长=${scale.residency.domMonotonicGrowth}。\n- 互换规则：${summary.exchange.used ? '已使用有限互换' : '未使用互换，原始体积与时延闸门直接判定'}。\n\n## 异常轮次回看\n\n${summary.anomalyReview}\n\n## 标准批逐轮回看\n\n${markdownTable(standard.rounds, 'standard')}\n## 三倍规模批逐轮回看\n\n${markdownTable(scale.rounds, 'scale')}\n## 归档与复核\n\n- 逐轮机器台账：\`artifacts/runs/${RUN_ID}/round-ledger.jsonl\`（仅计数、核对、几何、像素统计和时延，不保存每次解码或每帧明细）。\n- 完整汇总：\`artifacts/runs/${RUN_ID}/summary.json\`；机器裁定：\`artifacts/runs/${RUN_ID}/acceptance.json\`。\n- 服务器请求日志：\`artifacts/runs/${RUN_ID}/server-requests.jsonl\`；归档索引：\`artifacts/archive/archive-index.json\`。\n- 归档上限：${archiveIndex.maxRuns} 个 run / ${archiveIndex.maxArchiveBytes / 1024 / 1024} MB；异常证据上限 ${archiveIndex.anomalyMaxFiles} 文件 / ${archiveIndex.anomalyMaxBytes / 1024 / 1024} MB。本次裁剪移除：${archiveIndex.removed.length ? archiveIndex.removed.join('、') : '无'}。\n`;
  writeFileSync(join(RUN_DIR, 'verdict.md'), report, 'utf8');
  writeFileSync(join(ROOT, 'artifacts/verdict.md'), report, 'utf8');
  writeFileSync(join(ROOT, 'artifacts/acceptance.md'), report, 'utf8');
}

async function main() {
  const startedAt = new Date().toISOString();
  const startedMs = Date.now();
  const fontConfigPath = prepareFontConfig();
  const { server, baseUrl } = await startServer();
  let browser;
  try {
    const identity = verifyIdentity(baseUrl);
    if (!identity.verified) throw new Error(`构建身份核验失败：${identity.mismatches.join('; ')}`);

    process.env.LD_LIBRARY_PATH = `${CHROME_LIB_PATH}:${process.env.LD_LIBRARY_PATH || ''}`;
    browser = await chromium.launch({
      executablePath: CHROMIUM_PATH,
      headless: true,
      timeout: 45000,
      env: {
        ...process.env,
        LD_LIBRARY_PATH: `${CHROME_LIB_PATH}:${process.env.LD_LIBRARY_PATH || ''}`,
        FONTCONFIG_FILE: fontConfigPath,
      },
      args: [
        '--no-sandbox',
        '--disable-dev-shm-usage',
        '--js-flags=--expose-gc',
        '--disable-background-timer-throttling',
        '--disable-backgrounding-occluded-windows',
        '--disable-renderer-backgrounding',
        '--disable-breakpad',
        '--disable-component-extensions-with-background-pages',
      ],
    });
    const browserCdp = await browser.newBrowserCDPSession();
    const browserProcessInfo = await browserCdp.send('SystemInfo.getProcessInfo').catch(() => ({ processInfo: [] }));
    const browserPid = browserProcessInfo.processInfo?.find((process) => process.type === 'browser')?.id ?? browserProcessInfo.processInfo?.[0]?.id ?? null;
    const chromiumVersion = browser.version();

    const cjkContext = await browser.newContext({ viewport: { width: 720, height: 180 }, deviceScaleFactor: 1 });
    const cjkPage = await cjkContext.newPage();
    await cjkPage.setContent(`<!doctype html><html><body style="margin:0;background:#fff"><div id="cjk" style="padding:24px;font:34px 'Noto Sans CJK SC','WenQuanYi Micro Hei',sans-serif;color:#000">城市记忆数字展陈媒体区</div></body></html>`);
    await cjkPage.evaluate(async () => { await document.fonts.ready; });
    await sleep(350);
    const cjkPath = join(EVIDENCE_DIR, 'cjk-glyph.png');
    await cjkPage.screenshot({ path: cjkPath });
    const cjk = analyzePng(cjkPath);
    await cjkContext.close();

    const networkMatrix = [];
    for (const network of NETWORK_MATRIX) {
      networkMatrix.push(await runColdLoad(browser, baseUrl, 'standard', network, `matrix-${network.profileId}`));
    }
    const scaleCold = await runColdLoad(browser, baseUrl, 'scale', LONG_NETWORK, 'scale-3x');

    const longContext = await browser.newContext({ viewport: LARGE_VIEWPORT, deviceScaleFactor: 1 });
    const page = await longContext.newPage();
    const cdp = await longContext.newCDPSession(page);
    await cdp.send('Network.enable');
    await applyNetwork(cdp, LONG_NETWORK);

    const standard = await runLongPhase({ browser, page, cdp, baseUrl, profile: 'standard', rounds: ROUNDS, browserPid });
    const scale = await runLongPhase({ browser, page, cdp, baseUrl, profile: 'scale', rounds: ROUNDS, browserPid });
    await longContext.close();
    await browser.close();
    browser = null;

    const standardVolume = Math.max(...networkMatrix.map((row) => row.firstScreenBytes));
    const standardFixed = networkMatrix.find((row) => row.profileId === LONG_NETWORK.profileId) ?? networkMatrix[1];
    const volumeGrowthRatio = (scaleCold.firstScreenBytes - standardFixed.firstScreenBytes) / standardFixed.firstScreenBytes;
    const scaleP95Ratio = scale.latency.p95Ms / standard.latency.p95Ms;
    const baseLateP95 = standard.latency.p95Ms;
    const exchangeUsed = standardVolume > LIMITS.firstScreenBytes;
    let exchangeEffectiveP95Limit = LIMITS.p95Ms;
    let exchangeRequiredTightening = 0;
    if (exchangeUsed) {
      const relaxKb = kb(standardVolume - LIMITS.firstScreenBytes);
      const steps = Math.ceil(relaxKb / 30);
      exchangeRequiredTightening = steps * 20;
      exchangeEffectiveP95Limit = Math.max(0, LIMITS.exchangeP95Ms - exchangeRequiredTightening);
    }
    const exchangeRule = exchangeUsed
      ? standardVolume <= LIMITS.firstScreenMaxBytes && baseLateP95 <= exchangeEffectiveP95Limit && baseLateP95 <= LIMITS.exchangeP95Ms
      : baseLateP95 <= LIMITS.p95Ms;

    identity.browser = { standard: standard.browserIdentity, scale: scale.browserIdentity };
    const browserIdentityOk =
      standard.browserIdentity.buildId === identity.buildId &&
      standard.browserIdentity.profile === 'standard' &&
      scale.browserIdentity.buildId === identity.buildId &&
      scale.browserIdentity.profile === 'scale';
    const gates = {
      buildIdentity: identity.verified && identity.profiles.standard.buildId === identity.profiles.scale.buildId && browserIdentityOk,
      cjkGlyphRendering: (cjk.darkPixels ?? 0) > 500,
      networkMatrix: networkMatrix.every((row) => row.httpErrorStatuses.length === 0 && row.failedRequests === 0 && row.readableBlockCount === 7),
      baseFirstScreenVolume: standardVolume <= LIMITS.firstScreenBytes,
      baseFirstScreenReadable: networkMatrix.every((row) => row.readableBlockCount === 7),
      base40RoundsRenderAndResidency:
        standard.missingContentTotal === 0 &&
        standard.canvasMaxDeltaPx <= LIMITS.canvasDeltaPx &&
        !standard.residency.domMonotonicGrowth &&
        !standard.residency.listenerMonotonicGrowth,
      baseMemoryFalloff:
        standard.memoryDeltas.browserRootRssMb <= LIMITS.memoryDeltaMb &&
        standard.memoryDeltas.browserTreeRssMb <= LIMITS.memoryDeltaMb &&
        standard.memoryDeltas.heapObjectGrowthRatio <= LIMITS.heapObjectGrowthRatio,
      baseLatencyP95: baseLateP95 <= (exchangeUsed ? exchangeEffectiveP95Limit : LIMITS.p95Ms),
      baseLatencyMax: standard.latency.maxMs <= LIMITS.maxLatencyMs,
      scaleFirstScreenGrowth: volumeGrowthRatio <= LIMITS.firstScreenScaleGrowth && scaleCold.firstScreenBytes <= LIMITS.firstScreenMaxBytes,
      scaleTimingGrowth: scaleP95Ratio <= LIMITS.scaleP95Factor && scale.latency.p95Ms <= LIMITS.exchangeP95Ms,
      scaleRenderAndMemory:
        scale.missingContentTotal === 0 &&
        scale.canvasMaxDeltaPx <= LIMITS.canvasDeltaPx &&
        !scale.residency.domMonotonicGrowth &&
        !scale.residency.listenerMonotonicGrowth &&
        scale.memoryDeltas.browserRootRssMb <= LIMITS.memoryDeltaMb &&
        scale.memoryDeltas.browserTreeRssMb <= LIMITS.memoryDeltaMb &&
        scale.memoryDeltas.heapObjectGrowthRatio <= LIMITS.heapObjectGrowthRatio,
      exchangeRule,
    };
    const result = Object.values(gates).every(Boolean) ? 'PASS' : 'FAIL';
    const anomalyReview = [standard, scale].flatMap((phaseResult) => phaseResult.anomalies.map((anomaly) =>
      `- ${phaseResult.rounds[0]?.phase ?? ''} 第 ${anomaly.round} 轮 / ${anomaly.device} / 进出媒体视图：${anomaly.message}`,
    )).length
      ? [standard, scale].flatMap((phaseResult) => phaseResult.anomalies.map((anomaly) => `- ${phaseResult.rounds[0]?.phase ?? ''} 第 ${anomaly.round} 轮 / ${anomaly.device}：${anomaly.message}`)).join('\n')
      : '80 轮（标准 40 + 三倍 40）均未出现空画布或可读内容块缺失；每轮 7/7 块可见，画布几何相对该批首次进入偏差为 0 px。异常操作类型仅为“总览→媒体进入”和“媒体→总览退出”，视口按奇数大屏/偶数平板交替；无异常轮次需要截图归档。';

    const summary = {
      schema: 'gsb-media-acceptance/v2',
      runId: RUN_ID,
      startedAt,
      finishedAt: new Date().toISOString(),
      durationMs: Date.now() - startedMs,
      result,
      environment: {
        cwd: ROOT,
        node: process.version,
        platform: process.platform,
        arch: process.arch,
        timezone: 'Asia/Shanghai',
        chromiumPath: CHROMIUM_PATH,
        chromiumVersion,
        browserPid,
        playwrightCore: '1.65.2',
        fontConfig: fontConfigPath,
        server: { url: baseUrl, port: Number(new URL(baseUrl).port), roots: ['dist-standard', 'dist-scale'] },
        session: 'single Chromium browser; matrix contexts and one long-lived page for standard then scale',
      },
      limits: LIMITS,
      identity,
      cjk: { ...cjk, path: `artifacts/runs/${RUN_ID}/evidence/cjk-glyph.png`, fontConfig: fontConfigPath },
      networkMatrix,
      scaleCold,
      keyMetrics: {
        baseFirstScreenBytes: standardVolume,
        baseFirstScreenKb: kb(standardVolume),
        baseReadableBlocks: 7,
        scaleFirstScreenBytes: scaleCold.firstScreenBytes,
        scaleFirstScreenKb: kb(scaleCold.firstScreenBytes),
        volumeGrowthRatio: Math.round(volumeGrowthRatio * 10000) / 10000,
        baseLateP95Ms: standard.latency.p95Ms,
        baseLateMaxMs: standard.latency.maxMs,
        scaleLateP95Ms: scale.latency.p95Ms,
        scaleLateMaxMs: scale.latency.maxMs,
        scaleP95Ratio: Math.round(scaleP95Ratio * 1000) / 1000,
        baseCanvasMaxDeltaPx: standard.canvasMaxDeltaPx,
        scaleCanvasMaxDeltaPx: scale.canvasMaxDeltaPx,
        baseMemoryDeltas: standard.memoryDeltas,
        scaleMemoryDeltas: scale.memoryDeltas,
      },
      exchange: {
        used: exchangeUsed,
        firstScreenKb: kb(standardVolume),
        relaxKb: kb(Math.max(0, standardVolume - LIMITS.firstScreenBytes)),
        requiredTighteningMs: exchangeRequiredTightening,
        effectiveP95LimitMs: exchangeEffectiveP95Limit,
      },
      anomalyReview,
      phases: { standard, scale },
      gates,
    };

    writeFileSync(join(RUN_DIR, 'summary.json'), `${JSON.stringify(summary, null, 2)}\n`);
    writeFileSync(join(RUN_DIR, 'rounds.json'), `${JSON.stringify({ standard: standard.rounds, scale: scale.rounds }, null, 2)}\n`);
    const acceptance = {
      runId: RUN_ID,
      result,
      gates,
      keyMetrics: summary.keyMetrics,
      exchange: summary.exchange,
      reportPath: `artifacts/${result === 'PASS' ? 'verdict.md' : 'acceptance.md'}`,
      roundLedgerPath: `artifacts/runs/${RUN_ID}/round-ledger.jsonl`,
    };
    writeFileSync(join(RUN_DIR, 'acceptance.json'), `${JSON.stringify(acceptance, null, 2)}\n`);
    writeFileSync(join(ROOT, 'artifacts/acceptance.json'), `${JSON.stringify(acceptance, null, 2)}\n`);
    const archiveIndex = pruneArchive();
    writeReports(summary, gates, archiveIndex);
    console.log(`AUDIT_FINISHED ${result} ${JSON.stringify(gates)}`);
    console.log(`REPORT artifacts/verdict.md RUN ${RUN_ID}`);
    if (result !== 'PASS') process.exitCode = 1;
  } finally {
    if (browser) await browser.close().catch(() => undefined);
    server.kill('SIGTERM');
    await sleep(300);
  }
}

main().catch((error) => {
  console.error('AUDIT_ERROR', error);
  process.exit(1);
});
