import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
import net from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const artifactsDir = join(root, 'artifacts');
const distDir = join(root, 'dist');
mkdirSync(artifactsDir, { recursive: true });

const LIMITS = {
  regularReadyMs: 2200,
  regularBytesMiB: 1.2,
  relaxedBytesMiB: 1.5,
  relaxedRegularReadyMs: 1800,
  slowReadyMs: 4000,
  coreP95Ms: 120,
  relaxedCoreP95Ms: 180,
  coreMaxMs: 400,
  baseRendererRssMiB: 420,
  relaxedRendererRssMiB: 300,
  tripleBytesRatio: 1.4,
  tripleP95Ratio: 1.6,
  tripleRendererRssMiB: 640,
  formulaFidelity: 0.99,
};

const CHROME_CANDIDATES = [
  '/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome',
  '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
];
const CHROME_EXECUTABLE = CHROME_CANDIDATES.find((path) => existsSync(path));
const EXTRA_LIB_DIR = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const median = (values) => {
  const sorted = [...values].sort((left, right) => left - right);
  return sorted[Math.floor(sorted.length / 2)] ?? 0;
};
const mib = (bytes) => Number((bytes / 1024 / 1024).toFixed(3));

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = typeof address === 'object' && address ? address.port : 0;
      server.close(() => resolve(port));
    });
    server.on('error', reject);
  });
}

async function waitForServer(baseUrl) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    try {
      const response = await fetch(`${baseUrl}/`, { signal: AbortSignal.timeout(1000) });
      if (response.ok) return;
    } catch {
      await sleep(100);
    }
  }
  throw new Error('本地静态服务未启动');
}

function readRssKb(pid) {
  try {
    const status = readFileSync(`/proc/${pid}/status`, 'utf8');
    const match = /^VmRSS:\s+(\d+)\s+kB/m.exec(status);
    return match ? Number(match[1]) : 0;
  } catch {
    return 0;
  }
}

function startMemorySampler(browserCdp) {
  const samples = [];
  let stopped = false;
  const timer = setInterval(async () => {
    if (stopped) return;
    try {
      const { processInfo } = await browserCdp.send('SystemInfo.getProcessInfo');
      const rows = processInfo.map((process) => ({
        pid: process.id,
        type: process.type,
        rssKb: readRssKb(process.id),
      }));
      const renderers = rows.filter((row) => row.type === 'renderer' && row.rssKb > 0);
      samples.push({
        rendererPeakMiB: Math.max(0, ...renderers.map((row) => row.rssKb / 1024)),
        allChromePeakMiB: rows.reduce((sum, row) => sum + row.rssKb, 0) / 1024,
        rendererRows: renderers.map((row) => ({ pid: row.pid, rssMiB: Number((row.rssKb / 1024).toFixed(2)) })),
      });
    } catch {
      // CDP memory sampling is best-effort; final check uses sampled peaks.
    }
  }, 120);
  return {
    async stop() {
      stopped = true;
      clearInterval(timer);
      await sleep(260);
      return {
        rendererPeakMiB: Number(Math.max(0, ...samples.map((sample) => sample.rendererPeakMiB)).toFixed(2)),
        allChromePeakMiB: Number(Math.max(0, ...samples.map((sample) => sample.allChromePeakMiB)).toFixed(2)),
        samples: samples.slice(-8),
      };
    },
  };
}

function deepEqualTree(actual, expected) {
  try {
    if (JSON.stringify(actual) !== JSON.stringify(expected)) {
      return '树序列化不一致';
    }
    return null;
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
}

function hasSourceMaps(directory) {
  const stack = [directory];
  const files = [];
  while (stack.length) {
    const current = stack.pop();
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      const path = join(current, entry.name);
      if (entry.isDirectory()) stack.push(path);
      else files.push(path);
    }
  }
  const maps = files.filter((file) => file.endsWith('.map'));
  const mappingReferences = files.filter((file) => /\.(js|css|html)$/.test(file)).filter((file) => {
    const content = readFileSync(file, 'utf8');
    return content.includes('sourceMappingURL=') || content.includes('sourceMap');
  });
  return { maps, mappingReferences };
}

const oracle = {
  base: JSON.parse(readFileSync(join(root, 'data/oracle/fragments-base.oracle.json'), 'utf8')),
  triple: JSON.parse(readFileSync(join(root, 'data/oracle/fragments-triple.oracle.json'), 'utf8')),
};
const coreBench = JSON.parse(readFileSync(join(artifactsDir, 'core-bench.json'), 'utf8'));
const auditReport = JSON.parse(readFileSync(join(artifactsDir, 'adjudication-report.json'), 'utf8'));
const corpusManifest = JSON.parse(readFileSync(join(artifactsDir, 'corpus-manifest.json'), 'utf8'));

async function runScenario(browser, browserCdp, baseUrl, options) {
  const profileOracle = oracle[options.profile];
  const context = await browser.newContext({
    viewport: options.viewport,
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    colorScheme: 'light',
  });
  await context.addInitScript(() => {
    const probe = { scriptNodesAdded: 0, eventAttributeMutations: 0, dialogs: 0 };
    window.__CAPTION_SECURITY_PROBE__ = probe;
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if (record.type === 'attributes' && record.attributeName && /^on[a-z]+$/i.test(record.attributeName)) {
          probe.eventAttributeMutations += 1;
        }
        for (const node of record.addedNodes) {
          if (node.nodeType !== 1) continue;
          const element = node;
          const countFragmentScript = (script) => {
            if (script.closest?.('#zones')) probe.scriptNodesAdded += 1;
          };
          if (element.tagName === 'SCRIPT') countFragmentScript(element);
          element.querySelectorAll?.('script').forEach(countFragmentScript);
          for (const attribute of Array.from(element.attributes ?? [])) {
            if (/^on[a-z]+$/i.test(attribute.name)) probe.eventAttributeMutations += 1;
          }
        }
      }
    });
    observer.observe(document, { childList: true, subtree: true, attributes: true });
  });

  const page = await context.newPage();
  const requests = [];
  const requestFailures = [];
  const consoleErrors = [];
  const pageErrors = [];
  const cspViolations = [];
  const scriptParsed = [];
  const dialogs = [];

  page.on('request', (request) => requests.push({ url: request.url(), resourceType: request.resourceType(), method: request.method() }));
  page.on('requestfailed', (request) => requestFailures.push({ url: request.url(), errorText: request.failure()?.errorText ?? 'unknown' }));
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  page.on('pageerror', (error) => pageErrors.push(error.message));
  page.on('dialog', async (dialog) => {
    dialogs.push(dialog.message());
    await dialog.dismiss().catch(() => undefined);
  });

  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  await cdp.send('Debugger.enable');
  await cdp.send('Security.enable').catch(() => undefined);
  cdp.on('Debugger.scriptParsed', (event) => scriptParsed.push({ url: event.url, scriptId: event.scriptId }));
  cdp.on('Security.securityPolicyViolation', (event) => cspViolations.push(event));
  await cdp.send('Network.emulateNetworkConditions', options.network === 'slow'
    ? { offline: false, latency: 150, downloadThroughput: 64 * 1024, uploadThroughput: 64 * 1024 }
    : { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });

  const memory = startMemorySampler(browserCdp);
  const startedAt = Date.now();
  await page.goto(`${baseUrl}/?scale=${options.profile}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(
    (expectedTotal) => Boolean(window.__CAPTION_DESK__?.snapshot()?.total === expectedTotal) && document.documentElement.dataset.ready === 'true',
    profileOracle.count,
    { timeout: 30000 },
  );
  await page.waitForFunction(() => document.documentElement.dataset.painted === 'true', null, { timeout: 5000 }).catch(() => undefined);
  await page.waitForLoadState('load', { timeout: 10000 }).catch(() => undefined);
  await sleep(450);
  const wallReadyMs = Date.now() - startedAt;

  const metrics = await page.evaluate(() => {
    const api = window.__CAPTION_DESK__;
    const snapshot = api.snapshot();
    const navigation = performance.getEntriesByType('navigation')[0] ?? null;
    const resources = performance.getEntriesByType('resource').map((entry) => ({
      name: entry.name,
      initiatorType: entry.initiatorType,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
    }));
    const bytesTransfer = (navigation?.transferSize ?? 0) + resources.reduce((sum, entry) => sum + entry.transferSize, 0);
    return { snapshot, readyAtMs: snapshot.readyAtMs, bytesTransfer, resources };
  });

  let comparisons = [];
  let formulaMatched = 0;
  let formulaDenominator = 0;
  if (options.compare) {
    const ids = profileOracle.entries.map((entry) => entry.id);
    const actualTrees = await page.evaluate((requestedIds) => requestedIds.map((id) => window.__CAPTION_DESK__.getFragmentTree(id)), ids);
    profileOracle.entries.forEach((entry, index) => {
      if (entry.expected.countsFormulaFidelity) formulaDenominator += 1;
      const mismatch = deepEqualTree(actualTrees[index], entry.result.document.root);
      if (mismatch) comparisons.push({ id: entry.id, mismatch });
      else if (entry.expected.countsFormulaFidelity) formulaMatched += 1;
    });
  }

  let carrierMatrix = null;
  if (options.carrierMatrix) {
    carrierMatrix = await page.evaluate(() => window.__CAPTION_DESK__.runCarrierMatrix());
  }

  let orderFlip = null;
  if (options.order) {
    orderFlip = await page.evaluate(async (profile) => {
      const response = await fetch(`/data/fragments-${profile}.json`, { cache: 'no-store' });
      const data = await response.json();
      const before = window.__CAPTION_DESK__.getVerdictMap();
      const snapshot = window.__CAPTION_DESK__.loadBatch([...data.fragments].reverse(), 'reverse');
      const after = window.__CAPTION_DESK__.getVerdictMap();
      const changed = [];
      for (const id of Object.keys(before)) {
        if (JSON.stringify(before[id]) !== JSON.stringify(after[id])) changed.push(id);
      }
      return { flips: changed.length, changed, total: Object.keys(after).length, counts: snapshot.counts };
    }, options.profile);
  }

  let mathLayout = null;
  if (options.mathLayout) {
    mathLayout = await page.evaluate(() => {
      const rectOf = (element) => {
        const rect = element.getBoundingClientRect();
        return { x: Number(rect.x.toFixed(2)), y: Number(rect.y.toFixed(2)), width: Number(rect.width.toFixed(2)), height: Number(rect.height.toFixed(2)) };
      };
      const cardOf = (id) => document.querySelector(`article.fragment-card[data-fragment-id="${id}"]`);
      const simpleFraction = cardOf('FC-B-0009')?.querySelector('mfrac');
      const numerator = simpleFraction?.children[0] ?? null;
      const denominator = simpleFraction?.children[1] ?? null;
      const superscript = cardOf('FC-B-0011')?.querySelector('msup') ?? null;
      const supBase = superscript?.children[0] ?? null;
      const supExponent = superscript?.children[1] ?? null;
      const subscript = cardOf('FC-B-0012')?.querySelector('msub') ?? null;
      const subBase = subscript?.children[0] ?? null;
      const subValue = subscript?.children[1] ?? null;
      const svg = cardOf('FC-B-0105')?.querySelector('svg') ?? null;
      return {
        fraction: simpleFraction && numerator && denominator
          ? {
              fraction: rectOf(simpleFraction),
              numerator: rectOf(numerator),
              denominator: rectOf(denominator),
              denominatorBelow: denominator.getBoundingClientRect().top > numerator.getBoundingClientRect().top + 2,
            }
          : null,
        superscript: superscript && supBase && supExponent
          ? {
              base: rectOf(supBase),
              exponent: rectOf(supExponent),
              raised: supExponent.getBoundingClientRect().top < supBase.getBoundingClientRect().top - 2,
            }
          : null,
        subscript: subscript && subBase && subValue
          ? {
              base: rectOf(subBase),
              subscript: rectOf(subValue),
              lowered: subValue.getBoundingClientRect().top > subBase.getBoundingClientRect().top + 2,
            }
          : null,
        svg: svg ? { rect: rectOf(svg), namespace: svg.namespaceURI, childElementCount: svg.childElementCount } : null,
      };
    });
  }

  const probe = await page.evaluate(() => window.__CAPTION_SECURITY_PROBE__);
  const zoneSecurity = metrics.snapshot.security;
  if (options.screenshot) {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: join(artifactsDir, options.screenshot), fullPage: false });
  }
  const memoryPeak = await memory.stop();
  await context.close();

  const origin = new URL(baseUrl).origin;
  const externalRequests = requests.filter((request) => {
    try {
      const url = new URL(request.url);
      return (url.protocol === 'http:' || url.protocol === 'https:') && url.origin !== origin;
    } catch {
      return true;
    }
  });
  const nonLocalRequests = requests.filter((request) => {
    try {
      const url = new URL(request.url);
      return !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
    } catch {
      return true;
    }
  });
  const externalScriptUrls = scriptParsed.map((script) => script.url).filter((url) => {
    if (!url) return false;
    try {
      return new URL(url).origin !== origin;
    } catch {
      return true;
    }
  });

  return {
    name: options.name,
    profile: options.profile,
    viewport: options.viewport,
    network: options.network,
    wallReadyMs,
    pageReadyMs: Number(metrics.readyAtMs?.toFixed(2) ?? 0),
    paintedMs: Number(metrics.snapshot.paintedAtMs?.toFixed(2) ?? 0),
    bytesTransfer: metrics.bytesTransfer,
    bytesMiB: mib(metrics.bytesTransfer),
    requestCount: requests.length,
    requests: requests.map((request) => request.url.replace(baseUrl, '')),
    requestFailures,
    consoleErrors,
    pageErrors,
    cspViolations,
    externalRequests,
    nonLocalRequests,
    scriptParsedCount: scriptParsed.length,
    scriptUrls: scriptParsed.map((script) => script.url.replace(baseUrl, '.')),
    externalScriptUrls,
    probe,
    zoneSecurity,
    comparisonCount: comparisons.length,
    comparisons: comparisons.slice(0, 30),
    formulaFidelity: { denominator: formulaDenominator, matched: formulaMatched, ratio: formulaDenominator ? Number((formulaMatched / formulaDenominator).toFixed(6)) : 1 },
    carrierMatrix,
    orderFlip,
    mathLayout,
    dialogs,
    memoryPeak,
    screenshot: options.screenshot ?? null,
  };
}

const checks = [];
const addCheck = (id, label, pass, details = {}) => checks.push({ id, label, pass: Boolean(pass), details });
let server;
let browser;
const serverOutput = [];

try {
  const port = await getFreePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const serverEnv = { ...process.env, PORT: String(port), HOME: '/home/liang' };
  if (existsSync(EXTRA_LIB_DIR)) serverEnv.LD_LIBRARY_PATH = [EXTRA_LIB_DIR, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':');
  server = spawn(process.execPath, ['scripts/serve.mjs'], { cwd: root, env: serverEnv, stdio: ['ignore', 'pipe', 'pipe'] });
  server.stdout.on('data', (chunk) => serverOutput.push(chunk.toString()));
  server.stderr.on('data', (chunk) => serverOutput.push(chunk.toString()));
  await waitForServer(baseUrl);

  const launchEnv = { ...process.env, HOME: '/home/liang' };
  if (existsSync(EXTRA_LIB_DIR)) launchEnv.LD_LIBRARY_PATH = [EXTRA_LIB_DIR, launchEnv.LD_LIBRARY_PATH].filter(Boolean).join(':');
  browser = await chromium.launch({
    headless: true,
    executablePath: CHROME_EXECUTABLE,
    env: launchEnv,
    args: [
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--disable-gpu',
      '--disable-background-networking',
      '--disable-sync',
      '--disable-extensions',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
    ],
  });
  const browserCdp = await browser.newBrowserCDPSession();
  const browserVersion = browser.version();

  const matrix = [
    { name: 'base-desktop-regular', profile: 'base', viewport: { width: 1280, height: 800 }, network: 'regular', compare: true, carrierMatrix: true, order: true, mathLayout: true, screenshot: 'figure-desk-base-desktop-regular.png' },
    { name: 'base-tablet-regular', profile: 'base', viewport: { width: 820, height: 1180 }, network: 'regular', compare: true, screenshot: 'figure-desk-base-tablet-regular.png' },
    { name: 'base-desktop-slow', profile: 'base', viewport: { width: 1280, height: 800 }, network: 'slow', compare: true, screenshot: 'figure-desk-base-desktop-slow.png' },
    { name: 'base-tablet-slow', profile: 'base', viewport: { width: 820, height: 1180 }, network: 'slow', compare: true, screenshot: 'figure-desk-base-tablet-slow.png' },
    { name: 'triple-desktop-regular', profile: 'triple', viewport: { width: 1280, height: 800 }, network: 'regular', compare: true, carrierMatrix: true, order: true, screenshot: 'figure-desk-triple-desktop-regular.png' },
    { name: 'triple-tablet-regular', profile: 'triple', viewport: { width: 820, height: 1180 }, network: 'regular', compare: false, screenshot: 'figure-desk-triple-tablet-regular.png' },
    { name: 'triple-desktop-slow', profile: 'triple', viewport: { width: 1280, height: 800 }, network: 'slow', compare: false, screenshot: 'figure-desk-triple-desktop-slow.png' },
  ];
  const scenarios = [];
  for (const options of matrix) {
    const scenario = await runScenario(browser, browserCdp, baseUrl, options);
    scenarios.push(scenario);
    console.log(`[acceptance] ${scenario.name}: ready=${scenario.wallReadyMs}ms bytes=${scenario.bytesMiB}MiB trees=${scenario.comparisonCount} external=${scenario.externalRequests.length} rss=${scenario.memoryPeak.rendererPeakMiB}MiB`);
  }

  const scaleRuns = { base: [], triple: [] };
  for (const profile of ['base', 'triple']) {
    for (let run = 0; run < 3; run += 1) {
      const scenario = await runScenario(browser, browserCdp, baseUrl, {
        name: `scale-${profile}-${run + 1}`,
        profile,
        viewport: { width: 1280, height: 800 },
        network: 'regular',
      });
      scaleRuns[profile].push({ wallReadyMs: scenario.wallReadyMs, bytesTransfer: scenario.bytesTransfer, rendererRssMiB: scenario.memoryPeak.rendererPeakMiB });
    }
  }
  const scale = {
    runs: scaleRuns,
    baseBytesMedian: median(scaleRuns.base.map((run) => run.bytesTransfer)),
    tripleBytesMedian: median(scaleRuns.triple.map((run) => run.bytesTransfer)),
    baseReadyMedian: median(scaleRuns.base.map((run) => run.wallReadyMs)),
    tripleReadyMedian: median(scaleRuns.triple.map((run) => run.wallReadyMs)),
  };
  scale.bytesRatio = Number((scale.tripleBytesMedian / Math.max(scale.baseBytesMedian, 1)).toFixed(4));

  const primaryBase = scenarios[0];
  const primaryTriple = scenarios[4];
  const baseAudit = auditReport.base;
  const tripleAudit = auditReport.triple;
  const sourceMaps = hasSourceMaps(distDir);
  const allHealthy = scenarios.every((scenario) =>
    scenario.pageErrors.length === 0 &&
    scenario.requestFailures.length === 0 &&
    scenario.cspViolations.length === 0 &&
    scenario.consoleErrors.length === 0 &&
    scenario.dialogs.length === 0);
  const zeroSecurity = scenarios.every((scenario) =>
    scenario.externalRequests.length === 0 &&
    scenario.nonLocalRequests.length === 0 &&
    scenario.externalScriptUrls.length === 0 &&
    scenario.probe.scriptNodesAdded === 0 &&
    scenario.probe.eventAttributeMutations === 0 &&
    scenario.zoneSecurity.scriptElements === 0 &&
    scenario.zoneSecurity.eventAttributes === 0 &&
    scenario.zoneSecurity.externalElements.length === 0);
  const ownershipZero = scenarios.every((scenario) => scenario.comparisonCount === 0) &&
    primaryBase.carrierMatrix?.mismatches.length === 0 &&
    primaryTriple.carrierMatrix?.mismatches.length === 0 &&
    primaryBase.orderFlip?.flips === 0 &&
    primaryTriple.orderFlip?.flips === 0 &&
    baseAudit.ownershipMismatches === 0 &&
    tripleAudit.ownershipMismatches === 0 &&
    baseAudit.verdictMismatches === 0 &&
    tripleAudit.verdictMismatches === 0;
  const formulaRatio = primaryBase.formulaFidelity.ratio;
  const traceable = baseAudit.untraceableIssues === 0 && tripleAudit.untraceableIssues === 0;
  const verdictSums = [baseAudit, tripleAudit].every((report) => report.counts.public + report.counts.rewrite + report.counts.reject === report.total);
  const readableMs = (scenario) => Math.max(scenario.pageReadyMs, scenario.paintedMs ?? 0);
  const timingEvidence = scenarios.map((scenario) => ({
    name: scenario.name,
    network: scenario.network,
    wallReadyMs: scenario.wallReadyMs,
    pageReadyMs: scenario.pageReadyMs,
    paintedMs: scenario.paintedMs,
    readableMs: readableMs(scenario),
    bytesMiB: scenario.bytesMiB,
  }));
  const baseTimingStandard = primaryBase.network === 'regular' &&
    readableMs(primaryBase) <= LIMITS.regularReadyMs &&
    primaryBase.bytesTransfer <= LIMITS.regularBytesMiB * 1024 * 1024;
  const relaxedRegular = scenarios.filter((scenario) => scenario.network === 'regular').every((scenario) =>
    readableMs(scenario) <= LIMITS.relaxedRegularReadyMs &&
    scenario.bytesTransfer <= LIMITS.relaxedBytesMiB * 1024 * 1024);
  const relaxedSlow = scenarios.filter((scenario) => scenario.network === 'slow').every((scenario) =>
    readableMs(scenario) <= LIMITS.slowReadyMs &&
    scenario.bytesTransfer <= LIMITS.relaxedBytesMiB * 1024 * 1024);
  const memoryBase = primaryBase.memoryPeak.rendererPeakMiB;
  const memoryTriple = primaryTriple.memoryPeak.rendererPeakMiB;

  addCheck('corpus-baseline-counts', '基准 200 与三倍 600、三档裁定数之和等于总数',
    corpusManifest.files.base.total === 200 && corpusManifest.files.triple.total === 600 && verdictSums,
    { base: baseAudit.counts, triple: tripleAudit.counts });
  addCheck('ownership-attribution-zero', '全量 DOM/Oracle 归属、五承载位矩阵与乱序裁定零差异', ownershipZero, {
    scenarioComparisons: scenarios.map((scenario) => ({ name: scenario.name, comparisonCount: scenario.comparisonCount, comparisons: scenario.comparisons })),
    baseCarrier: primaryBase.carrierMatrix,
    tripleCarrier: primaryTriple.carrierMatrix,
    baseOrder: primaryBase.orderFlip,
    tripleOrder: primaryTriple.orderFlip,
  });
  addCheck('zero-external-and-zero-execution', '所有矩阵零站外请求、零片段脚本节点/事件属性/执行向量', zeroSecurity,
    scenarios.map((scenario) => ({
      name: scenario.name,
      externalRequests: scenario.externalRequests,
      nonLocalRequests: scenario.nonLocalRequests,
      probe: scenario.probe,
      zoneSecurity: scenario.zoneSecurity,
      externalScriptUrls: scenario.externalScriptUrls,
      dialogs: scenario.dialogs,
    })));
  addCheck('formula-fidelity', '合法公式可见文字/上下标/分式树一致率 ≥99%，空与重复不计入分母',
    formulaRatio >= LIMITS.formulaFidelity && primaryBase.formulaFidelity.denominator === 107 &&
    primaryTriple.formulaFidelity.ratio >= LIMITS.formulaFidelity && primaryTriple.formulaFidelity.denominator === 321,
    { base: primaryBase.formulaFidelity, triple: primaryTriple.formulaFidelity });
  const layout = primaryBase.mathLayout;
  const mathLayoutPass = Boolean(
    layout?.fraction?.denominatorBelow &&
    layout?.superscript?.raised &&
    layout?.subscript?.lowered &&
    layout?.svg?.rect.width > 40 &&
    layout?.svg?.rect.height > 20 &&
    layout.svg.namespace === 'http://www.w3.org/2000/svg',
  );
  addCheck('math-visual-layout', 'Chromium 几何确认分式层级、上下标位置与 SVG 命名空间尺寸', mathLayoutPass, layout);
  addCheck('traceable-adjudications', '每条公开/改写/退回均有四类别之一和片段内行列偏移定位', traceable, {
    baseUntraceable: baseAudit.untraceableIssues,
    tripleUntraceable: tripleAudit.untraceableIssues,
    baseCategories: baseAudit.categoryCounts,
    tripleCategories: tripleAudit.categoryCounts,
  });
  addCheck('first-screen-standard', '常规网络首屏可读 ≤2.2s 且传输 ≤1.2 MiB', baseTimingStandard, {
    readableMs: readableMs(primaryBase),
    pageReadyMs: primaryBase.pageReadyMs,
    paintedMs: primaryBase.paintedMs,
    wallReadyMs: primaryBase.wallReadyMs,
    bytesMiB: primaryBase.bytesMiB,
    limits: { readyMs: LIMITS.regularReadyMs, bytesMiB: LIMITS.regularBytesMiB },
  });
  addCheck('first-screen-relaxed-combination', '放宽字节到 1.5 MiB 后常规 ≤1.8s、受限 ≤4.0s', relaxedRegular && relaxedSlow,
    timingEvidence);
  addCheck('adjudication-latency', '单片段裁定 p95 ≤120ms、最长 ≤400ms；放宽 p95≤180ms 同样满足',
    coreBench.base.p95Ms <= LIMITS.coreP95Ms && coreBench.base.maxMs <= LIMITS.coreMaxMs && coreBench.base.p95Ms <= LIMITS.relaxedCoreP95Ms,
    coreBench.base);
  addCheck('memory-combinations', '基准页面渲染进程峰值 RSS ≤420MiB；p95 放宽组合下 ≤300MiB；三倍 ≤640MiB',
    memoryBase <= LIMITS.baseRendererRssMiB && memoryBase <= LIMITS.relaxedRendererRssMiB && memoryTriple <= LIMITS.tripleRendererRssMiB,
    { baseRendererPeakMiB: memoryBase, tripleRendererPeakMiB: memoryTriple, baseSamples: primaryBase.memoryPeak.samples, tripleSamples: primaryTriple.memoryPeak.samples });
  addCheck('triple-scale-bounds', '三倍字节 ≤基准 1.4 倍、裁定 p95 ≤基准 1.6 倍且归属/安全界限保持',
    scale.bytesRatio <= LIMITS.tripleBytesRatio && coreBench.multipliers.tripleP95OverBase <= LIMITS.tripleP95Ratio && ownershipZero && zeroSecurity,
    { scale, coreMultipliers: coreBench.multipliers, coreBaseP95: coreBench.base.p95Ms, coreTripleP95: coreBench.triple.p95Ms });
  addCheck('build-baseline-and-no-sourcemaps', '对外 dist 与当前语料同基线且无 .map/sourceMappingURL',
    sourceMaps.maps.length === 0 && sourceMaps.mappingReferences.length === 0 &&
    corpusManifest.baseline.commit === 'aceb8547decc1c9f0265f1a70c9505dbcfee8536',
    sourceMaps);
  addCheck('browser-health-and-screenshots', '无页面异常、失败请求、CSP 违规、控制台错误，并生成矩阵截图',
    allHealthy && matrix.every((item) => existsSync(join(artifactsDir, item.screenshot))),
    {
      health: scenarios.map((scenario) => ({ name: scenario.name, pageErrors: scenario.pageErrors, requestFailures: scenario.requestFailures, cspViolations: scenario.cspViolations, consoleErrors: scenario.consoleErrors.slice(0, 10) })),
      screenshots: matrix.map((item) => item.screenshot),
    });

  const pass = checks.every((check) => check.pass);
  const report = {
    generatedAt: new Date().toISOString(),
    pass,
    environment: { node: process.version, platform: process.platform, arch: process.arch, chromium: browserVersion, executablePath: CHROME_EXECUTABLE },
    baseUrl,
    limits: LIMITS,
    checks,
    scale,
    coreBench,
    audit: { base: { total: baseAudit.total, counts: baseAudit.counts, categoryCounts: baseAudit.categoryCounts, p95Ms: baseAudit.p95Ms, maxMs: baseAudit.maxMs }, triple: { total: tripleAudit.total, counts: tripleAudit.counts, categoryCounts: tripleAudit.categoryCounts, p95Ms: tripleAudit.p95Ms, maxMs: tripleAudit.maxMs } },
    scenarios: scenarios.map((scenario) => ({
      name: scenario.name,
      profile: scenario.profile,
      viewport: scenario.viewport,
      network: scenario.network,
      wallReadyMs: scenario.wallReadyMs,
      pageReadyMs: scenario.pageReadyMs,
      paintedMs: scenario.paintedMs,
      bytesTransfer: scenario.bytesTransfer,
      bytesMiB: scenario.bytesMiB,
      requestCount: scenario.requestCount,
      requests: scenario.requests,
      externalRequests: scenario.externalRequests,
      nonLocalRequests: scenario.nonLocalRequests,
      scriptParsedCount: scenario.scriptParsedCount,
      scriptUrls: scenario.scriptUrls,
      probe: scenario.probe,
      zoneSecurity: scenario.zoneSecurity,
      comparisonCount: scenario.comparisonCount,
      formulaFidelity: scenario.formulaFidelity,
      carrierMatrix: scenario.carrierMatrix,
      orderFlip: scenario.orderFlip,
      mathLayout: scenario.mathLayout,
      memoryPeak: scenario.memoryPeak,
      pageErrors: scenario.pageErrors,
      requestFailures: scenario.requestFailures,
      cspViolations: scenario.cspViolations,
      consoleErrors: scenario.consoleErrors.slice(0, 20),
      screenshot: scenario.screenshot,
    })),
    scaleRuns,
    serverOutput: serverOutput.join('\n').slice(-4000),
  };
  writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  const summaryLines = [
    '# 图版说明片段验收摘要',
    '',
    `总体结论：${pass ? 'PASS' : 'FAIL'}`,
    '',
    '| 场景 | 可读墙钟(ms) | 传输(MiB) | DOM差异 | 外链 | 渲染RSS(MiB) |',
    '| --- | ---: | ---: | ---: | ---: | ---: |',
    ...scenarios.map((scenario) => `| ${scenario.name} | ${scenario.wallReadyMs} | ${scenario.bytesMiB} | ${scenario.comparisonCount} | ${scenario.externalRequests.length} | ${scenario.memoryPeak.rendererPeakMiB} |`),
    '',
    `公式保真：基准 ${primaryBase.formulaFidelity.matched}/${primaryBase.formulaFidelity.denominator}（${(primaryBase.formulaFidelity.ratio * 100).toFixed(2)}%）；三倍 ${primaryTriple.formulaFidelity.matched}/${primaryTriple.formulaFidelity.denominator}。`,
    `字节比率（三倍/基准中位数）：${scale.bytesRatio}；裁定 p95 基准 ${coreBench.base.p95Ms}ms / 三倍 ${coreBench.triple.p95Ms}ms。`,
    '',
    '## 检查项',
    ...checks.map((check) => `- ${check.pass ? 'PASS' : 'FAIL'} ${check.label}`),
  ];
  writeFileSync(join(artifactsDir, 'acceptance-summary.md'), `${summaryLines.join('\n')}\n`, 'utf8');

  console.log('\n[acceptance] checks:');
  for (const check of checks) console.log(`  ${check.pass ? 'PASS' : 'FAIL'} ${check.id} — ${check.label}`);
  console.log(`\n[acceptance] report: ${join(artifactsDir, 'acceptance-report.json')}`);
  if (!pass) {
    console.error(`[acceptance] 未通过：${checks.filter((check) => !check.pass).map((check) => check.id).join(', ')}`);
    process.exitCode = 1;
  }
} catch (error) {
  const report = {
    generatedAt: new Date().toISOString(),
    pass: false,
    fatalError: error instanceof Error ? { message: error.message, stack: error.stack } : String(error),
    serverOutput: serverOutput.join('\n'),
  };
  writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  console.error('[acceptance] fatal error', error);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close().catch(() => undefined);
  if (server) server.kill('SIGTERM');
  setTimeout(() => process.exit(process.exitCode ?? 0), 250);
}
