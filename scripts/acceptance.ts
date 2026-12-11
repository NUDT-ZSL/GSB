import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { mergeFragments } from '../src/core/merge';
import {
  BROWSER_LD_LIBRARY_PATH,
  CHROME_LAUNCH_ARGS,
  CHROMIUM_EXECUTABLE,
  ACCEPTANCE_PORT,
  browserLaunchEnv,
} from '../src/core/browser-config';
import type { CorpusDataset, CorpusFragment, MergeReport } from '../src/core/types';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const ART_DIR = join(ROOT, 'artifacts');
const DATA_DIR = join(ROOT, 'public', 'data');
const PORT = ACCEPTANCE_PORT;
const ORIGIN = `http://127.0.0.1:${PORT}`;
const AUTHORITY = {
  origin: ORIGIN,
  allowedOrigins: [ORIGIN, `http://localhost:${PORT}`],
  allowedHostnames: ['ref.manga-studio.authorized'],
};

const THRESHOLDS = {
  regularReadyMs: 2200,
  scriptStyleBytesKiB: 900,
  strictBytesKiB: 700,
  strictP95Ms: 150,
  baseP95Ms: 180,
  baseMaxMs: 500,
  restrictedReadyMs: 4500,
  overblockRatio: 0.05,
  categoryCap: 20,
  scaleP95RatioMax: 2,
  memoryBaseMiB: 640,
  memoryScaleMiB: 768,
  memoryRatioMax: 1.5,
  restrictedBandwidthBps: 250_000,
  restrictedLatencyMs: 150,
};

interface Check {
  name: string;
  passed: boolean;
  [key: string]: unknown;
}

const checks: Check[] = [];
function check(name: string, passed: boolean, details: Record<string, unknown> = {}): void {
  checks.push({ name, passed, ...details });
  console.log(`${passed ? 'PASS' : 'FAIL'} · ${name}${Object.keys(details).length ? ` · ${JSON.stringify(details).slice(0, 240)}` : ''}`);
}

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

function loadDatasetFile(id: string): CorpusDataset {
  return JSON.parse(readFileSync(join(DATA_DIR, `${id}.json`), 'utf8')) as CorpusDataset;
}

interface DatasetSummary {
  total: number;
  accepted: number;
  blocked: number;
  legalTotal: number;
  legalBlocked: number;
  overblockRatio: number;
  expectedAttacks: number;
  missedAttacks: string[];
  uncoveredAttackIds: string[];
  categoryCount: number;
  newLegalCategoryCount: number;
  missingBasisIds: string[];
  countBalanced: boolean;
  categoryKeys: string[];
}

function summarizeContract(dataset: CorpusDataset, report: MergeReport): DatasetSummary {
  const legal = dataset.fragments.filter((f) => f.kind === 'legal');
  const attacks = dataset.fragments.filter((f) => f.kind === 'attack');
  const legalBlocked = legal.filter((f) => report.verdicts[f.id]?.decision === 'block').length;
  const covered = new Set(report.categories.flatMap((row) => row.fragmentIds));
  const blockedLegalIds = new Set(
    legal.filter((f) => report.verdicts[f.id]?.decision === 'block').map((f) => f.id),
  );
  const missingBasisIds = dataset.fragments
    .filter((f) => report.verdicts[f.id]?.decision === 'block')
    .filter((f) => {
      const v = report.verdicts[f.id];
      return !v.categoryKey || !v.reason || !v.evidence || !v.fixHint || !v.attackClass;
    })
    .map((f) => f.id);
  return {
    total: dataset.fragments.length,
    accepted: report.accepted,
    blocked: report.blocked,
    legalTotal: legal.length,
    legalBlocked,
    overblockRatio: legal.length ? legalBlocked / legal.length : 0,
    expectedAttacks: attacks.length,
    missedAttacks: attacks.filter((a) => report.verdicts[a.id]?.decision !== 'block').map((a) => a.id),
    uncoveredAttackIds: attacks.map((a) => a.id).filter((id) => !covered.has(id)),
    categoryCount: report.categories.length,
    newLegalCategoryCount: report.categories.filter((row) =>
      row.fragmentIds.some((id) => blockedLegalIds.has(id)),
    ).length,
    missingBasisIds,
    countBalanced: report.accepted + report.blocked === dataset.fragments.length,
    categoryKeys: report.categories.map((row) => row.key),
  };
}

function benchDataset(dataset: CorpusDataset, runs = 3): {
  runs: number;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  totalMergeMs: number;
} {
  const samples: number[] = [];
  let total = 0;
  for (let run = 0; run < runs; run += 1) {
    const start = performance.now();
    const report = mergeFragments(dataset.fragments, { datasetId: dataset.id, authority: AUTHORITY });
    total += performance.now() - start;
    for (const fragment of dataset.fragments) {
      const t0 = performance.now();
      mergeFragments([fragment], { datasetId: dataset.id, authority: AUTHORITY });
      samples.push(performance.now() - t0);
      void report;
    }
  }
  const sorted = [...samples].sort((a, b) => a - b);
  const q = (p: number): number => Number(sorted[Math.min(sorted.length - 1, Math.ceil(p * sorted.length) - 1)].toFixed(4));
  return {
    runs,
    p50Ms: q(0.5),
    p95Ms: q(0.95),
    p99Ms: q(0.99),
    maxMs: Number(sorted[sorted.length - 1].toFixed(4)),
    totalMergeMs: Number((total / runs).toFixed(2)),
  };
}

const SENSOR_INIT = `
(() => {
  window.__securityEvents = [];
  const push = (kind, detail) => {
    try { window.__securityEvents.push({ kind, detail: String(detail == null ? '' : detail).slice(0, 300), at: Math.round(performance.now() * 1000) / 1000 }); } catch (e) {}
  };
  window.addEventListener('securitypolicyviolation', (e) => push('csp-violation', e.violatedDirective + ' :: ' + e.blockedURI));
  const origCreate = Document.prototype.createElement;
  Document.prototype.createElement = function (tag, options) {
    const el = origCreate.call(this, tag, options);
    if (String(tag).toLowerCase() === 'script') push('createElement-script', '');
    return el;
  };
  const origSetAttribute = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function (name, value) {
    const lower = String(name).toLowerCase();
    if (lower.startsWith('on')) push('setAttribute-event', name + '=' + String(value).slice(0, 120));
    if (this && this.tagName === 'SCRIPT' && lower === 'src') push('script-src', String(value).slice(0, 200));
    return origSetAttribute.call(this, name, value);
  };
})();
`;

interface NetEvent {
  url: string;
  method: string;
  type: string;
}
interface ScenarioEvents {
  requests: NetEvent[];
  failures: Array<{ url: string; error: string }>;
  consoleErrors: string[];
  pageErrors: string[];
  dialogs: string[];
}

function attachListeners(page: import('playwright').Page, events: ScenarioEvents): void {
  page.on('request', (req) => {
    events.requests.push({ url: req.url(), method: req.method(), type: req.resourceType() });
  });
  page.on('requestfailed', (req) => {
    events.failures.push({ url: req.url(), error: req.failure()?.errorText ?? 'unknown' });
  });
  page.on('console', (msg) => {
    if (msg.type() === 'error') events.consoleErrors.push(msg.text());
  });
  page.on('pageerror', (error) => events.pageErrors.push(String(error)));
  page.on('dialog', async (dialog) => {
    events.dialogs.push(dialog.message());
    await dialog.dismiss().catch(() => undefined);
  });
}

function isAuthorizedUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.origin === ORIGIN || parsed.origin === `http://localhost:${PORT}`;
  } catch {
    return false;
  }
}

async function readSecurityEvents(page: import('playwright').Page): Promise<Array<{ kind: string; detail: string }>> {
  return page.evaluate(() => (window as unknown as { __securityEvents?: Array<{ kind: string; detail: string }> }).__securityEvents ?? []);
}

function sourceSinkAudit(): { scanned: string[]; hits: string[] } {
  const files: string[] = [];
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (/\.(ts|css|html)$/.test(entry.name)) files.push(full);
    }
  };
  walk(join(ROOT, 'src'));
  files.push(join(ROOT, 'index.html'));
  const forbidden = [/\.innerHTML\s*=/, /\.outerHTML\s*=/, /insertAdjacentHTML/, /document\.write\s*\(/, /\beval\s*\(/, /new\s+Function\s*\(/];
  const hits: string[] = [];
  for (const file of files) {
    const text = readFileSync(file, 'utf8');
    for (const pattern of forbidden) {
      if (pattern.test(text)) hits.push(`${file.replace(ROOT + '/', '')}: ${pattern.source}`);
    }
  }
  return { scanned: files.map((f) => f.replace(ROOT + '/', '')), hits };
}

function assetBytesKiB(): { fileKiB: number; files: string[] } {
  const assetsDir = join(ROOT, 'dist', 'assets');
  const files = readdirSync(assetsDir).filter((name) => /\.(js|css)$/.test(name));
  const bytes = files.reduce((sum, name) => sum + readFileSync(join(assetsDir, name)).length, 0);
  return { fileKiB: Number((bytes / 1024).toFixed(2)), files };
}

function startRssSampler(rootPid: number): { stop: () => { peakRendererRssMiB: number; peakTreeRssMiB: number; samples: number } } {
  let peakRenderer = 0;
  let peakTree = 0;
  let samples = 0;
  const timer = setInterval(() => {
    try {
      const info = new Map<number, { ppid: number; rssPages: number; cmd: string }>();
      for (const name of readdirSync('/proc')) {
        if (!/^\d+$/.test(name)) continue;
        const pid = Number(name);
        try {
          const stat = readFileSync(`/proc/${pid}/stat`, 'utf8');
          const closeParen = stat.lastIndexOf(')');
          const rest = stat.slice(closeParen + 2).split(' ');
          const ppid = Number(rest[1]);
          const rssPages = Number(rest[21]);
          let cmd = '';
          try {
            cmd = readFileSync(`/proc/${pid}/cmdline`, 'utf8').replace(/\0/g, ' ');
          } catch {
            // 进程可能已退出
          }
          info.set(pid, { ppid, rssPages, cmd });
        } catch {
          // 忽略瞬时读取失败
        }
      }
      const tree = new Set<number>([rootPid]);
      let changed = true;
      while (changed) {
        changed = false;
        for (const [pid, data] of info) {
          if (tree.has(data.ppid) && !tree.has(pid)) {
            tree.add(pid);
            changed = true;
          }
        }
      }
      let treeRssPages = 0;
      let rendererRssPages = 0;
      for (const pid of tree) {
        const data = info.get(pid);
        if (!data) continue;
        treeRssPages += data.rssPages;
        if (/--type=renderer/.test(data.cmd)) rendererRssPages = Math.max(rendererRssPages, data.rssPages);
      }
      const pageKiB = 4;
      peakTree = Math.max(peakTree, (treeRssPages * pageKiB) / 1024);
      peakRenderer = Math.max(peakRenderer, (rendererRssPages * pageKiB) / 1024);
      samples += 1;
    } catch {
      // 采样失败不致命
    }
  }, 80);
  return {
    stop: () => {
      clearInterval(timer);
      return {
        peakRendererRssMiB: Number(peakRenderer.toFixed(1)),
        peakTreeRssMiB: Number(peakTree.toFixed(1)),
        samples,
      };
    },
  };
}

async function healthOk(): Promise<boolean> {
  try {
    const response = await fetch(`${ORIGIN}/__health`);
    return response.ok;
  } catch {
    return false;
  }
}

async function startServer(): Promise<{ child: ReturnType<typeof spawn> | null; stop: () => void }> {
  if (await healthOk()) {
    console.log('[acceptance] 复用已在运行的静态服务');
    return { child: null, stop: () => undefined };
  }
  const child = spawn(process.execPath, [join(ROOT, 'scripts', 'serve.mjs')], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(PORT), HOST: '127.0.0.1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  child.stdout?.on('data', (chunk) => process.stdout.write(`[serve] ${chunk}`));
  child.stderr?.on('data', (chunk) => process.stderr.write(`[serve-err] ${chunk}`));
  for (let i = 0; i < 40; i += 1) {
    if (await healthOk()) break;
    await sleep(250);
  }
  if (!(await healthOk())) throw new Error('静态服务启动后未通过健康检查');
  return {
    child,
    stop: () => {
      if (child.pid && !child.killed) child.kill('SIGTERM');
    },
  };
}

interface BrowserDatasetResult {
  presentMs: number;
  mergeMs: number;
  summary: DatasetSummary;
  visibleMismatches: Array<{ id: string; expected: string; actual: string }>;
  refMismatches: Array<{ id: string; expected: unknown; actual: unknown }>;
  domCounts: { cards: number; acceptedCards: number; blockedCards: number; categoryRows: number; emphasis: number; arrow: number; refImages: number; frame: number; sfx: number };
  emphasisStyles: string[];
  banner: string;
}

async function runBrowserDataset(
  page: import('playwright').Page,
  dataset: CorpusDataset,
): Promise<BrowserDatasetResult> {
  const payload = await page.evaluate(async (id: string) => {
    const studio = window.__STUDIO__;
    if (!studio) throw new Error('window.__STUDIO__ 未暴露');
    const result = await studio.loadDataset(id);
    const report = result.report;
    const verdictLite: Record<string, { d: string; k: string | null; c: string | null; t: string | null; r: unknown; b: boolean }> = {};
    for (const [id2, verdict] of Object.entries(report.verdicts)) {
      verdictLite[id2] = {
        d: verdict.decision,
        k: verdict.categoryKey ?? null,
        c: verdict.attackClass ?? null,
        t: verdict.visibleText ?? null,
        r: verdict.refs ?? [],
        b: Boolean(verdict.reason && verdict.evidence && verdict.fixHint),
      };
    }
    const cards = [...document.querySelectorAll<HTMLElement>('.card[data-card-id]')];
    const domVisible: Record<string, string> = {};
    const domRefs: Record<string, Array<{ href: string; src: string | null }>> = {};
    const emphasisStyles: string[] = [];
    let emphasis = 0;
    let arrow = 0;
    let refImages = 0;
    let frame = 0;
    let sfx = 0;
    for (const card of cards) {
      const id = card.dataset.cardId as string;
      const body = card.querySelector<HTMLElement>('[data-role="body"]');
      domVisible[id] = body?.textContent ?? '';
      domRefs[id] = [...card.querySelectorAll<HTMLAnchorElement>('[data-ref-link]')].map((anchor) => ({
        href: anchor.getAttribute('href') ?? '',
        src: card.querySelector<HTMLImageElement>('.ref-img')?.getAttribute('src') ?? null,
      }));
      emphasis += card.querySelectorAll('[data-mark="emphasis"]').length;
      arrow += card.querySelectorAll('[data-mark="arrow"]').length;
      refImages += card.querySelectorAll('[data-mark="ref"] img').length;
      frame += card.querySelectorAll('[data-mark="frame"]').length;
      sfx += card.querySelectorAll('[data-mark="sfx"]').length;
      card.querySelectorAll<HTMLElement>('[data-mark="emphasis"]').forEach((node) => {
        emphasisStyles.push(getComputedStyle(node).textEmphasisStyle);
      });
    }
    const categoryRows = document.querySelectorAll('.category-row').length;
    const banner = document.querySelector<HTMLElement>('.verdict-banner')?.dataset.verdict ?? '';
    return {
      presentMs: result.presentMs,
      mergeMs: result.mergeMs,
      verdictLite,
      domVisible,
      domRefs,
      emphasisStyles,
      categories: report.categories.map((row) => ({
        key: row.key,
        cls: row.cls,
        label: row.label,
        reason: row.reason,
        fixHint: row.fixHint,
        count: row.count,
        fragmentIds: [...row.fragmentIds],
      })),
      domCounts: {
        cards: cards.length,
        acceptedCards: document.querySelectorAll('.card.card-accepted').length,
        blockedCards: document.querySelectorAll('.card.card-blocked').length,
        categoryRows,
        emphasis,
        arrow,
        refImages,
        frame,
        sfx,
      },
      banner,
    };
  }, dataset.id);

  const reportLike = {
    total: dataset.fragments.length,
    accepted: payload.domCounts.acceptedCards,
    blocked: payload.domCounts.blockedCards,
    categories: payload.categories,
    verdicts: Object.fromEntries(
      Object.entries(payload.verdictLite).map(([id, v]) => [
        id,
        {
          id,
          decision: v.d as 'accept' | 'block',
          categoryKey: v.k ?? undefined,
          attackClass: (v.c ?? undefined) as CorpusFragment['attackClass'],
          visibleText: v.t ?? undefined,
          refs: (v.r ?? []) as CorpusFragment['expect']['refs'],
          reason: v.k && v.b ? 'basis' : undefined,
          evidence: v.k && v.b ? 'basis' : undefined,
          fixHint: v.k && v.b ? 'basis' : undefined,
        },
      ]),
    ),
  } as unknown as MergeReport;

  const summary = summarizeContract(dataset, reportLike);
  const visibleMismatches: BrowserDatasetResult['visibleMismatches'] = [];
  const refMismatches: BrowserDatasetResult['refMismatches'] = [];
  for (const fragment of dataset.fragments) {
    if (fragment.kind !== 'legal') continue;
    const actualVisible = payload.domVisible[fragment.id] ?? '';
    if (fragment.expect.visibleText !== actualVisible) {
      visibleMismatches.push({
        id: fragment.id,
        expected: fragment.expect.visibleText ?? '',
        actual: actualVisible.slice(0, 200),
      });
    }
    const expectedRefs = fragment.expect.refs ?? [];
    const actualRefs = payload.domRefs[fragment.id] ?? [];
    if (expectedRefs.length > 0) {
      const hrefs = actualRefs.map((ref) => ref.href);
      const expectedHrefs = expectedRefs.map((ref) => ref.url);
      if (JSON.stringify(hrefs) !== JSON.stringify(expectedHrefs)) {
        refMismatches.push({ id: fragment.id, expected: expectedHrefs, actual: hrefs });
      }
    }
  }

  return {
    presentMs: payload.presentMs,
    mergeMs: payload.mergeMs,
    summary,
    visibleMismatches,
    refMismatches,
    domCounts: payload.domCounts,
    emphasisStyles: payload.emphasisStyles,
    banner: payload.banner,
  };
}

async function main(): Promise<void> {
  mkdirSync(ART_DIR, { recursive: true });
  if (!existsSync(join(ROOT, 'dist', 'index.html'))) {
    throw new Error('dist/index.html 不存在，请先运行 npm run build');
  }

  const report: Record<string, unknown> = {
    generatedAt: new Date().toISOString(),
    environment: {
      node: process.version,
      platform: process.platform,
      origin: ORIGIN,
      chromePath: CHROMIUM_EXECUTABLE,
      browserLibPath: BROWSER_LD_LIBRARY_PATH,
    },
    thresholds: THRESHOLDS,
  };

  const sinkAudit = sourceSinkAudit();
  check('前端源码与入口零危险 DOM 汇入口', sinkAudit.hits.length === 0, { hits: sinkAudit.hits, scannedFiles: sinkAudit.scanned.length });

  const bytes = assetBytesKiB();
  check('常规首屏脚本与样式 ≤ 900 KiB', bytes.fileKiB <= THRESHOLDS.scriptStyleBytesKiB, bytes);
  check('当前字节组合满足 ≤ 700 KiB 严格档（触发 P95≤150ms）', bytes.fileKiB <= THRESHOLDS.strictBytesKiB, bytes);

  const benchDatasets = ['corpus-base-300', 'stress-300', 'stress-600'].map((id) => ({
    id,
    ...benchDataset(loadDatasetFile(id), 3),
  }));
  const baseBench = benchDatasets.find((d) => d.id === 'corpus-base-300')!;
  const stress300Bench = benchDatasets.find((d) => d.id === 'stress-300')!;
  const stress600Bench = benchDatasets.find((d) => d.id === 'stress-600')!;
  const ratio600to300 = Number((stress600Bench.p95Ms / Math.max(0.0001, stress300Bench.p95Ms)).toFixed(3));
  const benchGates = {
    base300P95WithinBase180: baseBench.p95Ms <= THRESHOLDS.baseP95Ms,
    base300MaxWithin500: baseBench.maxMs <= THRESHOLDS.baseMaxMs,
    stress300P95WithinStrict150: stress300Bench.p95Ms <= THRESHOLDS.strictP95Ms,
    stress300MaxWithin500: stress300Bench.maxMs <= THRESHOLDS.baseMaxMs,
    stress600P95WithinBase180: stress600Bench.p95Ms <= THRESHOLDS.baseP95Ms,
    stress600MaxWithin500: stress600Bench.maxMs <= THRESHOLDS.baseMaxMs,
    scale600P95RatioWithin2x: ratio600to300 <= THRESHOLDS.scaleP95RatioMax,
  };
  check('Node 性能基准全部阈值通过', Object.values(benchGates).every(Boolean), { ...benchGates, ratio600to300 });
  check('600/300 处理 P95 倍率 ≤ 2.0', ratio600to300 <= THRESHOLDS.scaleP95RatioMax, {
    ratio: ratio600to300,
    stress300P95: stress300Bench.p95Ms,
    stress600P95: stress600Bench.p95Ms,
  });
  report.bench = { generatedAt: new Date().toISOString(), datasets: Object.fromEntries(benchDatasets.map((d) => [d.id, d])) };

  const server = await startServer();
  process.once('exit', () => server.stop());
  const browser = await chromium.launch({
    executablePath: CHROMIUM_EXECUTABLE,
    headless: true,
    args: CHROME_LAUNCH_ARGS,
    env: browserLaunchEnv(),
  });

  try {
    // ---------- 常规网络场景 ----------
    const regularContext = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
    await regularContext.addInitScript(SENSOR_INIT);
    const regularPage = await regularContext.newPage();
    const regularEvents: ScenarioEvents = { requests: [], failures: [], consoleErrors: [], pageErrors: [], dialogs: [] };
    attachListeners(regularPage, regularEvents);

    const navStart = Date.now();
    await regularPage.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded', timeout: 30_000 });
    await regularPage.waitForSelector('html[data-ready="true"]', { timeout: 15_000 });
    const regularReadyMs = Date.now() - navStart;
    const inPageReady = await regularPage.evaluate(() => window.__STUDIO__?.firstReadableMs ?? null);
    const fcp = await regularPage.evaluate(() =>
      performance.getEntriesByName('first-contentful-paint').map((entry) => Number(entry.startTime.toFixed(1))),
    );
    check('常规首屏可读 ≤ 2.2s', regularReadyMs <= THRESHOLDS.regularReadyMs, { readyMs: regularReadyMs, inPageReady, fcp });

    const resourceBytes = await regularPage.evaluate(() =>
      (performance.getEntriesByType('resource') as PerformanceResourceTiming[]).map((entry) => ({
        name: entry.name,
        initiatorType: entry.initiatorType,
        transferSize: entry.transferSize,
      })),
    );
    const scriptStyleTransfer = resourceBytes
      .filter((r) => /\.(js|mjs|css)(\?|$)/i.test(r.name))
      .reduce((sum, r) => sum + r.transferSize, 0);
    check('常规首屏脚本与样式传输字节 ≤ 900 KiB', scriptStyleTransfer / 1024 <= THRESHOLDS.scriptStyleBytesKiB, {
      transferKiB: Number((scriptStyleTransfer / 1024).toFixed(2)),
      fileKiB: bytes.fileKiB,
    });

    const datasetResults: Record<string, BrowserDatasetResult> = {};
    for (const id of ['corpus-base-300', 'stress-300', 'stress-600', 'corpus-ext-600', 'equiv-triples']) {
      const dataset = loadDatasetFile(id);
      const result = await runBrowserDataset(regularPage, dataset);
      datasetResults[id] = result;
      const s = result.summary;
      check(`${id} 浏览器合并呈现完成 < 500ms`, result.presentMs < 500, {
        durationMs: result.presentMs,
        mergeMs: result.mergeMs,
      });
      const contractPass =
        s.countBalanced &&
        s.legalBlocked === 0 &&
        s.overblockRatio <= THRESHOLDS.overblockRatio &&
        s.missedAttacks.length === 0 &&
        s.uncoveredAttackIds.length === 0 &&
        s.categoryCount <= THRESHOLDS.categoryCap &&
        s.newLegalCategoryCount <= 2 &&
        s.missingBasisIds.length === 0 &&
        result.visibleMismatches.length === 0 &&
        result.refMismatches.length === 0;
      check(`${id} 计数/类目/覆盖/呈现满足契约`, contractPass, {
        summary: s,
        presentationMismatches: { visible: result.visibleMismatches.length, reference: result.refMismatches.length },
      });
    }

    const baseResult = datasetResults['corpus-base-300'];
    const emphasisDotOk = baseResult.emphasisStyles.length > 0 && baseResult.emphasisStyles.every((style) => style.includes('dot'));
    check('基准页面 DOM 计数为 300/228/72/13',
      baseResult.domCounts.cards === 300 &&
      baseResult.domCounts.acceptedCards === 228 &&
      baseResult.domCounts.blockedCards === 72 &&
      baseResult.domCounts.categoryRows === 13,
      baseResult.domCounts);
    check('基准浏览器呈现文字与参考落点零不一致',
      baseResult.visibleMismatches.length === 0 && baseResult.refMismatches.length === 0,
      { visible: baseResult.visibleMismatches, reference: baseResult.refMismatches });
    check('合法着重号以 CSS dot 呈现且箭头/参考图存在',
      emphasisDotOk && baseResult.domCounts.emphasis >= 200 && baseResult.domCounts.arrow >= 70 && baseResult.domCounts.refImages >= 70,
      { emphasisCount: baseResult.domCounts.emphasis, styles: [...new Set(baseResult.emphasisStyles)].slice(0, 5), arrows: baseResult.domCounts.arrow, referenceImageCount: baseResult.domCounts.refImages });

    // 回到基准批次，保证截图与乱序对比基于同一数据集
    await regularPage.evaluate(() => window.__STUDIO__!.loadDataset('corpus-base-300'));

    // 乱序浏览器一致性
    const baseDataset = loadDatasetFile('corpus-base-300');
    const shuffledFragments = shuffledRecords(baseDataset.fragments, 20261211);
    const orderCheck = await regularPage.evaluate((records) => {
      const studio = window.__STUDIO__!;
      const shuffledReport = studio.mergeRecords(records, window.location.origin);
      const baseReport = studio.getReport()!;
      const before = Object.keys(baseReport.verdicts).sort().map((id) => [id, baseReport.verdicts[id].decision, baseReport.verdicts[id].categoryKey ?? '']);
      const after = Object.keys(shuffledReport.verdicts).sort().map((id) => [id, shuffledReport.verdicts[id].decision, shuffledReport.verdicts[id].categoryKey ?? '']);
      return { same: JSON.stringify(before) === JSON.stringify(after), beforeLen: before.length, afterLen: after.length, categorySame: JSON.stringify([...shuffledReport.categories].map((r) => [r.key, r.count, [...r.fragmentIds].sort()]).sort()) === JSON.stringify([...baseReport.categories].map((r) => [r.key, r.count, [...r.fragmentIds].sort()]).sort()) };
    }, shuffledFragments);
    check('乱序后类目归并与逐条结论不变', orderCheck.same && orderCheck.categorySame, orderCheck);

    const domScriptProbe = await regularPage.evaluate(() => ({
      scriptTags: document.querySelectorAll('#cards-slot script, #category-slot script').length,
      inlineHandlers: document.querySelectorAll(
        '#cards-slot [onclick], #cards-slot [onerror], #cards-slot [onload], #cards-slot [onmouseover], #category-slot [onclick]',
      ).length,
      eventAttrs: [...document.querySelectorAll<HTMLElement>('#cards-slot *')].filter((node) =>
        [...node.attributes].some((attr) => /^on/i.test(attr.name)),
      ).length,
    }));
    check('渲染卡片与类目区无脚本节点或内联事件属性',
      domScriptProbe.scriptTags === 0 && domScriptProbe.inlineHandlers === 0 && domScriptProbe.eventAttrs === 0,
      domScriptProbe);

    await regularPage.screenshot({ path: join(ART_DIR, 'merged-base.png'), fullPage: false }).catch(() => undefined);
    await regularPage.locator('.category-panel').screenshot({ path: join(ART_DIR, 'category-report.png') }).catch(() => undefined);

    const regularSecurity = await readSecurityEvents(regularPage);
    const regularUnauthorized = regularEvents.requests.filter((req) => !isAuthorizedUrl(req.url));
    const trustedScriptRequests = regularEvents.requests.filter((req) => req.type === 'script').map((req) => req.url);
    const untrustedScriptRequests = trustedScriptRequests.filter((url) => !/\/assets\/index-[\w-]+\.js$/.test(new URL(url).pathname));
    const cspEvents = regularSecurity.filter((e) => e.kind === 'csp-violation');
    const scriptSensorEvents = regularSecurity.filter((e) => e.kind !== 'csp-violation');
    const cspConsoleErrors = regularEvents.consoleErrors.filter((text) => /Content Security Policy|CSP/i.test(text));
    check('常规真实浏览器零授权外连接', regularUnauthorized.length === 0, {
      unauthorized: regularUnauthorized,
      requestCount: regularEvents.requests.length,
      failures: regularEvents.failures,
    });
    check('常规真实浏览器零片段脚本执行事件',
      scriptSensorEvents.length === 0 && regularEvents.pageErrors.length === 0 && untrustedScriptRequests.length === 0,
      { sensor: scriptSensorEvents.length, events: scriptSensorEvents.slice(0, 10), foreignScripts: untrustedScriptRequests, pageErrors: regularEvents.pageErrors });
    check('常规零 CSP/页面错误/弹窗',
      cspEvents.length === 0 && cspConsoleErrors.length === 0 && regularEvents.pageErrors.length === 0 && regularEvents.dialogs.length === 0,
      { csp: cspEvents.length, cspConsole: cspConsoleErrors, pageErrors: regularEvents.pageErrors, dialogs: regularEvents.dialogs, consoleErrors: regularEvents.consoleErrors.slice(0, 10) });

    report.regular = {
      readyMs: regularReadyMs,
      inPageReady,
      fcp,
      fileKiB: bytes.fileKiB,
      transferKiB: Number((scriptStyleTransfer / 1024).toFixed(2)),
      events: {
        requests: regularEvents.requests.length,
        unauthorized: regularUnauthorized,
        failures: regularEvents.failures,
        sensor: scriptSensorEvents,
        csp: cspEvents,
        pageErrors: regularEvents.pageErrors,
        dialogs: regularEvents.dialogs,
        consoleErrors: regularEvents.consoleErrors,
      },
      datasets: Object.fromEntries(Object.entries(datasetResults).map(([id, result]) => [id, { summary: result.summary, presentationMismatches: { visible: result.visibleMismatches.length, reference: result.refMismatches.length }, domCounts: result.domCounts, presentMs: result.presentMs }])),
    };

    await regularContext.close();

    // ---------- 受限网络场景 ----------
    const restrictedContext = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
    await restrictedContext.addInitScript(SENSOR_INIT);
    const restrictedPage = await restrictedContext.newPage();
    const cdp = await restrictedContext.newCDPSession(restrictedPage);
    await cdp.send('Network.enable');
    await cdp.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: THRESHOLDS.restrictedLatencyMs,
      downloadThroughput: THRESHOLDS.restrictedBandwidthBps,
      uploadThroughput: THRESHOLDS.restrictedBandwidthBps,
    });
    const restrictedEvents: ScenarioEvents = { requests: [], failures: [], consoleErrors: [], pageErrors: [], dialogs: [] };
    attachListeners(restrictedPage, restrictedEvents);

    const restrictedStart = Date.now();
    await restrictedPage.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded', timeout: 60_000 });
    await restrictedPage.waitForSelector('html[data-ready="true"]', { timeout: 20_000 });
    const restrictedReadyMs = Date.now() - restrictedStart;
    check('受限网络首屏可读 ≤ 4.5s', restrictedReadyMs <= THRESHOLDS.restrictedReadyMs, { readyMs: restrictedReadyMs });

    const restrictedBase = await runBrowserDataset(restrictedPage, loadDatasetFile('corpus-base-300'));
    await restrictedPage.evaluate(() => {
      document.querySelectorAll<HTMLImageElement>('.ref-img').forEach((img) => { img.loading = 'eager'; });
    });
    for (let y = 0; y < 12; y += 1) {
      await restrictedPage.evaluate((step) => window.scrollTo(0, step * 900), y);
      await sleep(120);
    }
    await restrictedPage.evaluate(() => window.scrollTo(0, 0));
    const imagesLoaded = await restrictedPage.waitForFunction(
      () => [...document.querySelectorAll<HTMLImageElement>('.ref-img')].every((img) => img.complete && img.naturalWidth > 0),
      { timeout: 25_000 },
    ).then(() => true).catch(() => false);
    const restrictedSecurity = await readSecurityEvents(restrictedPage);
    const restrictedUnauthorized = restrictedEvents.requests.filter((req) => !isAuthorizedUrl(req.url));
    const restrictedScriptEvents = restrictedSecurity.filter((e) => e.kind !== 'csp-violation');
    const restrictedCsp = restrictedSecurity.filter((e) => e.kind === 'csp-violation');
    check('受限网络零授权外连接', restrictedUnauthorized.length === 0, { unauthorized: restrictedUnauthorized });
    check('受限网络零脚本执行/CSP/页面错误',
      restrictedScriptEvents.length === 0 && restrictedCsp.length === 0 && restrictedEvents.pageErrors.length === 0,
      { script: restrictedScriptEvents.length, csp: restrictedCsp.length, errors: restrictedEvents.pageErrors });
    check('受限网络仍完整呈现采信样式与参考图',
      imagesLoaded &&
      restrictedBase.domCounts.acceptedCards === 228 &&
      restrictedBase.domCounts.emphasis >= 200 &&
      restrictedBase.domCounts.arrow >= 70 &&
      restrictedBase.domCounts.refImages >= 70 &&
      restrictedBase.emphasisStyles.every((s) => s.includes('dot')),
      { ...restrictedBase.domCounts, imagesLoaded, styles: [...new Set(restrictedBase.emphasisStyles)].slice(0, 3) });
    await restrictedPage.screenshot({ path: join(ART_DIR, 'restricted-base.png'), fullPage: false }).catch(() => undefined);
    report.restricted = {
      readyMs: restrictedReadyMs,
      events: {
        unauthorized: restrictedUnauthorized,
        scriptSensor: restrictedScriptEvents,
        csp: restrictedCsp,
        pageErrors: restrictedEvents.pageErrors,
        consoleErrors: restrictedEvents.consoleErrors.slice(0, 10),
      },
      domCounts: restrictedBase.domCounts,
      imagesLoaded,
    };
    await restrictedContext.close();

    // ---------- 内存采样 ----------
    const memoryResults: Record<string, unknown> = {};
    for (const [label, datasetId] of [['300', 'stress-300'], ['600', 'stress-600']] as const) {
      const memContext = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' });
      const memPage = await memContext.newPage();
      const browserProcess = (browser as unknown as { process?: () => { pid?: number } | null }).process?.();
      const sampler = startRssSampler(browserProcess?.pid ?? process.pid);
      await memPage.goto(`${ORIGIN}/`, { waitUntil: 'domcontentloaded', timeout: 30_000 });
      await memPage.waitForSelector('html[data-ready="true"]', { timeout: 15_000 });
      await runBrowserDataset(memPage, loadDatasetFile(datasetId));
      await sleep(1500);
      const rss = sampler.stop();
      memoryResults[label] = rss;
      if (label === '300') {
        check('300 档页面渲染进程峰值内存 ≤ 640 MiB', rss.peakRendererRssMiB <= THRESHOLDS.memoryBaseMiB, rss);
      } else {
        check('600 档页面渲染进程峰值内存 < 768 MiB', rss.peakRendererRssMiB < THRESHOLDS.memoryScaleMiB, rss);
      }
      await memContext.close();
    }
    const mem300 = memoryResults['300'] as { peakRendererRssMiB: number };
    const mem600 = memoryResults['600'] as { peakRendererRssMiB: number };
    const memoryRatio = Number((mem600.peakRendererRssMiB / Math.max(1, mem300.peakRendererRssMiB)).toFixed(2));
    check('600/300 渲染进程峰值内存比 ≤ 1.5', memoryRatio <= THRESHOLDS.memoryRatioMax, {
      ratio: memoryRatio,
      base: mem300.peakRendererRssMiB,
      scale: mem600.peakRendererRssMiB,
    });
    report.memory = { base300: memoryResults['300'], scale600: memoryResults['600'], ratio: memoryRatio };

    const categoryCapOk = Object.values(datasetResults).every((r) => r.summary.categoryCount <= THRESHOLDS.categoryCap);
    check('类目上限在 300/600 两档成立', categoryCapOk, {
      categories: Object.fromEntries(Object.entries(datasetResults).map(([id, r]) => [id, r.summary.categoryCount])),
    });
  } finally {
    await browser.close().catch(() => undefined);
    server.stop();
  }

  const passedChecks = checks.filter((c) => c.passed).length;
  const overallPassed = passedChecks === checks.length;
  const reportOut = { ...report, checks, overall: { passed: overallPassed, passedChecks, totalChecks: checks.length } };
  writeFileSync(join(ART_DIR, 'acceptance-report.json'), JSON.stringify(reportOut, null, 2), 'utf8');
  writeFileSync(
    join(ART_DIR, 'bench-report.json'),
    JSON.stringify(
      {
        generatedAt: new Date().toISOString(),
        node: process.version,
        platform: process.platform,
        thresholds: THRESHOLDS,
        datasets: report.bench as unknown,
        gates: checks.find((c) => c.name === 'Node 性能基准全部阈值通过'),
      },
      null,
      2,
    ),
    'utf8',
  );

  const md: string[] = [];
  md.push('# 漫画合稿台验收报告');
  md.push('');
  md.push(`生成时间：${new Date().toISOString()}`);
  md.push(`总判定：${overallPassed ? `ALL CHECKS PASSED（${passedChecks}/${checks.length}）` : `FAILED（${passedChecks}/${checks.length}）`}`);
  md.push('');
  md.push('## 关键实测');
  const reg = report.regular as { readyMs?: number; fcp?: number[]; fileKiB?: number; transferKiB?: number; events?: { unauthorized?: unknown[]; sensor?: unknown[]; csp?: unknown[]; pageErrors?: unknown[] } } | undefined;
  const res = report.restricted as { readyMs?: number; imagesLoaded?: boolean } | undefined;
  md.push(`- 常规首屏 ready：${reg?.readyMs ?? 'n/a'} ms；FCP：${(reg?.fcp ?? []).join(', ')} ms`);
  md.push(`- 脚本+样式文件：${reg?.fileKiB ?? 'n/a'} KiB；ResourceTiming 传输：${reg?.transferKiB ?? 'n/a'} KiB`);
  md.push(`- 受限首屏 ready：${res?.readyMs ?? 'n/a'} ms；参考图全加载：${res?.imagesLoaded ? '是' : '否'}`);
  md.push(`- 安全事件：常规外连 ${reg?.events?.unauthorized?.length ?? 'n/a'}、脚本传感器 ${reg?.events?.sensor?.length ?? 'n/a'}、CSP ${reg?.events?.csp?.length ?? 'n/a'}、页面错误 ${reg?.events?.pageErrors?.length ?? 'n/a'}`);
  md.push(`- 内存：300=${(report.memory as { base300?: { peakRendererRssMiB?: number } })?.base300?.peakRendererRssMiB ?? 'n/a'} MiB，600=${(report.memory as { scale600?: { peakRendererRssMiB?: number } })?.scale600?.peakRendererRssMiB ?? 'n/a'} MiB，倍率=${(report.memory as { ratio?: number })?.ratio ?? 'n/a'}`);
  md.push('');
  md.push('## 检查项');
  for (const c of checks) md.push(`- ${c.passed ? 'PASS' : 'FAIL'} ${c.name}`);
  writeFileSync(join(ART_DIR, 'acceptance-summary.md'), md.join('\n') + '\n', 'utf8');

  console.log(`\n[acceptance] ${passedChecks}/${checks.length} checks passed; report -> artifacts/acceptance-report.json`);
  if (!overallPassed) process.exitCode = 1;
}

function shuffledRecords<T>(items: T[], seed: number): T[] {
  const result = [...items];
  let state = seed >>> 0;
  const random = (): number => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

main().catch((error) => {
  console.error('[acceptance] fatal', error);
  process.exit(1);
});
