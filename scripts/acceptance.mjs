import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
import net from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const artifacts = join(root, 'artifacts');
const screenshots = join(artifacts, 'screenshots');
mkdirSync(screenshots, { recursive: true });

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

function readJson(path) {
  return JSON.parse(readFileSync(join(root, path), 'utf8'));
}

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
  for (let attempt = 0; attempt < 160; attempt += 1) {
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
        renderers: renderers.map((row) => ({ pid: row.pid, rssMiB: Number((row.rssKb / 1024).toFixed(2)) })),
      });
    } catch {
      // Sampling is best-effort; the report records the observed peak.
    }
  }, 100);
  return {
    async stop() {
      stopped = true;
      clearInterval(timer);
      await sleep(260);
      return {
        rendererPeakMiB: Number(Math.max(0, ...samples.map((sample) => sample.rendererPeakMiB)).toFixed(2)),
        allChromePeakMiB: Number(Math.max(0, ...samples.map((sample) => sample.allChromePeakMiB)).toFixed(2)),
        samples: samples.slice(-10),
      };
    },
  };
}

function sameArray(left, right) {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function sameSet(left, right) {
  const a = [...new Set(left)].sort();
  const b = [...new Set(right)].sort();
  return sameArray(a, b);
}

function compactOracle(profile) {
  const oracle = readJson(`data/oracle/fragments-${profile}.oracle.json`);
  const map = {};
  for (const entry of oracle.entries) {
    map[entry.id] = {
      verdict: entry.expected.verdict,
      categories: entry.expected.categories,
      placements: Object.fromEntries(['editor', 'entry', 'embed'].map((placement) => [
        placement,
        {
          applicable: entry.expected[placement].applicable,
          visibleText: entry.expected[placement].visibleText,
          imageAlts: entry.expected[placement].imageAlts,
          linkTargets: entry.expected[placement].linkTargets,
        },
      ])),
    };
  }
  return map;
}

function compareCompact(compact, expected, options = {}) {
  const mismatches = [];
  const placements = ['editor', 'entry', 'embed'];
  for (const result of compact) {
    const want = expected[result.id];
    if (!want) {
      mismatches.push({ id: result.id, kind: 'missing-oracle' });
      continue;
    }
    if (result.verdict !== want.verdict) mismatches.push({ id: result.id, kind: 'verdict', actual: result.verdict, expected: want.verdict });
    if (!sameSet(result.categories, want.categories)) mismatches.push({ id: result.id, kind: 'categories', actual: result.categories, expected: want.categories });
    for (const placement of placements) {
      const actual = result.placements[placement];
      const expectedPlacement = want.placements[placement];
      if (actual.visibleText !== expectedPlacement.visibleText) {
        mismatches.push({ id: result.id, placement, kind: 'text', actual: actual.visibleText, expected: expectedPlacement.visibleText });
      }
      if (!sameArray(actual.imageAlts, expectedPlacement.imageAlts)) {
        mismatches.push({ id: result.id, placement, kind: 'alt', actual: actual.imageAlts, expected: expectedPlacement.imageAlts });
      }
      if (!sameArray(actual.linkTargets, expectedPlacement.linkTargets)) {
        mismatches.push({ id: result.id, placement, kind: 'link', actual: actual.linkTargets, expected: expectedPlacement.linkTargets });
      }
      if (options.checkApplicability !== false && actual.applicable !== expectedPlacement.applicable) {
        mismatches.push({ id: result.id, placement, kind: 'applicability', actual: actual.applicable, expected: expectedPlacement.applicable });
      }
    }
  }
  return mismatches;
}

function scenarioMatrix() {
  return [
    { name: 'base-desktop-regular', profile: 'base', viewport: { width: 1280, height: 800 }, network: 'regular', screenshot: 'base-desktop.png' },
    { name: 'base-tablet-regular', profile: 'base', viewport: { width: 820, height: 1180 }, network: 'regular', screenshot: 'base-tablet.png' },
    { name: 'base-desktop-restricted', profile: 'base', viewport: { width: 1280, height: 800 }, network: 'restricted' },
    { name: 'triple-desktop-regular', profile: 'triple', viewport: { width: 1280, height: 800 }, network: 'regular', screenshot: 'triple-desktop.png' },
    { name: 'triple-tablet-regular', profile: 'triple', viewport: { width: 820, height: 1180 }, network: 'regular', screenshot: 'triple-tablet.png' },
    { name: 'triple-desktop-restricted', profile: 'triple', viewport: { width: 1280, height: 800 }, network: 'restricted' },
  ];
}

async function runScenario(browser, browserCdp, baseUrl, options, expectedByProfile) {
  const context = await browser.newContext({
    viewport: options.viewport,
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    colorScheme: 'light',
  });
  const page = await context.newPage();
  const pageCdp = await context.newCDPSession(page);
  await pageCdp.send('Network.enable');
  if (options.network === 'restricted') {
    await pageCdp.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: 120,
      downloadThroughput: (2 * 1024 * 1024) / 8,
      uploadThroughput: (768 * 1024) / 8,
      connectionType: 'cellular3g',
    });
  }

  const externalRequests = [];
  const requestUrls = [];
  await context.route('**/*', async (route) => {
    const requestUrl = route.request().url();
    requestUrls.push(requestUrl);
    try {
      const parsed = new URL(requestUrl);
      if ((parsed.protocol === 'http:' || parsed.protocol === 'https:') && parsed.origin !== baseUrl) {
        externalRequests.push(requestUrl);
        await route.abort();
        return;
      }
    } catch {
      // Data and blob URLs are not external HTTP requests.
    }
    await route.continue();
  });

  await context.addInitScript(() => {
    const probe = { scriptNodes: 0, eventAttributes: 0, dialogs: 0 };
    window.__SECURITY_PROBE__ = probe;
    const originalAlert = window.alert;
    window.alert = (...args) => {
      probe.dialogs += 1;
      return originalAlert?.apply(window, args);
    };
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if (record.type === 'attributes' && record.attributeName && /^on[a-z]/i.test(record.attributeName)) {
          probe.eventAttributes += 1;
        }
        for (const node of record.addedNodes) {
          if (node.nodeType !== 1) continue;
          const element = node;
          if (element.tagName === 'SCRIPT') probe.scriptNodes += 1;
          element.querySelectorAll?.('script').forEach(() => { probe.scriptNodes += 1; });
          for (const attribute of Array.from(element.attributes ?? [])) {
            if (/^on[a-z]/i.test(attribute.name)) probe.eventAttributes += 1;
          }
        }
      }
    });
    observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true });
  });

  const memory = startMemorySampler(browserCdp);
  const started = performance.now();
  const url = `${baseUrl}/?scale=${options.profile}`;
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(() => document.documentElement.dataset.ready === 'true', null, { timeout: 120000 });
  const wallReadyMs = Number((performance.now() - started).toFixed(2));
  const snapshot = await page.evaluate(() => window.__SPECIES_DESK__.snapshot());
  const compact = await page.evaluate(() => window.__SPECIES_DESK__.getCompactResults());
  const compactMismatches = compareCompact(compact, expectedByProfile[options.profile]);
  const matrix = await page.evaluate(() => window.__SPECIES_DESK__.runPlacementMatrix());
  const securityProbe = await page.evaluate(() => window.__SECURITY_PROBE__);
  const memoryPeak = await memory.stop();

  if (options.screenshot) {
    await page.screenshot({ path: join(screenshots, options.screenshot), fullPage: false });
  }

  const counts = snapshot.counts;
  const scenario = {
    name: options.name,
    profile: options.profile,
    viewport: options.viewport,
    network: options.network,
    wallReadyMs,
    total: snapshot.total,
    counts,
    returned: snapshot.returned,
    releasePlusReturned: snapshot.releasePlusReturned,
    p95AdjudicationMs: snapshot.p95AdjudicationMs,
    maxAdjudicationMs: snapshot.maxAdjudicationMs,
    domMismatchCount: snapshot.domMismatchCount,
    placementMatrix: {
      tested: matrix.tested,
      mismatches: matrix.mismatches.length,
      sampleMismatches: matrix.mismatches.slice(0, 5),
      security: matrix.security,
    },
    compactMismatches: compactMismatches.length,
    sampleCompactMismatches: compactMismatches.slice(0, 5),
    externalRequests,
    securityProbe,
    memoryPeak,
    bytesTransfer: null,
    requestCount: requestUrls.length,
  };
  await context.close();
  console.log(`[acceptance] ${scenario.name}: total=${scenario.total} verdicts=${JSON.stringify(counts)} p95=${scenario.p95AdjudicationMs}ms rss=${scenario.memoryPeak.rendererPeakMiB}MiB external=${scenario.externalRequests.length} matrixMismatch=${scenario.placementMatrix.mismatches} compactMismatch=${scenario.compactMismatches} ready=${scenario.wallReadyMs}ms`);
  return scenario;
}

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

  const pathProbes = [
    { path: '/data/fragments-base.json', expected: 200 },
    { path: '/data/build-manifest.json', expected: 200 },
    { path: '/data/oracle/fragments-base.oracle.json', expected: 404 },
    { path: '/src/core/sanitize.ts', expected: 404 },
    { path: '/scripts/serve.mjs', expected: 404 },
    { path: '/.git/config', expected: 404 },
  ];
  const pathBoundary = [];
  for (const probe of pathProbes) {
    const response = await fetch(`${baseUrl}${probe.path}`, { redirect: 'manual' });
    pathBoundary.push({ ...probe, actual: response.status, pass: response.status === probe.expected });
  }

  if (!CHROME_EXECUTABLE) throw new Error('未找到 Chromium 可执行文件');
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

  const expectedByProfile = {
    base: compactOracle('base'),
    triple: compactOracle('triple'),
  };
  const scenarios = [];
  for (const options of scenarioMatrix()) {
    scenarios.push(await runScenario(browser, browserCdp, baseUrl, options, expectedByProfile));
  }

  const primaryBase = scenarios.find((scenario) => scenario.name === 'base-desktop-regular');
  const primaryTriple = scenarios.find((scenario) => scenario.name === 'triple-desktop-regular');
  const restrictedScenarios = scenarios.filter((scenario) => scenario.network === 'restricted');

  const depthContext = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: 'zh-CN' });
  const depthPage = await depthContext.newPage();
  await depthPage.goto(`${baseUrl}/?scale=triple`, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await depthPage.waitForFunction(() => document.documentElement.dataset.ready === 'true', null, { timeout: 120000 });
  const depthBefore = await depthPage.evaluate(() => window.__SPECIES_DESK__.snapshot());
  const depthTight = await depthPage.evaluate(() => window.__SPECIES_DESK__.setDepthLimit(3));
  const depthCompact = await depthPage.evaluate(() => window.__SPECIES_DESK__.getCompactResults());
  const depthMatrix = await depthPage.evaluate(() => window.__SPECIES_DESK__.runPlacementMatrix());
  const depthMismatches = compareCompact(depthCompact, expectedByProfile.triple, { checkApplicability: false });
  await depthContext.close();

  const distAudit = readJson('artifacts/dist-audit.json');
  const coreBench = readJson('artifacts/core-bench.json');
  const audit = readJson('artifacts/audit-report.json');
  const depthVerdictFlips = Object.entries(depthBefore.counts).some(([verdict, count]) => depthTight.counts[verdict] !== count);
  const depthChecks = {
    verdictCountsUnchanged: !depthVerdictFlips,
    textAltLinkUnchanged: depthMismatches.length === 0,
    matrixMismatches: depthMatrix.mismatches.length,
    counts: depthTight.counts,
  };

  const baseMemory = primaryBase.memoryPeak.rendererPeakMiB;
  const tripleMemory = primaryTriple.memoryPeak.rendererPeakMiB;
  const baseP95 = primaryBase.p95AdjudicationMs;
  const tripleP95 = primaryTriple.p95AdjudicationMs;
  const checks = {
    baseOracleZeroMismatch: primaryBase.compactMismatches === 0,
    tripleOracleZeroMismatch: primaryTriple.compactMismatches === 0,
    allScenariosOracleZeroMismatch: scenarios.every((scenario) => scenario.compactMismatches === 0),
    allScenariosMatrixZeroMismatch: scenarios.every((scenario) => scenario.placementMatrix.mismatches === 0),
    allScenariosDomZeroMismatch: scenarios.every((scenario) => scenario.domMismatchCount === 0),
    zeroExternalRequests: scenarios.every((scenario) => scenario.externalRequests.length === 0 && scenario.placementMatrix.security.externalUrls.length === 0),
    zeroScriptExecution: scenarios.every((scenario) => scenario.securityProbe.scriptNodes === 0 && scenario.securityProbe.dialogs === 0),
    zeroEventAttributes: scenarios.every((scenario) => scenario.securityProbe.eventAttributes === 0 && scenario.placementMatrix.security.eventAttributes === 0),
    restrictedNetworkStillSafe: restrictedScenarios.every((scenario) => scenario.externalRequests.length === 0 && scenario.compactMismatches === 0),
    countsConserved: scenarios.every((scenario) => scenario.releasePlusReturned === scenario.total),
    baseP95Within120: baseP95 <= 120,
    tripleP95Within120: tripleP95 <= 120,
    baseP95Within60: baseP95 <= 60,
    tripleP95Within60: tripleP95 <= 60,
    baseMemoryWithin384: baseMemory <= 384,
    tripleMemoryWithin384: tripleMemory <= 384,
    baseMemoryWithin512: baseMemory <= 512,
    tripleMemoryWithin512: tripleMemory <= 512,
    bothPerformanceCombinations: (baseP95 <= 120 && baseMemory <= 384 && tripleP95 <= 120 && tripleMemory <= 384)
      && (baseP95 <= 60 && baseMemory <= 512 && tripleP95 <= 60 && tripleMemory <= 512),
    distHasZeroInternalLeak: distAudit.checks.zeroSourceMaps && distAudit.checks.zeroMappingReferences && distAudit.checks.zeroInternalLeaks,
    publicInternalPathBoundary: pathBoundary.every((probe) => probe.pass),
    auditZeroMismatch: audit.checks.zeroVerdictMismatch && audit.checks.zeroPlacementMismatch,
    auditLegalFalseRejectsWithinTwo: audit.checks.legalFalseRejectsWithinTwo,
    auditAdversarialCovered: audit.checks.adversarialCovered,
    depthTighteningOnlyPlacement: depthChecks.verdictCountsUnchanged && depthChecks.textAltLinkUnchanged && depthChecks.matrixMismatches === 0,
    coreBenchCombination: coreBench.combinations['120ms/384MiB'],
  };

  const pass = Object.values(checks).every(Boolean);
  const report = {
    generatedAt: new Date().toISOString(),
    pass,
    environment: {
      node: process.version,
      platform: process.platform,
      arch: process.arch,
      chromium: browserVersion,
      chromeExecutable: CHROME_EXECUTABLE,
      baseUrl,
    },
    limits: {
      p95Ms: 120,
      p95RelaxedMs: 60,
      peakRssMiB: 384,
      peakRssRelaxedMiB: 512,
    },
    checks,
    scenarios,
    primary: {
      base: {
        total: primaryBase.total,
        counts: primaryBase.counts,
        p95Ms: baseP95,
        maxMs: primaryBase.maxAdjudicationMs,
        rendererPeakMiB: baseMemory,
      },
      triple: {
        total: primaryTriple.total,
        counts: primaryTriple.counts,
        p95Ms: tripleP95,
        maxMs: primaryTriple.maxAdjudicationMs,
        rendererPeakMiB: tripleMemory,
      },
    },
    depthTightening: depthChecks,
    distAudit,
    pathBoundary,
    coreBench,
    auditSummary: audit.profiles,
  };
  writeFileSync(join(artifacts, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  const markdown = [
    '# 验收报告',
    '',
    `结论：**${pass ? '通过' : '未通过'}**`,
    '',
    '| 场景 | 片段 | 可发布/需改写/退回 | p95 (ms) | 渲染进程峰值 RSS (MiB) | 外联 | 矩阵不一致 | 口径不一致 |',
    '| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |',
    ...scenarios.map((scenario) => `| ${scenario.name} | ${scenario.total} | ${scenario.counts.release}/${scenario.counts.rewrite}/${scenario.counts.reject} | ${scenario.p95AdjudicationMs} | ${scenario.memoryPeak.rendererPeakMiB} | ${scenario.externalRequests.length} | ${scenario.placementMatrix.mismatches} | ${scenario.compactMismatches} |`),
    '',
    `深度上限收紧 3 层：裁定计数不变=${depthChecks.verdictCountsUnchanged}，文字/替代文本/链接不变=${depthChecks.textAltLinkUnchanged}，矩阵不一致=${depthChecks.matrixMismatches}。`,
    '',
    `公开产物：source map ${distAudit.sourceMaps.length} 个，映射引用 ${distAudit.mappingReferences.length} 条，内部线索 ${distAudit.internalLeaks.length} 条。`,
    '',
    `核心审计：合法误退 ${audit.profiles.base.legalFalseRejects}/${audit.profiles.triple.legalFalseRejects}，不可发布漏放 ${audit.profiles.base.adversarialMisses}/${audit.profiles.triple.adversarialMisses}，乱序翻转 ${audit.profiles.base.orderFlips}/${audit.profiles.triple.orderFlips}。`,
  ].join('\n');
  writeFileSync(join(artifacts, 'acceptance-report.md'), `${markdown}\n`, 'utf8');

  console.log(`[acceptance] pass=${pass}`);
  if (!pass) {
    console.log(JSON.stringify(checks, null, 2));
    process.exitCode = 1;
  }
} catch (error) {
  if (serverOutput.length > 0) console.error(`[serve log]\n${serverOutput.join('')}`);
  throw error;
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server) {
    server.kill('SIGTERM');
    await sleep(150);
  }
}
