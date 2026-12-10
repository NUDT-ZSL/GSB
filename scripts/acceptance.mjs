// 端到端验收驱动：在同一构建（dist/）、同一语料与同一轮真实 Chromium 会话中
// 执行保真对照、三轮再序列化、逐片段裁定交叉核对、性能、500 条滚动稳定性、
// 产物线索、三倍规模与内存观测，产出 artifacts/acceptance-report.json。
// 退出码非 0 表示存在未通过闸门。

import {
  mkdirSync, readFileSync, writeFileSync, readdirSync, copyFileSync, appendFileSync, rmSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { startStaticServer } from './static-server.mjs';
import { runClueCheck } from './clue-check.mjs';
import { launchAuditContext } from './browser-launch.mjs';
import { RssSampler } from './rss-sampler.mjs';
import {
  expectedFragmentTree, projectVisible, oracleVerdictMap,
} from './cnote-oracle.mjs';

const require = createRequire(import.meta.url);
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const ART = join(ROOT, 'artifacts');
const SHOT_DIR = join(ART, 'screenshots');
mkdirSync(SHOT_DIR, { recursive: true });

const RUN_ID = `accept-${new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)}`;
const STARTED_AT = new Date().toISOString();
const START_MS = Date.now();
const MEM_TRACE = join(ART, 'mem-trace.jsonl');
try { writeFileSync(MEM_TRACE, ''); } catch { /* ignore */ }
const memTimer = setInterval(() => {
  try {
    const memory = process.memoryUsage();
    appendFileSync(MEM_TRACE, `${JSON.stringify({
      elapsedMs: Date.now() - START_MS,
      rssMiB: Number((memory.rss / 1048576).toFixed(1)),
      heapUsedMiB: Number((memory.heapUsed / 1048576).toFixed(1)),
      heapTotalMiB: Number((memory.heapTotal / 1048576).toFixed(1)),
      externalMiB: Number((memory.external / 1048576).toFixed(1)),
    })}\n`);
  } catch { /* ignore */ }
}, 2000);
if (memTimer.unref) memTimer.unref();
function step(message) {
  const memory = process.memoryUsage();
  console.log(`[step +${((Date.now() - START_MS) / 1000).toFixed(1)}s heap=${(memory.heapUsed / 1048576).toFixed(0)}MB rss=${(memory.rss / 1048576).toFixed(0)}MB] ${message}`);
}
const THROTTLE = { latency: 100, downloadThroughput: 625_000, uploadThroughput: 125_000 }; // 5 Mbps / 1 Mbps
const HARD_LIMITS = { firstReadableBase: 3000, remarksBase: 1200, firstReadable3x: 3600, remarks3x: 1600 };
const TARGET_LIMITS = { firstReadableBase: 2500, remarksBase: 800 };

const gates = {};
const failures = [];
const phaseErrors = {};
function gate(id, pass, summary, extra = {}) {
  gates[id] = { pass: Boolean(pass), summary, ...extra };
  if (!pass) failures.push(id);
  console.log(`[${pass ? 'PASS' : 'FAIL'}] ${id} :: ${summary}`);
}
async function phase(name, fn) {
  try {
    return await fn();
  } catch (error) {
    phaseErrors[name] = String(error?.stack ?? error);
    console.error(`PHASE ${name} ERROR`, error);
    return null;
  }
}

function sha256Bytes(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}
function sha256File(relativePath) {
  return sha256Bytes(readFileSync(resolve(ROOT, relativePath)));
}
function loadCorpus(relativePath) {
  const raw = readFileSync(resolve(ROOT, relativePath));
  const corpus = JSON.parse(raw.toString('utf8'));
  corpus.editsById = new Map(corpus.edits.map((edit) => [edit.id, edit]));
  corpus.fragmentsById = new Map(corpus.fragments.map((fragment) => [fragment.id, fragment]));
  return { corpus, sha256: sha256Bytes(raw), bytes: raw.length };
}

// 注入到每个文档的性能/滚动探针（在页面脚本之前运行）。
export function initProbe() {
  const P = (window.__PERF__ = {
    firstReadableMs: null, firstReadableId: null, fcpMs: null,
    cardClickAt: null, clickedId: null, remarksInteractiveMs: null,
  });
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.name === 'first-contentful-paint') P.fcpMs = entry.startTime;
      }
    }).observe({ type: 'paint', buffered: true });
  } catch { /* ignore */ }

  const isReadableBody = (element) => {
    const text = (element.innerText || element.textContent || '').trim();
    if (!text) return false;
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && rect.top < window.innerHeight && rect.bottom > 0;
  };

  const tick = () => {
    if (P.firstReadableMs == null) {
      const bodies = document.querySelectorAll('[data-testid="fragment-card"] .fragment-body');
      for (const body of bodies) {
        if (isReadableBody(body)) {
          const card = body.closest('[data-testid="fragment-card"]');
          P.firstReadableMs = performance.now();
          P.firstReadableId = card?.getAttribute('data-fragment-id') ?? null;
          break;
        }
      }
    }
    if (P.cardClickAt != null && P.remarksInteractiveMs == null) {
      const textarea = document.querySelector('[data-testid="remarks-input"]');
      if (textarea && !textarea.disabled) {
        const rect = textarea.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0 && (!textarea.checkVisibility || textarea.checkVisibility())) {
          P.remarksInteractiveMs = performance.now();
        }
      }
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);

  document.addEventListener('click', (event) => {
    const card = event.target.closest?.('[data-testid="fragment-card"]');
    if (card) {
      P.cardClickAt = performance.now();
      P.clickedId = card.getAttribute('data-fragment-id');
    }
  }, true);

  window.__SEEN_IDS__ = new Set();
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        const id = entry.target.getAttribute('data-fragment-id');
        if (id) window.__SEEN_IDS__.add(id);
      }
    }
  }, { threshold: 0 });
  const observeCards = () => {
    document.querySelectorAll('[data-testid="fragment-card"]').forEach((card) => {
      if (!card.dataset.ioObserved) {
        card.dataset.ioObserved = '1';
        observer.observe(card);
      }
    });
  };
  window.__observeCards__ = observeCards;
  const startMutationObserver = () => {
    try {
      const mutationObserver = new MutationObserver(observeCards);
      mutationObserver.observe(document.documentElement ?? document, { childList: true, subtree: true });
    } catch { /* 观察器不可用时由滚动前的手动 observeAll 兜底 */ }
    observeCards();
  };
  if (document.documentElement) startMutationObserver();
  else document.addEventListener('DOMContentLoaded', startMutationObserver, { once: true });

  const SP = (window.__SCROLL_PROBE__ = {
    active: false,
    begin() {
      this.active = true;
      this.t0 = performance.now();
      this.clsEntries = [];
      this.longTasks = [];
      this.frameGaps = [];
      this.clsCumulative = 0;
      this.clsMax = 0;
      this.longOver200 = 0;
      this.maxLongTask = 0;
      this.maxFrameGap = 0;
      this.lastFrame = performance.now();
      try {
        this.clsObserver = new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            if (entry.startTime >= this.t0 - 1) {
              this.clsEntries.push({ value: entry.value, hadRecentInput: entry.hadRecentInput });
              this.clsCumulative += entry.value;
              this.clsMax = Math.max(this.clsMax, entry.value);
            }
          }
        });
        this.clsObserver.observe({ type: 'layout-shift', buffered: true });
      } catch { /* ignore */ }
      try {
        this.longObserver = new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            if (entry.startTime >= this.t0 - 1) {
              this.longTasks.push({ duration: entry.duration, startTime: entry.startTime });
              this.maxLongTask = Math.max(this.maxLongTask, entry.duration);
              if (entry.duration > 200) this.longOver200 += 1;
            }
          }
        });
        this.longObserver.observe({ entryTypes: ['longtask'] });
      } catch { /* ignore */ }
      const frame = (now) => {
        if (!this.active) return;
        const gap = now - this.lastFrame;
        this.frameGaps.push(gap);
        this.maxFrameGap = Math.max(this.maxFrameGap, gap);
        this.lastFrame = now;
        this.raf = requestAnimationFrame(frame);
      };
      this.raf = requestAnimationFrame(frame);
    },
    end() {
      this.active = false;
      try { this.clsObserver?.disconnect(); } catch { /* ignore */ }
      try { this.longObserver?.disconnect(); } catch { /* ignore */ }
      cancelAnimationFrame(this.raf);
      return {
        clsCumulative: this.clsCumulative,
        clsMax: this.clsMax,
        clsCount: this.clsEntries.length,
        maxLongTask: this.maxLongTask,
        longOver200: this.longOver200,
        longTaskCount: this.longTasks.length,
        maxFrameGap: this.maxFrameGap,
        frameCount: this.frameGaps.length,
      };
    },
  });
}

async function browserClueProbe(page) {
  return page.evaluate(async () => {
    const paths = [
      '/@vite/client', '/@fs/', '/src/main.ts', '/src/main.tsx', '/src/main.js',
      '/vite.config.ts', '/tsconfig.json', '/package.json', '/manifest.json', '/assets/manifest.json',
    ];
    const pathProbes = [];
    let obtainable = 0;
    for (const path of paths) {
      try {
        const response = await fetch(path, { cache: 'no-store' });
        pathProbes.push({ url: path, status: response.status, hit: response.status === 200 });
        if (response.status === 200) obtainable += 1;
      } catch {
        pathProbes.push({ url: path, status: 0, hit: false });
      }
    }
    const codeResources = performance
      .getEntriesByType('resource')
      .map((entry) => entry.name)
      .filter((url) => url.startsWith(location.origin) && /\.(?:js|mjs|css)(?:\?|$)/.test(url));
    const mapProbes = [];
    for (const asset of codeResources) {
      try {
        const response = await fetch(`${asset.split('?')[0]}.map`, { cache: 'no-store' });
        const hit = response.status === 200;
        mapProbes.push({ url: `${asset.split('?')[0]}.map`, status: response.status, hit });
        if (hit) obtainable += 1;
      } catch {
        mapProbes.push({ url: asset, status: 0, hit: false });
      }
    }
    return { obtainableCount: obtainable, pathProbes, mapProbes, codeResources };
  });
}

function compareFidelity(samples, corpus) {
  const diffs = [];
  for (const sample of samples) {
    const fragment = corpus.fragmentsById.get(sample.id);
    if (!fragment) {
      diffs.push({ id: sample.id, reason: 'fragment-missing-in-oracle-corpus' });
      continue;
    }
    const expectedTree = expectedFragmentTree(fragment, corpus);
    const expectedText = projectVisible(expectedTree);
    const treeMatch = JSON.stringify(sample.tree) === JSON.stringify(expectedTree);
    const textMatch = sample.text === expectedText;
    if (!treeMatch || !textMatch) {
      diffs.push({
        id: sample.id,
        treeMatch,
        textMatch,
        treeExpected: expectedTree,
        treeActual: sample.tree,
        textExpected: expectedText,
        textActual: sample.text,
      });
    }
  }
  return diffs;
}

const CODE_BY_PLAN = {
  newline: 'UNEXPECTED_NEWLINE',
  attrs: 'ATTRIBUTE_ADDED',
  moved: 'SOURCE_LINK_MOVED',
  bloat: 'REFERENCE_BLOAT',
};

async function runScaleScenario({ label, corpusBundle, expectedCount, manifestPlanted, serverUrl, throttle, sampleMemory }) {
  const profileDir = join(ART, 'profiles', `${label}-${RUN_ID}`);
  mkdirSync(profileDir, { recursive: true });
  const context = await launchAuditContext(profileDir, {
    viewport: { width: 1440, height: 900 }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai', colorScheme: 'light',
  });
  const sampler = new RssSampler(profileDir, 300);
  sampler.start(label);
  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  page.on('pageerror', (error) => pageErrors.push(String(error?.stack ?? error)));
  page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text()); });
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: throttle.latency, downloadThroughput: throttle.downloadThroughput, uploadThroughput: throttle.uploadThroughput });
  await page.addInitScript(initProbe);

  const corpusFile = label === 'base' ? 'annotations.json' : 'annotations-3x.json';
  await page.goto(`${serverUrl}/?corpus=${corpusFile}#/public`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => Boolean(window.__CNOTE_ACCEPTANCE__) && Boolean(window.__CNOTE_APP__?.state?.corpus), null, { timeout: 20000 });
  await page.waitForFunction(() => window.__PERF__?.firstReadableMs != null, null, { timeout: 15000 });
  const perfFirst = await page.evaluate(() => window.__PERF__);

  await page.waitForFunction(
    (count) => document.querySelectorAll('[data-testid="fragment-card"]').length === count && window.__LIST_READY__ === true,
    expectedCount, { timeout: 90000 },
  );

  await page.evaluate(() => window.scrollTo(0, 0));
  await page.click('[data-testid="fragment-card"][data-fragment-id="ANN-0002"] .card-head');
  await page.waitForFunction(() => {
    const textarea = document.querySelector('[data-testid="remarks-input"]');
    return Boolean(textarea) && !textarea.disabled && textarea.getBoundingClientRect().width > 0;
  }, null, { timeout: 5000 });
  await page.waitForFunction(() => window.__PERF__?.remarksInteractiveMs != null, null, { timeout: 5000 });
  const perfDetail = await page.evaluate(() => window.__PERF__);
  const remarksMs = perfDetail.remarksInteractiveMs - perfDetail.cardClickAt;
  const firstReadableMs = perfFirst.firstReadableMs;
  step(`${label}: 首屏 ${firstReadableMs?.toFixed(0)}ms 备注 ${remarksMs?.toFixed(0)}ms，开始采集保真`);

  await page.fill('[data-testid="remarks-input"]', `验收会话备注（${label}）：备注区可交互，边界片段渲染确定。`);
  await page.click('[data-testid="remarks-save"]');
  await page.waitForTimeout(120);
  await page.click('[data-testid="drawer-close"]');
  await page.waitForTimeout(260);

  const fidelitySamples = await page.evaluate(async () => window.__CNOTE_ACCEPTANCE__.fidelityProbe());
  const fidelityDiffs = compareFidelity(fidelitySamples, corpusBundle.corpus);
  step(`${label}: fidelity 采集 ${fidelitySamples.length} 条，差异 ${fidelityDiffs.length}`);

  const roundTrip = await page.evaluate(() => window.__CNOTE_ACCEPTANCE__.roundTripProbe());
  const rtViolations = roundTrip.filter((item) => item.driftRounds > 0 || item.maxGrowthPct > 2);
  const rtMaxGrowth = Math.max(...roundTrip.map((item) => item.maxGrowthPct));
  const rtDriftFragments = roundTrip.filter((item) => item.driftRounds > 0).length;

  const referenceSeries = await page.evaluate(() => window.__CNOTE_ACCEPTANCE__.referenceProbe());
  const refMaxGrowth = Math.max(...referenceSeries.map((item) => item.maxGrowthPct));

  const browserReport = await page.evaluate(() => window.__CNOTE_ACCEPTANCE__.getVerdictReport());
  const oracleMap = oracleVerdictMap(corpusBundle.corpus);
  const verdictMismatches = [];
  for (const verdict of browserReport.verdicts) {
    const oracle = oracleMap[verdict.id];
    const browserCodes = verdict.reasons.map((reason) => reason.code).sort();
    if (verdict.decision !== oracle.decision || JSON.stringify(browserCodes) !== JSON.stringify(oracle.codes)) {
      verdictMismatches.push({ id: verdict.id, browserDecision: verdict.decision, browserCodes, oracleDecision: oracle.decision, oracleCodes: oracle.codes });
    }
  }
  const manifestById = new Map(manifestPlanted.map((entry) => [entry.id, entry.plan]));
  const manifestMismatches = [];
  for (const [id, plan] of manifestById) {
    const verdict = browserReport.verdicts.find((item) => item.id === id);
    const expectedCodes = plan.map((code) => CODE_BY_PLAN[code]).sort();
    const actualCodes = verdict ? verdict.reasons.map((reason) => reason.code).sort() : [];
    if (JSON.stringify(expectedCodes) !== JSON.stringify(actualCodes)) {
      manifestMismatches.push({ id, plan, expectedCodes, actualCodes });
    }
  }
  const plantedIds = new Set(manifestById.keys());
  const unexpectedReturns = browserReport.verdicts
    .filter((verdict) => verdict.decision === 'return' && !plantedIds.has(verdict.id))
    .map((verdict) => verdict.id);
  const basisMissing = browserReport.verdicts
    .filter((verdict) => verdict.decision === 'return' && (verdict.reasons.length === 0 || verdict.reasons.some((reason) => !reason.locations || reason.locations.length === 0)))
    .map((verdict) => verdict.id);
  const sumOk = browserReport.publishCount + browserReport.returnCount === browserReport.total && browserReport.total === expectedCount;

  const clueBrowser = await browserClueProbe(page);
  step(`${label}: 三轮/裁定/线索 API 完成`);

  let scroll = null;
  let seenIds = [];
  let uiCounts = null;
  if (label === 'base') {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(200);
    await page.evaluate(() => window.__observeCards__?.());
    await page.evaluate(() => window.__SCROLL_PROBE__.begin());
    step('base: 开始 500 条滚动');
    await page.mouse.move(720, 450);
    let lastY = -1;
    let stagnant = 0;
    for (let step = 0; step < 600; step += 1) {
      await page.mouse.wheel(0, 320);
      await page.waitForTimeout(18);
      if (step % 8 === 7) {
        const y = await page.evaluate(() => window.scrollY);
        if (y === lastY) {
          stagnant += 1;
          if (stagnant >= 3) break;
        } else {
          stagnant = 0;
        }
        lastY = y;
      }
    }
    await page.evaluate(() => { window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }); });
    await page.waitForTimeout(500);
    scroll = await page.evaluate(() => window.__SCROLL_PROBE__.end());
    seenIds = await page.evaluate(() => [...window.__SEEN_IDS__]);
    step(`base: 滚动结束 cls=${scroll.clsCumulative.toFixed(4)} max=${scroll.clsMax.toFixed(4)} long200=${scroll.longOver200} seen=${seenIds.length}`);

    await page.evaluate(() => { window.scrollTo(0, 0); });
    await page.screenshot({ path: join(SHOT_DIR, '01-public-list.png') });

    await page.click('[data-testid="fragment-card"][data-fragment-id="ANN-0002"] .card-head');
    await page.waitForSelector('[data-testid="remarks-input"]', { timeout: 5000 });
    await page.screenshot({ path: join(SHOT_DIR, '02-drawer-remarks.png') });
    await page.click('[data-testid="drawer-close"]');
    await page.waitForTimeout(260);

    await page.click('[data-testid="fragment-card"][data-fragment-id="ANN-0046"] .card-title');
    await page.waitForSelector('[data-testid="evidence-locations"]', { timeout: 5000 });
    await page.waitForTimeout(120);
    await page.screenshot({ path: join(SHOT_DIR, '03-return-evidence-ann0046.png') });
    const movedEvidence = await page.evaluate(() => {
      const drawer = document.querySelector('[data-testid="fragment-drawer"]');
      return {
        categoryText: drawer?.querySelector('.reason-card .cat-chip')?.textContent ?? null,
        locationCount: drawer?.querySelectorAll('[data-testid="evidence-locations"] .loc-item').length ?? 0,
        hasPath: Boolean(drawer?.textContent.includes('gsb-source-tray') || drawer?.textContent.includes('legacyPath') || drawer?.textContent.includes('来源托盘')),
      };
    });
    await page.click('[data-testid="drawer-close"]');
    await page.waitForTimeout(260);

    await page.evaluate(() => { window.location.hash = '#/review'; });
    await page.waitForSelector('[data-testid="review-row"]', { timeout: 10000 });
    await page.waitForFunction((count) => document.querySelectorAll('[data-testid="review-row"]').length === count, expectedCount, { timeout: 20000 });
    uiCounts = await page.evaluate(() => ({
      rows: document.querySelectorAll('[data-testid="review-row"]').length,
      returns: document.querySelectorAll('[data-testid="review-row"][data-verdict="return"]').length,
      publishes: document.querySelectorAll('[data-testid="review-row"][data-verdict="publish"]').length,
      badges: document.querySelectorAll('[data-testid="verdict-badge"]').length,
    }));
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(150);
    await page.screenshot({ path: join(SHOT_DIR, '05-review-workbench.png') });

    await page.click('[data-testid="review-row"][data-fragment-id="ANN-0301"]');
    await page.waitForSelector('[data-testid="evidence-locations"]', { timeout: 5000 });
    await page.waitForTimeout(150);
    await page.screenshot({ path: join(SHOT_DIR, '06-bloat-evidence-ann0301.png') });
    await page.click('[data-testid="drawer-close"]');
    await page.waitForTimeout(260);

    await page.evaluate(() => { window.location.hash = '#/lab'; });
    await page.waitForSelector('[data-testid="lab-grid"]', { timeout: 5000 });
    await page.waitForTimeout(1200);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(150);
    await page.screenshot({ path: join(SHOT_DIR, '07-fidelity-lab.png') });

    await page.evaluate(() => { window.location.hash = '#/about'; });
    await page.waitForSelector('[data-testid="about-clues"]', { timeout: 5000 });
    await page.waitForTimeout(400);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(150);
    await page.screenshot({ path: join(SHOT_DIR, '08-about-correspondence.png') });

    scroll.movedEvidence = movedEvidence;
    step('base: 滚动与 UI 巡检完成');
  } else {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(200);
    await page.screenshot({ path: join(SHOT_DIR, '09-scale-3x-list.png') });
  }

  const memoryPeaks = sampler.stop();
  const ua = await page.evaluate(() => navigator.userAgent);
  const browserVersion = ua.match(/HeadlessChrome\/([\d.]+)/)?.[1] ?? ua.match(/Chrome\/([\d.]+)/)?.[1] ?? 'unknown';
  await context.close();
  try { rmSync(profileDir, { recursive: true, force: true }); } catch { /* 保留现场不影响结论 */ }

  return {
    label,
    browserVersion,
    userAgent: ua,
    perf: { firstReadableMs, remarksMs, fcpMs: perfFirst.fcpMs, firstReadableId: perfFirst.firstReadableId, clickId: perfDetail.clickedId },
    fidelityDiffCount: fidelityDiffs.length,
    fidelityDiffs: fidelityDiffs.slice(0, 20),
    roundTrip: { driftFragmentCount: rtDriftFragments, violationCount: rtViolations.length, maxGrowthPct: rtMaxGrowth, violations: rtViolations.slice(0, 20) },
    reference: { maxGrowthPct: refMaxGrowth },
    verdict: {
      total: browserReport.total, publishCount: browserReport.publishCount, returnCount: browserReport.returnCount,
      sumOk, mismatchCount: verdictMismatches.length, verdictMismatches: verdictMismatches.slice(0, 20),
      manifestMismatchCount: manifestMismatches.length, manifestMismatches: manifestMismatches.slice(0, 20),
      unexpectedReturns, basisMissing,
      report: browserReport,
    },
    clueBrowser,
    scroll,
    seenCount: seenIds.length,
    seenAll: seenIds.length === expectedCount && seenIds.every((id) => corpusBundle.corpus.fragmentsById.has(id)),
    uiCounts,
    memoryPeaks,
    pageErrors,
    consoleErrors: consoleErrors.slice(0, 20),
  };
}

async function main() {
  const server = await startStaticServer(resolve(ROOT, 'dist'), 0, '127.0.0.1');
  const serverUrl = server.url;
  console.log(`static server: ${serverUrl} (dist=${server.root})`);

  const baseBundle = loadCorpus('corpus/annotations.json');
  const scaleBundle = loadCorpus('corpus/annotations-3x.json');
  const plantManifest = JSON.parse(readFileSync(join(ART, 'plant-manifest.json'), 'utf8'));

  const distMeta = JSON.parse(readFileSync(resolve(ROOT, 'dist/build-meta.json'), 'utf8'));
  const distFiles = readdirSync(resolve(ROOT, 'dist'), { recursive: true }).filter((name) => {
    const full = resolve(ROOT, 'dist', name);
    return true;
  });
  const distHashes = {};
  for (const name of distFiles) {
    const full = resolve(ROOT, 'dist', name);
    try { distHashes[name] = sha256File(join('dist', name)); } catch { /* directory */ }
  }

  const httpSha = async (path) => sha256Bytes(Buffer.from(await (await fetch(`${serverUrl}${path}`)).arrayBuffer()));
  const httpBaseSha = await httpSha('/annotations.json');
  const httpScaleSha = await httpSha('/annotations-3x.json');
  const correspondence = {
    baseSourceSha256: baseBundle.sha256,
    baseDistSha256: distHashes['annotations.json'],
    baseHttpSha256: httpBaseSha,
    scaleSourceSha256: scaleBundle.sha256,
    scaleDistSha256: distHashes['annotations-3x.json'],
    scaleHttpSha256: httpScaleSha,
    distBuildId: distMeta.buildId,
  };
  gate('G12-correspondence',
    correspondence.baseSourceSha256 === correspondence.baseDistSha256 &&
    correspondence.baseSourceSha256 === correspondence.baseHttpSha256 &&
    correspondence.scaleSourceSha256 === correspondence.scaleDistSha256 &&
    correspondence.scaleSourceSha256 === correspondence.scaleHttpSha256,
    '语料源文件 / dist 副本 / HTTP 响应体 SHA-256 三方一致',
    correspondence);

  const clueReport = await phase('clue-check', () => runClueCheck(serverUrl, resolve(ROOT, 'dist')));
  if (clueReport) {
    writeFileSync(join(ART, 'clue-report.json'), `${JSON.stringify(clueReport, null, 2)}\n`);
    writeFileSync(resolve(ROOT, 'dist', 'clue-report.json'), `${JSON.stringify(clueReport, null, 2)}\n`);
    gate('G10-clues-http', clueReport.obtainableCount === 0,
      `产物线索清单 ${clueReport.checklistSize} 项逐条 HTTP 核对，可取得条目 ${clueReport.obtainableCount}`,
      { obtainableCount: clueReport.obtainableCount, items: clueReport.items.map((item) => ({ id: item.id, obtainable: item.obtainable })) });
  }

  const baseResult = await phase('base-scenario', () => runScaleScenario({
    label: 'base', corpusBundle: baseBundle, expectedCount: 500,
    manifestPlanted: plantManifest.base.planted, serverUrl, throttle: THROTTLE,
  }));
  const scaleResult = await phase('scale-scenario', () => runScaleScenario({
    label: 'scale3x', corpusBundle: scaleBundle, expectedCount: 1500,
    manifestPlanted: plantManifest.scale3x.planted, serverUrl, throttle: THROTTLE,
  }));
  gate('G0-base-scenario', Boolean(baseResult), '单倍场景（真实 Chromium 会话）完整执行', { phaseError: phaseErrors['base-scenario'] ?? null });
  gate('G0-scale-scenario', Boolean(scaleResult), '三倍规模场景（真实 Chromium 会话）完整执行', { phaseError: phaseErrors['scale-scenario'] ?? null });

  if (baseResult) {
    gate('G0-browser-errors-base', baseResult.pageErrors.length === 0,
      `Chromium 页面未捕获异常 ${baseResult.pageErrors.length} 个`, { pageErrors: baseResult.pageErrors, consoleErrors: baseResult.consoleErrors });
    gate('G1-fidelity-base', baseResult.fidelityDiffCount === 0,
      `首次呈现节点树+可见文本逐片段对照，差异片段 ${baseResult.fidelityDiffCount}/500`,
      { diffs: baseResult.fidelityDiffs });
    gate('G3-roundtrip-base', baseResult.roundTrip.driftFragmentCount === 0 && baseResult.roundTrip.violationCount === 0,
      `三轮写入/读回/再嵌入漂移片段 ${baseResult.roundTrip.driftFragmentCount}，字节增幅>2% 片段 ${baseResult.roundTrip.violationCount}，最大增幅 ${baseResult.roundTrip.maxGrowthPct}%`,
      baseResult.roundTrip);
    gate('G3b-reference-stable-base', baseResult.reference.maxGrowthPct <= 2,
      `原子引用 6 轮重复嵌入最大字节增幅 ${baseResult.reference.maxGrowthPct}%`);
    const p = baseResult.perf;
    gate('G7-perf-base-target', p.firstReadableMs <= TARGET_LIMITS.firstReadableBase && p.remarksMs <= TARGET_LIMITS.remarksBase,
      `首屏可读 ${p.firstReadableMs?.toFixed(0)}ms（目标≤2500/硬限3000）；备注可交互 ${p.remarksMs?.toFixed(0)}ms（目标≤800/硬限1200）`,
      { ...p, hardPass: p.firstReadableMs <= HARD_LIMITS.firstReadableBase && p.remarksMs <= HARD_LIMITS.remarksBase });
    gate('G7-perf-base-hard', p.firstReadableMs <= HARD_LIMITS.firstReadableBase && p.remarksMs <= HARD_LIMITS.remarksBase,
      '性能硬限制通过');
    const s = baseResult.scroll;
    gate('G9-scroll-500', s && s.clsCumulative <= 0.1 && s.clsMax <= 0.05 && s.longOver200 === 0 && baseResult.seenAll,
      `滚动 500 条：CLS 累计 ${s?.clsCumulative?.toFixed(5)}（≤0.1），单次最大 ${s?.clsMax?.toFixed(5)}（≤0.05），>200ms 长任务 ${s?.longOver200}，最大长任务 ${s?.maxLongTask?.toFixed(1)}ms，最大帧间隔 ${s?.maxFrameGap?.toFixed(0)}ms，遍历可见 ${baseResult.seenCount}/500`,
      { ...s, seenCount: baseResult.seenCount, movedEvidence: s?.movedEvidence });
    gate('G5-verdicts-base',
      baseResult.verdict.sumOk && baseResult.verdict.mismatchCount === 0 &&
      baseResult.verdict.manifestMismatchCount === 0 &&
      baseResult.verdict.unexpectedReturns.length === 0 && baseResult.verdict.basisMissing.length === 0,
      `裁定合计 ${baseResult.verdict.publishCount}+${baseResult.verdict.returnCount}=${baseResult.verdict.total}；与独立 oracle 不一致 ${baseResult.verdict.mismatchCount}；与植入清单不一致 ${baseResult.verdict.manifestMismatchCount}；无依据 ${baseResult.verdict.basisMissing.length}`,
      { counts: { publish: baseResult.verdict.publishCount, return: baseResult.verdict.returnCount }, mismatches: baseResult.verdict.verdictMismatches, manifestMismatches: baseResult.verdict.manifestMismatches, unexpectedReturns: baseResult.verdict.unexpectedReturns, basisMissing: baseResult.verdict.basisMissing });
    gate('G11-clues-browser-base', baseResult.clueBrowser.obtainableCount === 0,
      `真实 Chromium 内 fetch 线索探测可取得条目 ${baseResult.clueBrowser.obtainableCount}`,
      baseResult.clueBrowser);
    gate('G14-ui-counts-base',
      baseResult.uiCounts && baseResult.uiCounts.rows === 500 &&
      baseResult.uiCounts.returns === baseResult.verdict.returnCount &&
      baseResult.uiCounts.publishes === baseResult.verdict.publishCount,
      `工作台 DOM 行数 ${baseResult.uiCounts?.rows}，退回徽标 ${baseResult.uiCounts?.returns}，发布徽标 ${baseResult.uiCounts?.publishes}`);
    const moved = s?.movedEvidence;
    gate('G14b-locatable-evidence', moved && moved.locationCount > 0 && Boolean(moved.categoryText),
      `ANN-0046 抽屉展示类别「${moved?.categoryText}」与 ${moved?.locationCount} 条定位位置`);
    writeFileSync(join(ART, 'verdicts.json'), `${JSON.stringify(baseResult.verdict.report, null, 2)}\n`);
  }

  if (scaleResult) {
    gate('G0-browser-errors-3x', scaleResult.pageErrors.length === 0,
      `三倍规模 Chromium 页面未捕获异常 ${scaleResult.pageErrors.length} 个`, { pageErrors: scaleResult.pageErrors });
    gate('G2-fidelity-3x', scaleResult.fidelityDiffCount === 0,
      `三倍规模首次呈现对照差异片段 ${scaleResult.fidelityDiffCount}/1500`,
      { diffs: scaleResult.fidelityDiffs });
    gate('G4-roundtrip-3x', scaleResult.roundTrip.driftFragmentCount === 0 && scaleResult.roundTrip.violationCount === 0,
      `三倍规模三轮再序列化漂移 ${scaleResult.roundTrip.driftFragmentCount}，增幅违规 ${scaleResult.roundTrip.violationCount}，最大增幅 ${scaleResult.roundTrip.maxGrowthPct}%`);
    const p3 = scaleResult.perf;
    gate('G8-perf-3x', p3.firstReadableMs <= HARD_LIMITS.firstReadable3x && p3.remarksMs <= HARD_LIMITS.remarks3x,
      `三倍规模首屏可读 ${p3.firstReadableMs?.toFixed(0)}ms（≤3600）；备注可交互 ${p3.remarksMs?.toFixed(0)}ms（≤1600）`);
    gate('G6-verdicts-3x',
      scaleResult.verdict.sumOk && scaleResult.verdict.mismatchCount === 0 &&
      scaleResult.verdict.manifestMismatchCount === 0 && scaleResult.verdict.basisMissing.length === 0,
      `三倍裁定 ${scaleResult.verdict.publishCount}+${scaleResult.verdict.returnCount}=${scaleResult.verdict.total}；oracle 不一致 ${scaleResult.verdict.mismatchCount}；植入清单不一致 ${scaleResult.verdict.manifestMismatchCount}`);
    gate('G11-clues-browser-3x', scaleResult.clueBrowser.obtainableCount === 0,
      `三倍会话浏览器内线索可取得条目 ${scaleResult.clueBrowser.obtainableCount}`);
    const baseRendererPeak = baseResult?.memoryPeaks?.base?.rendererRssMiB ?? 0;
    const scaleRendererPeak = scaleResult.memoryPeaks.scale3x?.rendererRssMiB ?? 0;
    const ratio = baseRendererPeak > 0 ? scaleRendererPeak / baseRendererPeak : Infinity;
    gate('G13-memory-3x', scaleRendererPeak <= 512 && ratio <= 1.5,
      `renderer 峰值 RSS 单倍 ${baseRendererPeak.toFixed(1)} MiB → 三倍 ${scaleRendererPeak.toFixed(1)} MiB（≤512，增幅比 ${ratio.toFixed(2)}≤1.5）；进程树峰值三倍 ${(scaleResult.memoryPeaks.scale3x?.treeRssMiB ?? 0).toFixed(1)} MiB`,
      { basePeaks: baseResult?.memoryPeaks, scalePeaks: scaleResult.memoryPeaks, rendererRatio: Number(ratio.toFixed(3)) });
  }

  const finishedAt = new Date().toISOString();
  const overallPass = failures.length === 0 && Object.values(gates).every((gateItem) => gateItem.pass);
  const report = {
    schema: 'cnote-acceptance/v1',
    runId: RUN_ID,
    startedAt: STARTED_AT,
    finishedAt,
    durationMs: new Date(finishedAt) - new Date(STARTED_AT),
    overallPass,
    failures,
    phaseErrors,
    environment: {
      node: process.version,
      platform: process.platform,
      arch: process.arch,
      playwright: require('playwright/package.json').version,
      playwrightCore: require('playwright-core/package.json').version,
      chromiumBase: baseResult?.browserVersion ?? null,
      chromium3x: scaleResult?.browserVersion ?? null,
      bandwidthProfile: 'CDP Network.emulateNetworkConditions: 5 Mbps down / 1 Mbps up / 100 ms RTT',
      coldCache: '全新 BrowserContext + Network.setCacheDisabled(true)',
      viewport: '1440x900, locale zh-CN, timezone Asia/Shanghai',
    },
    build: {
      buildId: distMeta.buildId,
      gitCommit: distMeta.gitCommit,
      builtAt: distMeta.builtAt,
      corpusRecorded: distMeta.corpus,
      servedUrl: serverUrl,
      distFiles: Object.keys(distHashes).sort(),
      distHashes,
    },
    correspondence,
    gates,
    results: {
      base: baseResult ? stripReport(baseResult) : null,
      scale3x: scaleResult ? stripReport(scaleResult) : null,
      cluesHttp: clueReport ? { obtainableCount: clueReport.obtainableCount, checklistSize: clueReport.checklistSize, items: clueReport.items.map((item) => ({ id: item.id, obtainable: item.obtainable })), findings: clueReport.findings } : null,
    },
    screenshots: readdirSync(SHOT_DIR).filter((name) => name.endsWith('.png')),
  };

  writeFileSync(join(ART, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`);
  writeFileSync(resolve(ROOT, 'dist', 'acceptance-report.json'), `${JSON.stringify({
    schema: report.schema, runId: RUN_ID, overallPass, gates: Object.fromEntries(Object.entries(gates).map(([id, g]) => [id, { pass: g.pass, summary: g.summary }])),
    buildId: distMeta.buildId, finishedAt,
  }, null, 2)}\n`);
  writeSummaryMarkdown(report);
  await server.close();

  console.log(`\n验收报告：${join(ART, 'acceptance-report.json')}`);
  console.log(`总体结论：${overallPass ? 'ALL GATES PASS' : `FAILED: ${failures.join(', ')}`}`);
  process.exit(overallPass ? 0 : 1);
}

function stripReport(result) {
  const { verdict, ...rest } = result;
  return { ...rest, verdict: { ...verdict, report: undefined } };
}

function writeSummaryMarkdown(report) {
  const lines = [];
  lines.push('# 注释协作与发布裁定 · 真实浏览器验收摘要');
  lines.push('');
  lines.push(`- Run：\`${report.runId}\`；时间：${report.startedAt} → ${report.finishedAt}（${(report.durationMs / 1000).toFixed(1)}s）`);
  lines.push(`- 构建：\`${report.build.buildId}\`（git \`${report.build.gitCommit.slice(0, 12)}\`），托管于 \`${report.build.servedUrl}\`，产物目录 \`dist/\``);
  lines.push(`- 环境：Node ${report.environment.node}；Playwright ${report.environment.playwright}；Chromium ${report.environment.chromiumBase}`);
  lines.push(`- 网络条件：${report.environment.bandwidthProfile}；${report.environment.coldCache}`);
  lines.push(`- **总体：${report.overallPass ? '全部闸门通过' : `未通过：${report.failures.join(', ')}`}**`);
  lines.push('');
  lines.push('| 闸门 | 结果 | 实测摘要 |');
  lines.push('| --- | --- | --- |');
  for (const [id, gateItem] of Object.entries(report.gates)) {
    lines.push(`| ${id} | ${gateItem.pass ? '✅ 通过' : '❌ 失败'} | ${String(gateItem.summary).replace(/\|/g, '\\|')} |`);
  }
  const base = report.results.base;
  const scale = report.results.scale3x;
  if (base) {
    lines.push('');
    lines.push('## 单倍语料（500 条）关键数值');
    lines.push('');
    lines.push(`- 保真差异片段：${base.fidelityDiffCount}；三轮漂移片段：${base.roundTrip.driftFragmentCount}；最大再序列化增幅：${base.roundTrip.maxGrowthPct}%`);
    lines.push(`- 首屏可读：${base.perf.firstReadableMs.toFixed(0)} ms（首个可读片段 ${base.perf.firstReadableId}，FCP ${base.perf.fcpMs?.toFixed(0) ?? 'n/a'} ms）；备注可交互：${base.perf.remarksMs.toFixed(0)} ms（点击 ${base.perf.clickId}）`);
    lines.push(`- 滚动：CLS 累计 ${base.scroll?.clsCumulative?.toFixed(5)}、单次最大 ${base.scroll?.clsMax?.toFixed(5)}、>200ms 长任务 ${base.scroll?.longOver200}、最大帧间隔 ${base.scroll?.maxFrameGap?.toFixed(0)} ms、遍历 ${base.seenCount}/500`);
    lines.push(`- 裁定：${base.verdict.publishCount} 可发布 + ${base.verdict.returnCount} 需退回 = ${base.verdict.total}；oracle 不一致 ${base.verdict.mismatchCount}；植入清单不一致 ${base.verdict.manifestMismatchCount}`);
    lines.push(`- 内存峰值（renderer / 进程树）：${base.memoryPeaks.base?.rendererRssMiB?.toFixed(1)} / ${base.memoryPeaks.base?.treeRssMiB?.toFixed(1)} MiB`);
  }
  if (scale) {
    lines.push('');
    lines.push('## 三倍规模（1500 条）关键数值');
    lines.push('');
    lines.push(`- 保真差异：${scale.fidelityDiffCount}；三轮漂移：${scale.roundTrip.driftFragmentCount}；首屏可读 ${scale.perf.firstReadableMs.toFixed(0)} ms；备注可交互 ${scale.perf.remarksMs.toFixed(0)} ms`);
    lines.push(`- 裁定：${scale.verdict.publishCount} 可发布 + ${scale.verdict.returnCount} 需退回 = ${scale.verdict.total}`);
    lines.push(`- 内存峰值（renderer / 进程树）：${scale.memoryPeaks.scale3x?.rendererRssMiB?.toFixed(1)} / ${scale.memoryPeaks.scale3x?.treeRssMiB?.toFixed(1)} MiB`);
  }
  lines.push('');
  lines.push('## 对应关系说明');
  lines.push('');
  lines.push(`- 浏览器实际访问：${report.build.servedUrl}/?corpus=annotations.json#/public 与 ?corpus=annotations-3x.json，均由本次验收启动的 \`scripts/static-server.mjs\` 托管当前 \`dist/\`。`);
  lines.push(`- 语料指纹三方一致：base ${report.correspondence.baseSourceSha256.slice(0, 16)}…；3x ${report.correspondence.scaleSourceSha256.slice(0, 16)}…（源文件 = dist 副本 = HTTP 响应）。`);
  lines.push('- 逐片段裁定（含类别与位置）见 `artifacts/verdicts.json`；完整机器报告见 `artifacts/acceptance-report.json`；截图见 `artifacts/screenshots/`。');
  writeFileSync(join(ART, 'acceptance-summary.md'), `${lines.join('\n')}\n`);
}

const invokedDirectly = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  main().catch((error) => {
    console.error('acceptance fatal', error);
    try {
      writeFileSync(join(ART, 'acceptance-report.json'), JSON.stringify({ overallPass: false, fatal: String(error?.stack ?? error), failures: ['FATAL'] }, null, 2));
    } catch { /* ignore */ }
    process.exit(1);
  });
}
