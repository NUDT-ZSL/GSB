import assert from 'node:assert/strict';
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { spawn } from 'node:child_process';
import net from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const artifactsDir = join(root, 'artifacts');
mkdirSync(artifactsDir, { recursive: true });

const LIMITS = {
  firstScreenBytes: 900 * 1024,
  ttiRegularMs: 2400,
  ttiSlowMs: 4500,
  bytesScaleRatio: 1.8,
  ttiScaleRatio: 1.4,
  coreP95Ms: 40,
  coreMaxMs: 180,
  browserRssMiB: 512,
  legalFalseRejectRatio: 0.05,
};

const CHROME_FALLBACK = '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const EXTRA_LIB_DIR = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      const response = await fetch(baseUrl + '/', { signal: AbortSignal.timeout(1000) });
      if (response.ok) return;
    } catch {
      await sleep(100);
    }
  }
  throw new Error('静态服务未在预期时间内启动');
}

function loadOracle(profile) {
  return JSON.parse(readFileSync(join(root, `data/oracle/math-corpus-${profile}.json`), 'utf8'));
}

function deepCompare(actual, expected) {
  try {
    assert.deepStrictEqual(actual, expected);
    return null;
  } catch (error) {
    return error.message.split('\n').slice(0, 18).join('\n');
  }
}

function readProcessRssKb(pid) {
  try {
    const status = readFileSync(`/proc/${pid}/status`, 'utf8');
    const rssMatch = /^VmRSS:\s+(\d+)\s+kB/m.exec(status);
    return rssMatch ? Number(rssMatch[1]) : 0;
  } catch {
    return 0;
  }
}

function sampleChromiumMemory(ownedProcesses) {
  const processes = ownedProcesses.map((process) => ({
    pid: process.id,
    type: process.type,
    rssKb: readProcessRssKb(process.id),
  })).filter((process) => process.rssKb > 0);
  const rendererProcesses = processes.filter((process) => process.type === 'renderer');
  const heaviestRenderer = [...rendererProcesses].sort((left, right) => right.rssKb - left.rssKb)[0] ?? null;
  const rendererPeakMiB = Number(((heaviestRenderer?.rssKb ?? 0) / 1024).toFixed(2));
  const allChromeMiB = Number((processes.reduce((sum, process) => sum + process.rssKb, 0) / 1024).toFixed(2));
  return {
    rendererPeakMiB,
    rendererPid: heaviestRenderer?.pid ?? null,
    rendererRows: rendererProcesses
      .map((process) => ({ pid: process.pid, rssMiB: Number((process.rssKb / 1024).toFixed(2)) }))
      .sort((left, right) => right.rssMiB - left.rssMiB),
    allChromeMiB,
    processCount: processes.length,
    rendererCount: rendererProcesses.length,
  };
}

async function sampleMemoryPeak(browserCdp, durationMs = 700) {
  const samples = [];
  const deadline = Date.now() + durationMs;
  while (Date.now() < deadline) {
    const { processInfo } = await browserCdp.send('SystemInfo.getProcessInfo');
    samples.push(sampleChromiumMemory(processInfo));
    await sleep(120);
  }
  return {
    rendererPeakMiB: Math.max(...samples.map((sample) => sample.rendererPeakMiB)),
    allChromePeakMiB: Math.max(...samples.map((sample) => sample.allChromeMiB)),
    samples,
  };
}

async function runScenario(browser, baseUrl, options) {
  const oracle = loadOracle(options.profile);
  const context = await browser.newContext({
    viewport: options.viewport,
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    colorScheme: 'light',
  });
  const page = await context.newPage();
  const requests = [];
  const requestFailures = [];
  const consoleErrors = [];
  const pageErrors = [];
  const scriptParsed = [];
  const cspViolations = [];

  page.on('request', (request) => {
    requests.push({ url: request.url(), resourceType: request.resourceType(), method: request.method() });
  });
  page.on('requestfailed', (request) => {
    requestFailures.push({ url: request.url(), errorText: request.failure()?.errorText ?? 'unknown' });
  });
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  page.on('pageerror', (error) => pageErrors.push(error.message));

  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  await cdp.send('Debugger.enable');
  cdp.on('Debugger.scriptParsed', (event) => scriptParsed.push({ url: event.url, scriptId: event.scriptId }));
  await cdp.send('Security.enable').catch(() => undefined);
  cdp.on('Security.securityPolicyViolation', (event) => cspViolations.push(event));
  await cdp.send(
    'Network.emulateNetworkConditions',
    options.network === 'slow'
      ? { offline: false, latency: 150, downloadThroughput: 64 * 1024, uploadThroughput: 64 * 1024 }
      : { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 },
  );

  const gotoStartedAt = Date.now();
  await page.goto(`${baseUrl}/?profile=${options.profile}`, { waitUntil: 'domcontentloaded', timeout: 20000 });
  await page.waitForFunction(
    () => Boolean(window.__MATH_WORKBOOK__?.snapshot().total) && document.querySelector('.app-shell')?.dataset.ready === 'true',
    null,
    { timeout: 20000 },
  );
  await page.waitForFunction(() => document.querySelector('.app-shell')?.dataset.painted === 'true', null, { timeout: 5000 }).catch(() => undefined);
  await page.waitForLoadState('load', { timeout: 10000 }).catch(() => undefined);
  await sleep(250);
  const wallReadyMs = Date.now() - gotoStartedAt;

  const metrics = await page.evaluate(() => {
    const api = window.__MATH_WORKBOOK__;
    const snapshot = api.snapshot();
    const navigation = performance.getEntriesByType('navigation')[0];
    const resources = performance.getEntriesByType('resource').map((entry) => ({
      name: entry.name,
      initiatorType: entry.initiatorType,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
      durationMs: Number(entry.duration.toFixed(2)),
    }));
    const bytesTransfer = (navigation?.transferSize ?? 0) + resources.reduce((sum, entry) => sum + entry.transferSize, 0);
    const bytesEncoded = (navigation?.encodedBodySize ?? 0) + resources.reduce((sum, entry) => sum + entry.encodedBodySize, 0);
    return { snapshot, readyAtMs: snapshot.readyAtMs, paintedAtMs: snapshot.paintedAtMs, bytesTransfer, bytesEncoded, resources };
  });

  let contentComparisons = [];
  let locationReport = null;
  if (options.compare) {
    const ids = oracle.entries.map((entry) => entry.id);
    const cards = await page.evaluate((cardIds) => cardIds.map((id) => window.__MATH_WORKBOOK__.getCardTree(id)), ids);
    const cardById = new Map(cards.map((card) => [card.id, card]));
    for (const entry of oracle.entries) {
      const card = cardById.get(entry.id);
      if (!card) {
        contentComparisons.push({ id: entry.id, mismatch: 'DOM 卡片缺失' });
        continue;
      }
      if (entry.oracle.verdict === 'accepted') {
        const expectedLinks = [
          { role: 'question', href: entry.questionUrl, text: `题目编号 ${entry.questionNumber}` },
          { role: 'analysis', href: entry.analysisUrl, text: '解析去向' },
          { role: 'source', href: entry.sourceUrl, text: '题库来源' },
        ];
        for (const expected of expectedLinks) {
          const actual = card.headerLinks.find((link) => link.role === expected.role);
          if (!actual || actual.href !== expected.href || actual.text !== expected.text) {
            contentComparisons.push({ id: entry.id, mismatch: `链接不一致 ${expected.role}`, expected, actual });
          }
        }
        for (const expectedBlock of entry.oracle.blockTrees ?? []) {
          const actualBlock = card.blocks.find((block) => block.id === expectedBlock.id);
          if (!actualBlock) {
            contentComparisons.push({ id: entry.id, blockId: expectedBlock.id, mismatch: '渲染块缺失' });
            continue;
          }
          const mismatch = deepCompare(actualBlock.tree, expectedBlock.tree);
          if (mismatch) contentComparisons.push({ id: entry.id, blockId: expectedBlock.id, mismatch });
        }
      }
    }
    locationReport = await page.evaluate(() => window.__MATH_WORKBOOK__.getReport());
  }

  const probe = await page.evaluate(() => window.__MATH_WORKBOOK__.getDomProbe());
  if (options.screenshot) {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: join(artifactsDir, options.screenshot), fullPage: false });
  }
  let memoryBefore = null;
  let memoryAfter = null;
  if (options.memory) memoryBefore = await sampleMemoryPeak(options.browserCdp, 650);

  let shuffleSnapshot = null;
  if (options.shuffle) {
    shuffleSnapshot = await page.evaluate(async () => {
      const data = await fetch('/data/entries-240.json', { cache: 'no-store' }).then((response) => response.json());
      const reversed = [...data.entries].reverse();
      return window.__MATH_WORKBOOK__.loadEntries(reversed);
    });
    await sleep(300);
    if (options.memory) memoryAfter = await sampleMemoryPeak(options.browserCdp, 650);
  }

  const origin = new URL(baseUrl).origin;
  const externalRequests = requests.filter((request) => {
    try {
      const url = new URL(request.url);
      return (url.protocol === 'http:' || url.protocol === 'https:') && url.origin !== origin;
    } catch {
      return true;
    }
  });
  const localRequestHosts = Array.from(new Set(requests.map((request) => {
    try {
      return new URL(request.url).host;
    } catch {
      return 'non-http';
    }
  })));
  const externalScriptUrls = scriptParsed.filter((script) => {
    if (!script.url) return false;
    try {
      return new URL(script.url).origin !== origin;
    } catch {
      return true;
    }
  });

  const locationIssues = [];
  if (locationReport) {
    for (const card of locationReport.cards ?? []) {
      if (card.verdict === 'rejected') {
        if (!Array.isArray(card.issues) || card.issues.length === 0) locationIssues.push({ id: card.id, reason: '退回无依据' });
        for (const issue of card.issues ?? []) {
          const location = issue.location ?? {};
          if (!issue.code || !issue.category || !issue.providerHint || location.start < 0 || location.end < location.start || !location.field || location.line < 1) {
            locationIssues.push({ id: card.id, reason: '定位不完整', issue });
          }
        }
      }
    }
  }

  await context.close();

  return {
    name: options.name,
    profile: options.profile,
    viewport: options.viewport,
    network: options.network,
    wallReadyMs,
    interactiveMs: Number(metrics.readyAtMs.toFixed(2)),
    paintedMs: Number(metrics.paintedAtMs.toFixed(2)),
    bytesTransfer: metrics.bytesTransfer,
    bytesEncoded: metrics.bytesEncoded,
    bytesKiB: Number((metrics.bytesTransfer / 1024).toFixed(2)),
    snapshot: metrics.snapshot,
    resources: metrics.resources,
    requestCount: requests.length,
    requestFailures,
    externalRequests,
    localRequestHosts,
    consoleErrors,
    pageErrors,
    cspViolations,
    scriptParsedCount: scriptParsed.length,
    scriptUrls: scriptParsed.map((script) => script.url).filter(Boolean),
    externalScriptUrls,
    probe,
    contentMismatchCount: contentComparisons.length,
    contentComparisons: contentComparisons.slice(0, 20),
    locationIssueCount: locationIssues.length,
    locationIssues: locationIssues.slice(0, 20),
    memoryBefore,
    memoryAfter,
    memoryRendererPeakMiB: Math.max(memoryBefore?.rendererPeakMiB ?? 0, memoryAfter?.rendererPeakMiB ?? 0),
    memoryAllChromePeakMiB: Math.max(memoryBefore?.allChromePeakMiB ?? 0, memoryAfter?.allChromePeakMiB ?? 0),
    memoryPeakMiB: Math.max(memoryBefore?.rendererPeakMiB ?? 0, memoryAfter?.rendererPeakMiB ?? 0),
    shuffleSnapshot,
    screenshot: options.screenshot ?? null,
  };
}

function median(values) {
  const sorted = [...values].sort((left, right) => left - right);
  return sorted[Math.floor(sorted.length / 2)] ?? 0;
}

async function main() {
  const port = await getFreePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const serverEnv = { ...process.env, PORT: String(port) };
  if (existsSync(EXTRA_LIB_DIR)) {
    serverEnv.LD_LIBRARY_PATH = [EXTRA_LIB_DIR, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':');
  }
  serverEnv.HOME = '/home/liang';
  const server = spawn(process.execPath, ['scripts/serve.mjs'], { cwd: root, env: serverEnv, stdio: ['ignore', 'pipe', 'pipe'] });
  let serverOutput = '';
  server.stdout.on('data', (chunk) => { serverOutput += chunk.toString(); });
  server.stderr.on('data', (chunk) => { serverOutput += chunk.toString(); });

  const checks = [];
  const addCheck = (id, label, pass, details = {}) => checks.push({ id, label, pass: Boolean(pass), details });
  let browser;

  try {
    await waitForServer(baseUrl);
    const launchEnv = { ...process.env };
    if (existsSync(EXTRA_LIB_DIR)) {
      launchEnv.LD_LIBRARY_PATH = [EXTRA_LIB_DIR, launchEnv.LD_LIBRARY_PATH].filter(Boolean).join(':');
    }
    launchEnv.HOME = '/home/liang';
    browser = await chromium.launch({
      headless: true,
      executablePath: existsSync(CHROME_FALLBACK) ? CHROME_FALLBACK : undefined,
      env: launchEnv,
      args: [
        '--no-sandbox',
        '--disable-dev-shm-usage',
        '--disable-gpu',
        '--disable-background-networking',
        '--disable-sync',
        '--no-first-run',
        '--no-default-browser-check',
      ],
    });

    const browserVersion = browser.version();
    const browserCdp = await browser.newBrowserCDPSession();
    const scenarios = [];
    const matrix = [
      { name: '240-desktop-regular', profile: '240', viewport: { width: 1280, height: 800 }, network: 'regular', compare: true, memory: true, shuffle: true, screenshot: 'workbook-240-desktop-regular.png' },
      { name: '240-desktop-slow', profile: '240', viewport: { width: 1280, height: 800 }, network: 'slow', compare: true, screenshot: 'workbook-240-desktop-slow.png' },
      { name: '240-tablet-regular', profile: '240', viewport: { width: 820, height: 1180 }, network: 'regular', compare: true, screenshot: 'workbook-240-tablet-regular.png' },
      { name: '240-tablet-slow', profile: '240', viewport: { width: 820, height: 1180 }, network: 'slow', compare: true, screenshot: 'workbook-240-tablet-slow.png' },
      { name: '060-desktop-regular', profile: '060', viewport: { width: 1280, height: 800 }, network: 'regular', compare: true, screenshot: 'workbook-060-desktop-regular.png' },
    ];

    for (const scenarioOptions of matrix) {
      const scenario = await runScenario(browser, baseUrl, { ...scenarioOptions, browserCdp });
      scenarios.push(scenario);
      console.log(`[acceptance] ${scenario.name}: ready=${scenario.interactiveMs}ms bytes=${scenario.bytesKiB}KiB mismatches=${scenario.contentMismatchCount} external=${scenario.externalRequests.length} rss=${scenario.memoryPeakMiB}MiB`);
    }

    const scaleRuns = { '060': [], '240': [] };
    for (const profile of ['060', '240']) {
      for (let run = 0; run < 3; run += 1) {
        const scenario = await runScenario(browser, baseUrl, {
          name: `scale-${profile}-${run + 1}`,
          profile,
          viewport: { width: 1280, height: 800 },
          network: 'regular',
          compare: false,
          browserCdp,
        });
        scaleRuns[profile].push({ interactiveMs: scenario.interactiveMs, bytesTransfer: scenario.bytesTransfer });
      }
    }
    const scale = {
      runs: scaleRuns,
      bytes60Median: median(scaleRuns['060'].map((run) => run.bytesTransfer)),
      bytes240Median: median(scaleRuns['240'].map((run) => run.bytesTransfer)),
      interactive60Median: median(scaleRuns['060'].map((run) => run.interactiveMs)),
      interactive240Median: median(scaleRuns['240'].map((run) => run.interactiveMs)),
    };
    scale.bytesRatio = Number((scale.bytes240Median / scale.bytes60Median).toFixed(4));
    scale.interactiveRatio = Number((scale.interactive240Median / scale.interactive60Median).toFixed(4));

    const selfCheck = JSON.parse(readFileSync(join(artifactsDir, 'generator-selfcheck.json'), 'utf8'));
    const coreBench = JSON.parse(readFileSync(join(artifactsDir, 'core-bench.json'), 'utf8'));
    const primary = scenarios[0];
    const selfCheckProfiles = selfCheck.profiles ?? selfCheck;

    addCheck('corpus-counts', '60/240 语料计数与 Oracle 一致',
      selfCheckProfiles['060'].total === 60 && selfCheckProfiles['240'].total === 240 &&
      selfCheckProfiles['060'].accepted === 42 && selfCheckProfiles['060'].rejected === 18 &&
      selfCheckProfiles['240'].accepted === 176 && selfCheckProfiles['240'].rejected === 64,
      selfCheck);

    addCheck('visible-content-and-links', '所有矩阵场景中采信条目 DOM 树与链接逐条一致',
      scenarios.every((scenario) => scenario.contentMismatchCount === 0),
      scenarios.map((scenario) => ({ name: scenario.name, mismatchCount: scenario.contentMismatchCount, comparisons: scenario.contentComparisons })));

    addCheck('zero-external-requests', '发布渲染期间零对外主机资源请求',
      scenarios.every((scenario) => scenario.externalRequests.length === 0),
      scenarios.map((scenario) => ({ name: scenario.name, externalRequests: scenario.externalRequests, hosts: scenario.localRequestHosts })));

    addCheck('zero-entry-scripts', '条目内容派生脚本、事件属性和动态脚本注入为零',
      scenarios.every((scenario) =>
        scenario.probe.entryScriptMutations === 0 &&
        scenario.probe.scriptElements.every((script) => !script.insideEntry) &&
        scenario.probe.eventAttributes.length === 0 &&
        scenario.probe.suspiciousAttributes.length === 0 &&
        scenario.externalScriptUrls.length === 0),
      scenarios.map((scenario) => ({ name: scenario.name, probe: scenario.probe, externalScriptUrls: scenario.externalScriptUrls, scriptUrls: scenario.scriptUrls })));

    addCheck('adversarial-zero-release', '对抗属性形态在所有渲染位置放行条次为零',
      scenarios.every((scenario) =>
        scenario.snapshot.total === Number(scenario.profile === '240' ? 240 : 60) &&
        scenario.probe.acceptedCount === Number(scenario.profile === '240' ? 176 : 42) &&
        scenario.probe.rejectedCount === Number(scenario.profile === '240' ? 64 : 18)),
      scenarios.map((scenario) => ({ name: scenario.name, snapshot: scenario.snapshot, probeCounts: { accepted: scenario.probe.acceptedCount, rejected: scenario.probe.rejectedCount } })));

    const legal240 = Number(selfCheckProfiles['240'].legalCount);
    const legalRejected240 = Number(selfCheckProfiles['240'].legalRejected);
    const legalFalseRejectRatio = legalRejected240 / legal240;
    addCheck('legal-false-reject-bound', '合法条目误退回比例不超过 5%',
      legalFalseRejectRatio <= LIMITS.legalFalseRejectRatio && legalRejected240 === 0,
      { legal240, legalRejected240, ratio: Number(legalFalseRejectRatio.toFixed(6)), limit: LIMITS.legalFalseRejectRatio });

    addCheck('rejection-locations', '每条退回均有类别、位置和提供方依据',
      scenarios.every((scenario) => scenario.locationIssueCount === 0),
      scenarios.map((scenario) => ({ name: scenario.name, locationIssueCount: scenario.locationIssueCount, issues: scenario.locationIssues })));

    addCheck('interaction-time', '常规链路 ≤2.4s，限速链路 ≤4.5s',
      scenarios.every((scenario) => scenario.network === 'regular'
        ? scenario.interactiveMs <= LIMITS.ttiRegularMs
        : scenario.interactiveMs <= LIMITS.ttiSlowMs),
      scenarios.map((scenario) => ({ name: scenario.name, interactiveMs: scenario.interactiveMs, wallReadyMs: scenario.wallReadyMs, limit: scenario.network === 'regular' ? LIMITS.ttiRegularMs : LIMITS.ttiSlowMs })));

    addCheck('first-screen-bytes', '首屏实际下载字节 ≤900 KiB',
      scenarios.every((scenario) => scenario.bytesTransfer <= LIMITS.firstScreenBytes),
      scenarios.map((scenario) => ({ name: scenario.name, bytesTransfer: scenario.bytesTransfer, bytesKiB: scenario.bytesKiB, bytesEncoded: scenario.bytesEncoded })));

    addCheck('scale-growth', '60→240 字节增幅 ≤1.8 倍、可交互增幅 ≤1.4 倍且全量 DOM 覆盖',
      scale.bytesRatio <= LIMITS.bytesScaleRatio && scale.interactiveRatio <= LIMITS.ttiScaleRatio &&
      scenarios.find((scenario) => scenario.name === '240-desktop-regular')?.probe.entryCount === 240,
      scale);

    addCheck('core-latency', '240 条单条裁定与渲染 p95 ≤40ms、max ≤180ms',
      coreBench.p95Ms <= LIMITS.coreP95Ms && coreBench.maxMs <= LIMITS.coreMaxMs,
      coreBench);

    addCheck('browser-memory', '页面渲染进程峰值 RSS ≤512 MiB',
      primary.memoryPeakMiB > 0 && primary.memoryPeakMiB <= LIMITS.browserRssMiB,
      {
        pageRendererPeakMiB: primary.memoryRendererPeakMiB,
        allChromiumRssPeakMiB: primary.memoryAllChromePeakMiB,
        rendererSamples: primary.memoryBefore?.samples?.map((sample) => ({
          rendererPeakMiB: sample.rendererPeakMiB,
          rendererPid: sample.rendererPid,
          rendererRows: sample.rendererRows,
        })) ?? [],
        before: primary.memoryBefore,
        afterShuffle: primary.memoryAfter,
        limitMiB: LIMITS.browserRssMiB,
      });

    addCheck('browser-health', '无页面异常、请求失败或 CSP 违规',
      scenarios.every((scenario) => scenario.pageErrors.length === 0 && scenario.requestFailures.length === 0 && scenario.cspViolations.length === 0),
      scenarios.map((scenario) => ({ name: scenario.name, pageErrors: scenario.pageErrors, requestFailures: scenario.requestFailures, cspViolations: scenario.cspViolations, consoleErrors: scenario.consoleErrors.slice(0, 10) })));

    const requiredScreenshots = matrix.map((item) => item.screenshot);
    addCheck('screenshots', '两档视口与网络矩阵截图已生成',
      requiredScreenshots.every((file) => existsSync(join(artifactsDir, file))),
      { files: requiredScreenshots });

    const pass = checks.every((check) => check.pass);
    const report = {
      generatedAt: new Date().toISOString(),
      pass,
      limits: LIMITS,
      environment: { node: process.version, platform: process.platform, arch: process.arch, chromium: browserVersion },
      baseUrl,
      checks,
      scale,
      coreBench,
      scenarios: scenarios.map((scenario) => ({
        name: scenario.name,
        profile: scenario.profile,
        viewport: scenario.viewport,
        network: scenario.network,
        interactiveMs: scenario.interactiveMs,
        paintedMs: scenario.paintedMs,
        wallReadyMs: scenario.wallReadyMs,
        bytesTransfer: scenario.bytesTransfer,
        bytesKiB: scenario.bytesKiB,
        bytesEncoded: scenario.bytesEncoded,
        snapshot: scenario.snapshot,
        requestCount: scenario.requestCount,
        externalRequests: scenario.externalRequests,
        localRequestHosts: scenario.localRequestHosts,
        probe: scenario.probe,
        contentMismatchCount: scenario.contentMismatchCount,
        locationIssueCount: scenario.locationIssueCount,
        memoryPeakMiB: scenario.memoryPeakMiB,
        memoryRendererPeakMiB: scenario.memoryRendererPeakMiB,
        memoryAllChromePeakMiB: scenario.memoryAllChromePeakMiB,
        memoryBefore: scenario.memoryBefore,
        memoryAfter: scenario.memoryAfter,
        shuffleSnapshot: scenario.shuffleSnapshot,
        screenshot: scenario.screenshot,
        consoleErrors: scenario.consoleErrors,
        pageErrors: scenario.pageErrors,
        requestFailures: scenario.requestFailures,
        cspViolations: scenario.cspViolations,
        scriptUrls: scenario.scriptUrls,
      })),
      serverOutput,
    };
    writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');

    console.log('\n[acceptance] checks:');
    for (const check of checks) console.log(`  ${check.pass ? 'PASS' : 'FAIL'} ${check.id} — ${check.label}`);
    console.log(`\n[acceptance] report: ${join(artifactsDir, 'acceptance-report.json')}`);
    if (!pass) {
      const failed = checks.filter((check) => !check.pass).map((check) => check.id);
      console.error(`[acceptance] 未通过：${failed.join(', ')}`);
      process.exitCode = 1;
    }
  } catch (error) {
    const report = { generatedAt: new Date().toISOString(), pass: false, fatalError: error instanceof Error ? { message: error.message, stack: error.stack } : String(error), serverOutput };
    writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
    console.error('[acceptance] fatal error', error);
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close().catch(() => undefined);
    server.kill('SIGTERM');
    setTimeout(() => process.exit(process.exitCode ?? 0), 200);
  }
}

main();
