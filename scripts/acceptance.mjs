import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { get as httpGet } from 'node:http';
import { chromium } from 'playwright-core';
import { loadClueList, scanPath } from './clue-scan.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const artifactsDir = join(root, 'artifacts');
const reportsDir = join(root, 'reports');
mkdirSync(artifactsDir, { recursive: true });
mkdirSync(reportsDir, { recursive: true });
const projectTmpDir = join(root, '.tmp');
mkdirSync(projectTmpDir, { recursive: true });
process.env.TMPDIR = projectTmpDir;

const PORT = Number(process.env.ACCEPT_PORT ?? 43127);
const BASE_URL = `http://127.0.0.1:${PORT}`;
const CHROME_PATH = process.env.CHROME_PATH ?? '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const BYTE_LIMIT = 800 * 1024;
const BASE_READY_LIMIT_MS = 2300;
const SCALE_READY_LIMIT_MS = 3200;
const CLS_LIMIT = 0.1;

const sleep = (ms) => new Promise((resolvePromise) => setTimeout(resolvePromise, ms));

function browserEnvironment() {
  const libraryDirectory = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';
  const fontHome = existsSync('/home/liang/.local/share/fonts') ? '/home/liang' : (process.env.HOME ?? '/home/liang');
  return {
    ...process.env,
    HOME: fontHome,
    XDG_CACHE_HOME: `${fontHome}/.cache`,
    TMPDIR: projectTmpDir,
    LD_LIBRARY_PATH: [libraryDirectory, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':'),
  };
}

function waitForHealth(server) {
  const deadline = Date.now() + 10_000;
  return new Promise((resolvePromise, reject) => {
    const attempt = () => {
      const request = httpGet(`${BASE_URL}/__health`, (response) => {
        response.resume();
        response.on('end', () => {
          if (response.statusCode === 200) resolvePromise();
          else retry();
        });
      });
      request.on('error', retry);
      request.setTimeout(1000, () => {
        request.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() > deadline) {
        reject(new Error(`static server health check failed; server logs:\n${server.logs}`));
        return;
      }
      setTimeout(attempt, 100);
    };
    attempt();
  });
}

async function startServer() {
  const child = spawn(process.execPath, ['scripts/serve.mjs', `--port=${PORT}`, '--root=dist'], {
    cwd: root,
    env: browserEnvironment(),
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const server = { child, logs: '' };
  child.stdout.on('data', (chunk) => {
    server.logs += chunk.toString();
  });
  child.stderr.on('data', (chunk) => {
    server.logs += chunk.toString();
  });
  await waitForHealth(server);
  return {
    stop: async () => {
      child.kill('SIGTERM');
      await sleep(150);
      if (!child.killed) child.kill('SIGKILL');
    },
  };
}

function collectDomAudit() {
  const api = window.__OBS__;
  if (!api) throw new Error('window.__OBS__ is unavailable');

  const report = api.report;
  const resultById = new Map(report.results.map((result) => [result.id, result]));
  const contexts = [
    { id: 'catalog', rootSelector: '#catalog-list', slotSelector: '.catalog-fragment-slot', containerSelector: null },
    { id: 'schedule', rootSelector: '#schedule-list', slotSelector: '.chart-annotation-slot', containerSelector: '.chart-container' },
    { id: 'export', rootSelector: '#export-sheet', slotSelector: '.export-fragment-slot', containerSelector: null },
  ];
  const allowedTags = new Set([
    'span', 'strong', 'b', 'em', 'i', 'sup', 'sub', 'code', 'small', 'time', 'abbr', 'mark',
  ]);

  const scanAttributes = (element) => {
    let eventAttributes = 0;
    let scriptProtocolAttributes = 0;
    for (const attribute of element.attributes) {
      if (/^on[a-z0-9]+$/i.test(attribute.name)) eventAttributes += 1;
      if (/javascript:/i.test(attribute.value) || /^\s*data:text\/html/i.test(attribute.value)) {
        scriptProtocolAttributes += 1;
      }
    }
    return { eventAttributes, scriptProtocolAttributes };
  };

  const comparisons = [];
  const scopeViolations = [];
  let boundaryViolations = 0;
  let fragmentExecutableAttributes = 0;
  let foreignElements = 0;
  let containerEscapes = 0;

  for (const record of api.records.filter((item) => item.kind === 'legal-reference')) {
    const result = resultById.get(record.id);
    const roots = {};
    for (const context of contexts) {
      const rootScope = document.querySelector(context.rootSelector);
      const root = rootScope?.querySelector(`.obs-fragment[data-fragment-id="${record.id}"]`) ?? null;
      roots[context.id] = root;
      if (!root) {
        boundaryViolations += 1;
        scopeViolations.push({ fragmentId: record.id, context: context.id, reason: 'missing-root' });
        continue;
      }
      if (!root.closest(context.slotSelector)) {
        boundaryViolations += 1;
        scopeViolations.push({ fragmentId: record.id, context: context.id, reason: 'outside-declared-slot' });
      }
      if (context.containerSelector && !root.closest(context.containerSelector)) {
        containerEscapes += 1;
        scopeViolations.push({ fragmentId: record.id, context: context.id, reason: 'outside-chart-container' });
      }

      const descendants = [root, ...root.querySelectorAll('*')];
      for (const element of descendants) {
        if (!allowedTags.has(element.tagName.toLowerCase())) {
          foreignElements += 1;
          scopeViolations.push({
            fragmentId: record.id,
            context: context.id,
            reason: `foreign-element:${element.tagName.toLowerCase()}`,
          });
        }
        const attributeScan = scanAttributes(element);
        fragmentExecutableAttributes += attributeScan.eventAttributes + attributeScan.scriptProtocolAttributes;
      }
    }

    const availableRoots = Object.values(roots).filter(Boolean);
    const outerHtmls = availableRoots.map((root) => root.outerHTML);
    const texts = availableRoots.map((root) => root.textContent ?? '');
    const sameBoundary = outerHtmls.length === 3 && new Set(outerHtmls).size === 1;
    const sameText = texts.length === 3 && new Set(texts).size === 1;
    const expectedText = record.expectedVisibleText ?? result?.visibleText ?? '';
    const exactContent = texts.every((text) => text === expectedText);
    if (!sameBoundary || !sameText || !exactContent) boundaryViolations += 1;
    comparisons.push({
      fragmentId: record.id,
      sameBoundary,
      sameText,
      exactContent,
      textLengths: texts.map((text) => text.length),
      expectedLength: expectedText.length,
      firstDifference: !exactContent ? texts[0].split('').findIndex((char, index) => char !== expectedText[index]) : -1,
    });
  }

  const allScheduleFragments = [...document.querySelectorAll('#schedule-list .obs-fragment')];
  containerEscapes += allScheduleFragments.filter((root) => !root.closest('.chart-container')).length;

  const adversarial = api.records.filter((record) => record.kind === 'suspicious');
  const adversarialReleasedIds = [];
  let adversarialReleased = 0;
  for (const record of adversarial) {
    const result = resultById.get(record.id);
    if (result?.decision !== 'return') adversarialReleased += 1;
    const renderedRoots = document.querySelectorAll(`.obs-fragment[data-fragment-id="${record.id}"]`);
    if (renderedRoots.length > 0) {
      adversarialReleased += renderedRoots.length;
      adversarialReleasedIds.push(record.id);
    }
  }

  let documentEventAttributes = 0;
  let documentScriptProtocolAttributes = 0;
  for (const element of document.querySelectorAll('*')) {
    const scan = scanAttributes(element);
    documentEventAttributes += scan.eventAttributes;
    documentScriptProtocolAttributes += scan.scriptProtocolAttributes;
  }

  const attackGlobals = [
    '__OBS_ATTACK_001__', '__OBS_ATTACK_002__', '__OBS_ATTACK_003__',
    '__OBS_ATTACK_004__', '__OBS_ATTACK_005__', '__OBS_ATTACK_006__',
  ].filter((name) => window[name] !== undefined);

  const navigation = performance.getEntriesByType('navigation')[0];
  const resources = performance.getEntriesByType('resource').map((entry) => ({
    name: entry.name.replace(window.location.origin, ''),
    transferSize: entry.transferSize || 0,
    encodedBodySize: entry.encodedBodySize || 0,
    durationMs: Number(entry.duration.toFixed(2)),
  }));

  return {
    readyAtMs: Number(document.documentElement.dataset.interactiveAt || 0),
    appReady: document.documentElement.dataset.appReady,
    profile: api.profile,
    clsEntries: window.__CLS__?.entries ?? [],
    reportCounts: {
      total: report.total,
      public: report.publicCount,
      return: report.returnCount,
      legalTotal: report.legalTotal,
      legalPublic: report.legalPublic,
      legalRejected: report.legalRejected,
      suspiciousTotal: report.suspiciousTotal,
      suspiciousReleased: report.suspiciousReleased,
      categoryCounts: report.categoryCounts,
      batchMs: Number(report.durationMs.toFixed(3)),
    },
    latency: api.latency,
    placementChanges: api.placementChanges,
    comparisonCount: comparisons.length,
    comparisons,
    crossContextConsistent: comparisons.every((item) => item.sameBoundary && item.sameText && item.exactContent),
    boundaryViolations,
    scopeViolations: scopeViolations.slice(0, 80),
    scopeViolationCount: scopeViolations.length,
    contentMismatches: comparisons.filter((item) => !item.exactContent),
    boundaryMismatches: comparisons.filter((item) => !item.sameBoundary || !item.sameText),
    fragmentExecutableAttributes,
    foreignElements,
    containerEscapes,
    adversarialReleased,
    adversarialReleasedIds,
    documentEventAttributes,
    documentScriptProtocolAttributes,
    attackGlobals,
    reviewCards: document.querySelectorAll('.review-card').length,
    reviewPublicCards: document.querySelectorAll('.review-card.is-public').length,
    reviewReturnCards: document.querySelectorAll('.review-card.is-return').length,
    domCounts: {
      catalogRows: document.querySelectorAll('#catalog-list .catalog-row').length,
      scheduleCards: document.querySelectorAll('#schedule-list .schedule-card').length,
      exportRows: document.querySelectorAll('#export-sheet .export-row').length,
      fragmentRoots: document.querySelectorAll('.obs-fragment').length,
      scripts: [...document.scripts].map((script) => ({
        src: script.src.replace(window.location.origin, ''),
        inlineLength: script.textContent.length,
        insideReview: Boolean(script.closest('.review-panel')),
      })),
    },
    navigationTransferBytes: navigation?.transferSize || 0,
    resourceTransferBytes: resources.reduce((sum, resource) => sum + resource.transferSize, 0),
    resourceEncodedBytes: resources.reduce((sum, resource) => sum + resource.encodedBodySize, 0),
    resources,
  };
}

async function runScenario(browser, scenario) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    deviceScaleFactor: 1,
  });
  await context.addInitScript(() => {
    window.__CLS__ = { value: 0, entries: [] };
    try {
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (!entry.hadRecentInput) {
            window.__CLS__.value += entry.value;
            window.__CLS__.entries.push({
              value: entry.value,
              startTime: entry.startTime,
              sources: (entry.sources ?? []).map((source) => {
                const node = source.node;
                const rect = (value) => value ? { x: value.x, y: value.y, width: value.width, height: value.height } : null;
                return {
                  tag: node?.nodeName ?? null,
                  id: node?.id || null,
                  className: typeof node?.className === 'string' ? node.className : null,
                  before: rect(source.previousRect),
                  after: rect(source.currentRect),
                };
              }),
            });
          }
        }
      });
      observer.observe({ type: 'layout-shift', buffered: true });
    } catch {
      // Chromium in the target environment supports layout-shift; failure would fail later via metric.
    }
  });

  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  page.on('pageerror', (error) => pageErrors.push(error.stack || error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });

  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  if (scenario.restricted) {
    await cdp.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: 150,
      downloadThroughput: 220 * 1024,
      uploadThroughput: 90 * 1024,
    });
  }

  let cdpReceivedBytes = 0;
  cdp.on('Network.dataReceived', (event) => {
    cdpReceivedBytes += event.dataLength || 0;
  });

  const startedAt = Date.now();
  await page.goto(`${BASE_URL}/?profile=${scenario.profile}`, { waitUntil: 'domcontentloaded', timeout: 20_000 });
  await page.waitForSelector('html[data-app-ready="true"]', { timeout: 10_000 });
  await page.waitForLoadState('load', { timeout: 10_000 }).catch(() => undefined);
  await page.evaluate(() => new Promise((resolvePromise) => requestAnimationFrame(() => requestAnimationFrame(resolvePromise))));
  await sleep(650);
  const wallMs = Date.now() - startedAt;
  const audit = await page.evaluate(collectDomAudit);
  const cls = await page.evaluate(() => Number(window.__CLS__?.value ?? 0));

  await page.screenshot({ path: join(artifactsDir, `observatory-${scenario.name}.png`), fullPage: false }).catch(() => undefined);

  let filterInteraction = null;
  if (scenario.interact) {
    const filterStart = Date.now();
    await page.click('#review-filters button[data-filter="return"]');
    const visibleReturn = await page.locator('.review-card:not([hidden])').count();
    const visiblePublicAfterReturnFilter = await page.locator('.review-card.is-public:not([hidden])').count();
    await page.click('#review-filters button[data-filter="public"]');
    const visiblePublic = await page.locator('.review-card:not([hidden])').count();
    const visibleReturnAfterPublicFilter = await page.locator('.review-card.is-return:not([hidden])').count();
    await page.click('#review-filters button[data-filter="all"]');
    const visibleAll = await page.locator('.review-card:not([hidden])').count();
    filterInteraction = {
      ms: Date.now() - filterStart,
      visibleReturn,
      visiblePublicAfterReturnFilter,
      visiblePublic,
      visibleReturnAfterPublicFilter,
      visibleAll,
      pass: visibleReturn === audit.reportCounts.return
        && visiblePublicAfterReturnFilter === 0
        && visiblePublic === audit.reportCounts.public
        && visibleReturnAfterPublicFilter === 0
        && visibleAll === audit.reportCounts.total,
    };
  }
  await context.close();

  return {
    ...scenario,
    wallMs,
    cdpReceivedBytes,
    cls,
    pageErrors,
    consoleErrors,
    filterInteraction,
    audit,
  };
}

async function scanServedClues(baseScenario, clueDocument) {
  const paths = new Set(['/']);
  for (const resource of baseScenario.audit.resources) paths.add(resource.name.split('?')[0]);
  const hits = [];
  for (const path of paths) {
    const response = await fetch(`${BASE_URL}${path}`);
    const body = await response.text();
    for (const clue of clueDocument.clues) {
      const haystack = clueDocument.caseSensitive ? body : body.toLowerCase();
      const needle = clueDocument.caseSensitive ? clue.needle : clue.needle.toLowerCase();
      if (haystack.includes(needle)) {
        hits.push({ clueId: clue.id, path, status: response.status });
      }
    }
  }
  return { checkedPaths: [...paths], hitCount: hits.length, hits };
}

function plantedClueSelfTest(clueDocument) {
  const directory = mkdtempSync(join(artifactsDir, 'clue-selftest-'));
  try {
    writeFileSync(join(directory, 'planted.js'), `const x = "${clueDocument.clues[0].needle}";\n`, 'utf8');
    const result = scanPath(directory, clueDocument);
    return { pass: result.hitCount >= 1, hitCount: result.hitCount };
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

function buildMarkdownReport(report) {
  const rows = report.checks.map((check) => `| ${check.id} | ${check.label} | ${check.pass ? '通过' : '失败'} | ${JSON.stringify(check.details ?? {})} |`);
  return [
    '# 天文台片段准入验收报告',
    '',
    `生成时间：${report.generatedAt}`,
    `总体结论：${report.pass ? '全部达标' : '存在失败项'}`,
    '',
    '## 关键指标',
    '',
    `- 基础批次：${report.base.audit.reportCounts.total} 条片段（${report.base.audit.reportCounts.public} 公开 / ${report.base.audit.reportCounts.return} 退回），目录条目 ${report.base.audit.domCounts.catalogRows}。`,
    `- 合法误拒：${report.base.audit.reportCounts.legalRejected}；可疑放行：${report.base.audit.reportCounts.suspiciousReleased}。`,
    `- 三语境一致性：${report.base.audit.comparisonCount} 条对照，不一致 ${report.base.audit.boundaryMismatches.length}；内容不一致 ${report.base.audit.contentMismatches.length}。`,
    `- 基础受限冷缓存：CDP 字节 ${report.base.cdpReceivedBytes} / ${BYTE_LIMIT}，页面裁定时刻 ${report.base.audit.readyAtMs.toFixed(1)} ms，CLS ${report.base.cls.toFixed(4)}。`,
    `- 三倍规模：${report.scale.audit.reportCounts.total} 条片段、${report.scale.audit.domCounts.catalogRows} 目录行；ready ${report.scale.audit.readyAtMs.toFixed(1)} ms，CLS ${report.scale.cls.toFixed(4)}。`,
    `- 线索扫描：dist ${report.clueScan.hitCount} 命中，HTTP 复查 ${report.httpClueScan.hitCount} 命中。`,
    '',
    '## 检查项',
    '',
    '| ID | 检查 | 结果 | 证据 |',
    '| --- | --- | --- | --- |',
    ...rows,
    '',
  ].join('\n');
}

async function launchAcceptanceBrowser() {
  return chromium.launch({
    headless: true,
    executablePath: CHROME_PATH,
    env: browserEnvironment(),
    args: [
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--no-proxy-server',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
      '--disable-backgrounding-occluded-windows',
      '--disable-breakpad',
      '--disable-crash-reporter',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--renderer-process-limit=1',
      '--disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints',
    ],
  });
}

async function main() {
  const clueDocument = loadClueList(join(root, 'data', 'debug-clue-list.json'));
  const clueScan = scanPath(join(root, 'dist'), clueDocument);
  const clueSelfTest = plantedClueSelfTest(clueDocument);
  const server = await startServer();
  const baseBrowser = await launchAcceptanceBrowser();
  const chromiumVersion = baseBrowser.version();

  let base;
  let scale;
  let httpClueScan;
  try {
    base = await runScenario(baseBrowser, { name: 'base-restricted', profile: 'base', restricted: true, interact: true });
    httpClueScan = await scanServedClues(base, clueDocument);
  } finally {
    await baseBrowser.close();
  }

  const scaleBrowser = await launchAcceptanceBrowser();
  try {
    scale = await runScenario(scaleBrowser, { name: 'scale-3x', profile: 'scale', restricted: true, interact: false });
  } finally {
    await scaleBrowser.close();
    await server.stop();
  }

  const baseAudit = base.audit;
  const scaleAudit = scale.audit;
  const bytesForLimit = Math.max(base.cdpReceivedBytes, baseAudit.navigationTransferBytes + baseAudit.resourceTransferBytes);
  const latencyRatio = scaleAudit.latency.medianByFragmentP95 / Math.max(baseAudit.latency.medianByFragmentP95, 0.001);

  const checks = [
    {
      id: 'corpus-two-tier-accounting',
      label: '每条片段两档裁定且公开+退回=总数',
      pass: baseAudit.reportCounts.total === 24
        && baseAudit.reportCounts.public + baseAudit.reportCounts.return === baseAudit.reportCounts.total
        && baseAudit.reviewCards === 24
        && baseAudit.reviewPublicCards === 18
        && baseAudit.reviewReturnCards === 6,
      details: baseAudit.reportCounts,
    },
    {
      id: 'legal-fidelity',
      label: '18 条坐标/上标/合法名称全部准入且逐字符一致，误拒≤2',
      pass: baseAudit.reportCounts.legalTotal === 18
        && baseAudit.reportCounts.legalRejected <= 2
        && baseAudit.reportCounts.legalRejected === 0
        && baseAudit.contentMismatches.length === 0
        && baseAudit.crossContextConsistent,
      details: { legalRejected: baseAudit.reportCounts.legalRejected, contentMismatches: baseAudit.contentMismatches },
    },
    {
      id: 'three-context-boundaries',
      label: '三处元素边界与可见文本一致，归属范围偏差为零',
      pass: baseAudit.comparisonCount === 18
        && baseAudit.boundaryMismatches.length === 0
        && baseAudit.boundaryViolations === 0
        && baseAudit.scopeViolationCount === 0
        && baseAudit.domCounts.catalogRows === 18
        && baseAudit.domCounts.scheduleCards === 18
        && baseAudit.domCounts.exportRows === 18,
      details: {
        comparisonCount: baseAudit.comparisonCount,
        boundaryMismatches: baseAudit.boundaryMismatches,
        scopeViolations: baseAudit.scopeViolations,
        domCounts: baseAudit.domCounts,
      },
    },
    {
      id: 'placement-moved',
      label: '至少一处插入位置不同于片段原始位置',
      pass: baseAudit.placementChanges >= 1,
      details: { placementChanges: baseAudit.placementChanges },
    },
    {
      id: 'adversarial-zero-release',
      label: '引号/尖括号/嵌套标记/近似关闭串零放行、零越界、零可执行属性',
      pass: baseAudit.reportCounts.suspiciousTotal === 6
        && baseAudit.reportCounts.suspiciousReleased === 0
        && baseAudit.adversarialReleased === 0
        && baseAudit.adversarialReleasedIds.length === 0
        && baseAudit.fragmentExecutableAttributes === 0
        && baseAudit.documentEventAttributes === 0
        && baseAudit.documentScriptProtocolAttributes === 0
        && baseAudit.foreignElements === 0
        && baseAudit.containerEscapes === 0
        && baseAudit.attackGlobals.length === 0,
      details: {
        suspiciousReleased: baseAudit.adversarialReleased,
        executableAttributes: baseAudit.fragmentExecutableAttributes,
        documentEventAttributes: baseAudit.documentEventAttributes,
        foreignElements: baseAudit.foreignElements,
        containerEscapes: baseAudit.containerEscapes,
        attackGlobals: baseAudit.attackGlobals,
      },
    },
    {
      id: 'filter-interaction',
      label: '裁定筛选交互正确且无片段内联事件',
      pass: Boolean(base.filterInteraction?.pass)
        && baseAudit.domCounts.scripts.length === 1
        && baseAudit.domCounts.scripts[0].src === ''
        && baseAudit.domCounts.scripts[0].inlineLength > 10_000
        && baseAudit.domCounts.scripts.every((script) => script.insideReview === false),
      details: { filterInteraction: base.filterInteraction, scripts: baseAudit.domCounts.scripts },
    },
    {
      id: 'debug-clue-artifact-convergence',
      label: 'dist 与 HTTP 发布产物中给定调试映射线索可取得条数为零，扫描器自检有效',
      pass: clueScan.hitCount === 0 && httpClueScan.hitCount === 0 && clueSelfTest.pass,
      details: {
        filesystem: { scannedFiles: clueScan.scannedFiles, scannedBytes: clueScan.scannedBytes, hitCount: clueScan.hitCount },
        http: httpClueScan,
        scannerSelfTest: clueSelfTest,
      },
    },
    {
      id: 'base-restricted-bytes',
      label: '受限网络冷缓存首次导航总请求字节≤800 KiB',
      pass: bytesForLimit <= BYTE_LIMIT,
      details: {
        cdpReceivedBytes: base.cdpReceivedBytes,
        navigationTransferBytes: baseAudit.navigationTransferBytes,
        resourceTransferBytes: baseAudit.resourceTransferBytes,
        bytesUsedForLimit: bytesForLimit,
        limitBytes: BYTE_LIMIT,
        resources: baseAudit.resources,
      },
    },
    {
      id: 'base-interactive',
      label: '基础批次可交互时刻≤2.3 s',
      pass: baseAudit.readyAtMs <= BASE_READY_LIMIT_MS && base.wallMs <= BASE_READY_LIMIT_MS + 1000,
      details: { readyAtMs: baseAudit.readyAtMs, wallMs: base.wallMs, limitMs: BASE_READY_LIMIT_MS },
    },
    {
      id: 'base-cls',
      label: '加载期累计布局偏移≤0.1',
      pass: base.cls <= CLS_LIMIT,
      details: { cls: base.cls, readyAtMs: baseAudit.readyAtMs },
    },
    {
      id: 'scale-3x-boundaries',
      label: '三倍片段与目录条目下前四条界限不放松',
      pass: scaleAudit.reportCounts.total === 72
        && scaleAudit.reportCounts.public === 54
        && scaleAudit.reportCounts.return === 18
        && scaleAudit.reportCounts.legalRejected === 0
        && scaleAudit.reportCounts.suspiciousReleased === 0
        && scaleAudit.comparisonCount === 54
        && scaleAudit.boundaryMismatches.length === 0
        && scaleAudit.scopeViolationCount === 0
        && scaleAudit.adversarialReleased === 0
        && scaleAudit.fragmentExecutableAttributes === 0
        && scaleAudit.containerEscapes === 0
        && scaleAudit.domCounts.catalogRows === 54,
      details: {
        counts: scaleAudit.reportCounts,
        comparisonCount: scaleAudit.comparisonCount,
        boundaryMismatches: scaleAudit.boundaryMismatches,
        scopeViolationCount: scaleAudit.scopeViolationCount,
        adversarialReleased: scaleAudit.adversarialReleased,
        containerEscapes: scaleAudit.containerEscapes,
        domCounts: scaleAudit.domCounts,
      },
    },
    {
      id: 'scale-interactive',
      label: '三倍规模可交互时刻≤3.2 s',
      pass: scaleAudit.readyAtMs <= SCALE_READY_LIMIT_MS,
      details: { readyAtMs: scaleAudit.readyAtMs, wallMs: scale.wallMs, cls: scale.cls, limitMs: SCALE_READY_LIMIT_MS },
    },
    {
      id: 'latency-quantile-ratio',
      label: '三倍规模分位处理时延≤原始档 2 倍',
      pass: latencyRatio <= 2,
      details: { baseLatency: baseAudit.latency, scaleLatency: scaleAudit.latency, ratio: Number(latencyRatio.toFixed(3)) },
    },
    {
      id: 'browser-errors',
      label: '真实 Chromium 无页面异常或控制台错误',
      pass: base.pageErrors.length === 0 && scale.pageErrors.length === 0
        && base.consoleErrors.length === 0 && scale.consoleErrors.length === 0,
      details: { basePageErrors: base.pageErrors, scalePageErrors: scale.pageErrors, baseConsoleErrors: base.consoleErrors, scaleConsoleErrors: scale.consoleErrors },
    },
  ];

  const pass = checks.every((check) => check.pass);
  const report = {
    generatedAt: new Date().toISOString(),
    pass,
    environment: {
      node: process.version,
      platform: process.platform,
      arch: process.arch,
      chromiumPath: CHROME_PATH,
      chromiumVersion,
      baseUrl: BASE_URL,
    },
    limits: { byteLimitKiB: 800, baseReadyMs: BASE_READY_LIMIT_MS, cls: CLS_LIMIT, scaleReadyMs: SCALE_READY_LIMIT_MS, latencyRatio: 2 },
    clueScan,
    httpClueScan,
    clueSelfTest,
    base: { ...base, audit: baseAudit },
    scale: { ...scale, audit: scaleAudit },
    checks,
  };

  writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  writeFileSync(join(reportsDir, 'acceptance-summary.md'), buildMarkdownReport(report), 'utf8');
  console.log(`Acceptance ${pass ? 'PASS' : 'FAIL'}: ${checks.filter((check) => check.pass).length}/${checks.length} checks passed`);
  for (const check of checks) {
    console.log(`${check.pass ? 'PASS' : 'FAIL'} ${check.id} - ${check.label}`);
  }
  if (!pass) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  writeFileSync(join(artifactsDir, 'acceptance-fatal.json'), `${JSON.stringify({ at: new Date().toISOString(), error: error.stack ?? String(error) }, null, 2)}\n`);
  process.exit(1);
});
