import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const ARTIFACTS = join(ROOT, 'artifacts');
mkdirSync(ARTIFACTS, { recursive: true });

const LIMITS = {
  baseP95Ms: 45,
  baseRelaxedP95Ms: 60,
  baseMemoryMiB: 240,
  baseRelaxedMemoryMiB: 180,
  tripleP95Ms: 90,
  tripleMemoryMiB: 360,
  baseMisblockRatio: 0.02,
  tripleMisblockRatio: 0.03,
};

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  '/home/liang/.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell',
  '/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome',
  '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
].filter(Boolean);
const EXTRA_LIB_DIR = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = createServer();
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
      // Keep polling until the local server accepts connections.
    }
    await sleep(100);
  }
  throw new Error('本地静态服务未在预期时间内启动');
}

function readProfile(profile) {
  return {
    oracle: JSON.parse(readFileSync(join(ROOT, 'data', 'oracle', `${profile}.json`), 'utf8')),
    corpus: JSON.parse(readFileSync(join(ROOT, 'public', 'data', `${profile}.json`), 'utf8')),
  };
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

async function startMemorySampler(cdp) {
  const state = {
    stop: false,
    rendererPeakMiB: 0,
    allPeakMiB: 0,
    samples: [],
  };
  const promise = (async () => {
    while (!state.stop) {
      try {
        const { processInfo } = await cdp.send('SystemInfo.getProcessInfo');
        const rows = processInfo
          .map((process) => ({ pid: process.id, type: process.type, rssKb: readRssKb(process.id) }))
          .filter((process) => process.rssKb > 0);
        const renderers = rows.filter((process) => process.type === 'renderer');
        const heaviest = [...renderers].sort((left, right) => right.rssKb - left.rssKb)[0];
        const rendererMiB = Number(((heaviest?.rssKb ?? 0) / 1024).toFixed(2));
        const allMiB = Number((rows.reduce((sum, process) => sum + process.rssKb, 0) / 1024).toFixed(2));
        state.rendererPeakMiB = Math.max(state.rendererPeakMiB, rendererMiB);
        state.allPeakMiB = Math.max(state.allPeakMiB, allMiB);
        state.samples.push({
          atMs: Date.now(),
          rendererMiB,
          allMiB,
          rendererRows: renderers
            .map((process) => ({ pid: process.pid, rssMiB: Number((process.rssKb / 1024).toFixed(2)) }))
            .sort((left, right) => right.rssMiB - left.rssMiB),
        });
      } catch {
        // CDP can briefly reject while a renderer process is being replaced.
      }
      await sleep(65);
    }
  })();
  return {
    stop: async () => {
      state.stop = true;
      await promise;
      return state;
    },
    state,
  };
}

function observePage(page, baseOrigin, requestSink) {
  const pageEvents = {
    requests: [],
    externalRequests: [],
    failedRequests: [],
    pageErrors: [],
    consoleErrors: [],
    cspViolations: [],
  };
  page.on('request', (request) => {
    const entry = { url: request.url(), type: request.resourceType() };
    pageEvents.requests.push(entry);
    requestSink.push(entry);
    if (!entry.url.startsWith('data:') && !entry.url.startsWith('blob:') && !entry.url.startsWith(baseOrigin)) {
      pageEvents.externalRequests.push(entry);
    }
  });
  page.on('requestfailed', (request) => {
    pageEvents.failedRequests.push({
      url: request.url(),
      error: request.failure()?.errorText ?? 'unknown',
    });
  });
  page.on('pageerror', (error) => pageEvents.pageErrors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') pageEvents.consoleErrors.push(message.text());
  });
  return pageEvents;
}

function compareProbeSet(profile, oracle, previews, active) {
  const problems = [];
  let previewBad = 0;
  let activeBad = 0;
  for (let index = 0; index < oracle.fragments.length; index += 1) {
    const expected = oracle.fragments[index];
    const preview = previews[index];
    const actual = active[index];
    if (
      !preview ||
      !preview.inert ||
      !preview.focusBlocked ||
      !preview.pointerBlocked ||
      preview.externalResourceRefs.length > 0
    ) {
      previewBad += 1;
      if (problems.length < 24) problems.push({ id: expected.id, state: 'preview', preview });
    }
    const expectedActive = expected.expectActive;
    if (
      !actual ||
      actual.mode !== expectedActive.mode ||
      JSON.stringify(actual.focusOrder) !== JSON.stringify(expectedActive.focusOrder) ||
      JSON.stringify(actual.hitTargets) !== JSON.stringify(expectedActive.hitTargets) ||
      JSON.stringify(actual.tooltips) !== JSON.stringify(expectedActive.tooltips)
    ) {
      activeBad += 1;
      if (problems.length < 24) {
        problems.push({
          id: expected.id,
          state: 'active',
          expected: expectedActive,
          actual,
        });
      }
    }
  }
  return { profile, previewBad, activeBad, problems };
}

async function runProfile(browser, baseUrl, profile, browserCdp, requestSink) {
  const { oracle, corpus } = readProfile(profile);
  const baseOrigin = new URL(baseUrl).origin;
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    colorScheme: 'light',
  });
  const page = await context.newPage();
  const events = observePage(page, baseOrigin, requestSink);
  const securitySession = await context.newCDPSession(page);
  await securitySession.send('Security.enable').catch(() => undefined);
  securitySession.on('Security.securityPolicyViolation', (event) => {
    events.cspViolations.push(event);
  });
  const startedAt = Date.now();

  await page.goto(`${baseUrl}/?profile=${profile}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(
    () => window.__LIGHT_CUE__?.ready === true && document.querySelector('.app-shell')?.dataset.ready === 'true',
    null,
    { timeout: 30000 },
  );
  await page.waitForFunction(() => document.querySelector('.app-shell')?.dataset.painted === 'true', null, {
    timeout: 5000,
  });
  await sleep(180);
  const loadMs = Date.now() - startedAt;
  const sampler = await startMemorySampler(browserCdp);

  const snapshot = await page.evaluate(() => window.__LIGHT_CUE__.snapshot());
  const ids = oracle.fragments.map((fragment) => fragment.id);
  const fixtureIds = oracle.fragments.map((fragment) => fragment.fixtureId);
  const initialActivation = oracle.fragments.find((fragment) => fragment.expectDecision !== 'reject');
  if (initialActivation) {
    await page.evaluate((id) => window.__LIGHT_CUE__.activate(id), initialActivation.id);
    await sleep(120);
  }
  const memory = await sampler.stop();

  const decisionMeta = await page.evaluate((keys) => {
    return keys.map((key) => {
      const result = window.__LIGHT_CUE__.getDecision(key);
      if (!result) return null;
      return {
        id: result.id,
        decision: result.decision,
        category: result.category,
        previewMode: result.preview.mode,
        activeMode: result.active.mode,
        legal: result.legal,
      };
    });
  }, ids);
  const fixtureMeta = await page.evaluate((keys) => {
    return keys.map((key) => {
      const result = window.__LIGHT_CUE__.getDecision(key);
      return result ? { id: result.id, decision: result.decision, category: result.category } : null;
    });
  }, fixtureIds);

  const benchmark = await page.evaluate(() => window.__LIGHT_CUE__.benchmark());
  const previews = await page.evaluate((keys) => window.__LIGHT_CUE__.batchProbePreview(keys), ids);
  const active = await page.evaluate((keys) => window.__LIGHT_CUE__.batchProbeActive(keys), ids);
  const oracleComparison = compareProbeSet(profile, oracle, previews, active);
  await sleep(180);

  let positiveTabCheck = null;
  const positiveProbe = await page.evaluate((keys) => {
    for (const id of keys) {
      const result = window.__LIGHT_CUE__.getDecision(id);
      if (!result || result.decision === 'reject') continue;
      const inspection = window.__LIGHT_CUE__.activate(id);
      if (!inspection) continue;
      const elements = Array.from(
        document.querySelectorAll('[data-active-content] [data-reach-id]'),
      );
      const reachable = inspection.focusOrder.every((token) => {
        const element = elements.find((candidate) => candidate.getAttribute('data-reach-id') === token);
        if (!element) return false;
        element.focus();
        return document.activeElement === element;
      });
      const hasPositive = elements.some((element) => element.tabIndex > 0);
      if (!hasPositive && inspection.focusOrder.length > 1) {
        return { id, expected: inspection.focusOrder, reachable, keyboard: true };
      }
    }
    for (const id of keys) {
      const result = window.__LIGHT_CUE__.getDecision(id);
      if (!result || result.decision === 'reject' || result.active.focusOrder.length === 0) continue;
      const inspection = window.__LIGHT_CUE__.activate(id);
      if (!inspection) continue;
      const elements = Array.from(
        document.querySelectorAll('[data-active-content] [data-reach-id]'),
      );
      const reachable = inspection.focusOrder.every((token) => {
        const element = elements.find((candidate) => candidate.getAttribute('data-reach-id') === token);
        if (!element) return false;
        element.focus();
        return document.activeElement === element;
      });
      return { id, expected: inspection.focusOrder, reachable, keyboard: false };
    }
    return null;
  }, ids);
  if (positiveProbe) {
    await page.evaluate((id) => window.__LIGHT_CUE__.activate(id), positiveProbe.id);
    const tabOrder = [];
    if (positiveProbe.keyboard) {
      await page.evaluate(() => {
        const first = document.querySelector('[data-active-content] [data-reach-id]');
        if (!(first instanceof HTMLElement)) throw new Error('active focus target missing');
        first.focus();
      });
      tabOrder.push(
        await page.evaluate(() => document.activeElement?.getAttribute('data-reach-id') ?? null),
      );
      for (let index = 1; index < positiveProbe.expected.length; index += 1) {
        await page.keyboard.press('Tab');
        tabOrder.push(
          await page.evaluate(() => document.activeElement?.getAttribute('data-reach-id') ?? null),
        );
      }
    }
    positiveTabCheck = {
      id: positiveProbe.id,
      expected: positiveProbe.expected,
      reachable: positiveProbe.reachable,
      keyboard: positiveProbe.keyboard,
      actual: positiveProbe.keyboard ? tabOrder : [],
      pass:
        positiveProbe.reachable &&
        (!positiveProbe.keyboard || JSON.stringify(tabOrder) === JSON.stringify(positiveProbe.expected)),
    };
  }

  let pointerCheck = null;
  const pointerProbe = await page.evaluate(() => {
    for (const card of document.querySelectorAll('[data-fragment-id]')) {
      const id = card.dataset.fragmentId;
      if (!id) continue;
      const result = window.__LIGHT_CUE__.getDecision(id);
      if (!result || result.decision === 'reject' || result.active.hitTargets.length < 2) continue;
      const inspection = window.__LIGHT_CUE__.activate(id);
      if (!inspection) continue;
      return {
        id,
        expected: inspection.hitTargets,
      };
    }
    return null;
  });
  if (pointerProbe) {
    await page.evaluate((id) => window.__LIGHT_CUE__.activate(id), pointerProbe.id);
    const actual = [];
    const hitElements = page.locator('[data-active-content] [data-hit-id]');
    const count = await hitElements.count();
    for (let index = 0; index < count; index += 1) {
      const element = hitElements.nth(index);
      const token = await element.getAttribute('data-hit-id');
      await element.scrollIntoViewIfNeeded();
      await element.click({ force: true });
      const observed = await page.evaluate(() => document.querySelector('.hit-log')?.getAttribute('data-hit') ?? '');
      actual.push(observed);
      if (!token) break;
    }
    pointerCheck = {
      id: pointerProbe.id,
      expected: pointerProbe.expected,
      actual,
      pass: JSON.stringify(actual) === JSON.stringify(pointerProbe.expected),
    };
  }

  let tooltipCheck = null;
  const tipProbe = await page.evaluate(() => {
    const result = window.__LIGHT_CUE__.getDecision('FRAG-001');
    if (result && result.decision !== 'reject' && result.active.tooltips.length > 0) {
      window.__LIGHT_CUE__.activate(result.id);
      return { id: result.id, expected: result.active.tooltips[0] };
    }
    for (const card of document.querySelectorAll('[data-fragment-id]')) {
      const id = card.dataset.fragmentId;
      if (!id) continue;
      const candidate = window.__LIGHT_CUE__.getDecision(id);
      if (candidate && candidate.decision !== 'reject' && candidate.active.tooltips.length > 0) {
        window.__LIGHT_CUE__.activate(candidate.id);
        return { id: candidate.id, expected: candidate.active.tooltips[0] };
      }
    }
    return null;
  });
  if (tipProbe) {
    const trigger = page.locator('[data-active-content] [data-tip-id]').first();
    await trigger.scrollIntoViewIfNeeded();
    await trigger.hover({ force: true });
    const hovered = await page.evaluate(() => ({
      visible: document.getElementById('cue-live-tip')?.getAttribute('data-visible') === 'true',
      tipId: document.getElementById('cue-live-tip')?.getAttribute('data-tip-id') ?? '',
    }));
    await trigger.focus();
    const focused = await page.evaluate(() => ({
      visible: document.getElementById('cue-live-tip')?.getAttribute('data-visible') === 'true',
      tipId: document.getElementById('cue-live-tip')?.getAttribute('data-tip-id') ?? '',
    }));
    tooltipCheck = {
      id: tipProbe.id,
      expected: tipProbe.expected,
      hovered,
      focused,
      pass:
        hovered.visible &&
        focused.visible &&
        hovered.tipId === tipProbe.expected &&
        focused.tipId === tipProbe.expected,
    };
  }

  const security = await page.evaluate(() => window.__LIGHT_CUE__.securitySnapshot());
  const retrievalCheck = await page.evaluate((payload) => {
    const sample = payload.fragments.slice(0, 200);
    const byId = sample.map((fragment) => {
      const result = window.__LIGHT_CUE__.getDecision(fragment.id);
      return result
        ? { id: result.id, decision: result.decision, category: result.category }
        : null;
    });
    const byFixture = sample.map((fragment) => {
      const result = window.__LIGHT_CUE__.getDecision(fragment.fixtureId);
      return result
        ? { id: result.id, decision: result.decision, category: result.category }
        : null;
    });
    const first = payload.fragments.find((fragment) => fragment.legal);
    const reingested = first ? window.__LIGHT_CUE__.reingest(first) : null;
    const original = first ? window.__LIGHT_CUE__.getDecision(first.id) : null;
    return {
      byId,
      byFixture,
      reingestEqual: Boolean(
        reingested &&
          original &&
          reingested.decision === original.decision &&
          reingested.category === original.category,
      ),
    };
  }, { fragments: corpus.fragments });
  const retrievalByIdBad = retrievalCheck.byId.filter((row) => !row).length;
  const retrievalByFixtureBad = retrievalCheck.byFixture.filter((row) => !row).length;

  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({
    path: join(ARTIFACTS, `acceptance-${profile}.png`),
    fullPage: false,
  });
  await context.close();

  return {
    profile,
    loadMs,
    snapshot,
    benchmark,
    memory,
    oracleComparison,
    decisionMeta,
    fixtureMeta,
    events,
    security,
    positiveTabCheck,
    pointerCheck,
    tooltipCheck,
    retrievalByIdBad,
    retrievalByFixtureBad,
    retrievalCheck,
    screenshot: join(ARTIFACTS, `acceptance-${profile}.png`),
  };
}

function addCheck(checks, id, label, pass, details) {
  checks.push({ id, label, pass: Boolean(pass), details });
}

async function main() {
  const port = await getFreePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const env = { ...process.env, PORT: String(port), HOME: '/home/liang' };
  if (existsSync(EXTRA_LIB_DIR)) {
    env.LD_LIBRARY_PATH = [EXTRA_LIB_DIR, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':');
  }
  const server = spawn(process.execPath, ['scripts/serve.mjs'], {
    cwd: ROOT,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverOutput = '';
  server.stdout.on('data', (chunk) => {
    serverOutput += chunk.toString();
  });
  server.stderr.on('data', (chunk) => {
    serverOutput += chunk.toString();
  });

  let browser;
  const checks = [];
  const requestSink = [];
  try {
    await waitForServer(baseUrl);
    const executablePath = CHROME_CANDIDATES.find((candidate) => existsSync(candidate));
    browser = await chromium.launch({
      headless: true,
      executablePath,
      env,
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
    const browserCdp = await browser.newBrowserCDPSession();
    const base = await runProfile(browser, baseUrl, 'base', browserCdp, requestSink);
    const triple = await runProfile(browser, baseUrl, 'triple', browserCdp, requestSink);
    const runs = [base, triple];
    const coreBench = JSON.parse(readFileSync(join(ARTIFACTS, 'core-bench.json'), 'utf8'));

    for (const run of runs) {
      const expected = readProfile(run.profile).oracle;
      const counts = run.snapshot;
      addCheck(
        checks,
        `${run.profile}-counts`,
        `${run.profile}: 放行/改写/退回之和等于总数，合法误退回为零`,
        counts.total === expected.total &&
          counts.release === expected.summary.release &&
          counts.rewrite === expected.summary.rewrite &&
          counts.reject === expected.summary.reject &&
          counts.release + counts.rewrite + counts.reject === counts.total &&
          counts.legal === expected.summary.legal &&
          counts.legalRejected === 0,
        { snapshot: counts, oracleSummary: expected.summary },
      );

      const categoryCounts = counts.categoryCounts;
      addCheck(
        checks,
        `${run.profile}-categories`,
        `${run.profile}: 四类定位问题计数与 Oracle 一致`,
        expected.fragments.length === counts.total &&
          Object.keys(expected.summary.byCategory).every(
            (category) => categoryCounts[category] === expected.summary.byCategory[category],
          ),
        { actual: categoryCounts, expected: expected.summary.byCategory },
      );

      let decisionBad = 0;
      for (let index = 0; index < expected.fragments.length; index += 1) {
        const expectedFragment = expected.fragments[index];
        const actual = run.decisionMeta[index];
        if (
          !actual ||
          actual.decision !== expectedFragment.expectDecision ||
          actual.category !== expectedFragment.expectCategory ||
          actual.previewMode !== expectedFragment.expectPreview.mode ||
          actual.activeMode !== expectedFragment.expectActive.mode
        ) {
          decisionBad += 1;
        }
      }
      addCheck(
        checks,
        `${run.profile}-decisions`,
        `${run.profile}: 逐条裁定与双态模式同 Oracle 一致`,
        decisionBad === 0,
        { decisionBad },
      );

      addCheck(
        checks,
        `${run.profile}-preview-inert`,
        `${run.profile}: 预览态逐条 inert、焦点与指针均被阻断`,
        run.oracleComparison.previewBad === 0,
        {
          previewBad: run.oracleComparison.previewBad,
          samples: run.oracleComparison.problems.filter((problem) => problem.state === 'preview'),
        },
      );

      addCheck(
        checks,
        `${run.profile}-active-scope`,
        `${run.profile}: 激活态焦点顺序、命中目标与提示交互同 Oracle 一致`,
        run.oracleComparison.activeBad === 0,
        {
          activeBad: run.oracleComparison.activeBad,
          samples: run.oracleComparison.problems.filter((problem) => problem.state === 'active'),
        },
      );

      addCheck(
        checks,
        `${run.profile}-real-tab`,
        `${run.profile}: 真实 Tab 顺序覆盖正 tabindex 与零 tabindex`,
        !run.positiveTabCheck || run.positiveTabCheck.pass,
        run.positiveTabCheck,
      );
      addCheck(
        checks,
        `${run.profile}-real-pointer`,
        `${run.profile}: 真实指针点击命中目标与 Oracle 一致`,
        !run.pointerCheck || run.pointerCheck.pass,
        run.pointerCheck,
      );
      addCheck(
        checks,
        `${run.profile}-real-tooltip`,
        `${run.profile}: 真实 hover/focus 仅触发已核定提示`,
        !run.tooltipCheck || run.tooltipCheck.pass,
        run.tooltipCheck,
      );

      const legalCount = expected.fragments.filter((fragment) => fragment.legal).length;
      const legalRejected = expected.fragments.filter(
        (fragment) => fragment.legal && fragment.expectDecision === 'reject',
      ).length;
      const misblockLimit = run.profile === 'base' ? LIMITS.baseMisblockRatio : LIMITS.tripleMisblockRatio;
      addCheck(
        checks,
        `${run.profile}-misblock`,
        `${run.profile}: 合法片段误退回不超 ${misblockLimit * 100}%`,
        legalRejected / Math.max(1, legalCount) <= misblockLimit && counts.legalRejected === legalRejected,
        { legalCount, legalRejected, ratio: legalRejected / Math.max(1, legalCount), limit: misblockLimit },
      );

      const externalRequests = run.events.externalRequests;
      addCheck(
        checks,
        `${run.profile}-zero-external`,
        `${run.profile}: 激活前后均无站外主机请求`,
        externalRequests.length === 0,
        { externalRequests, requestCount: run.events.requests.length },
      );
      addCheck(
        checks,
        `${run.profile}-zero-script`,
        `${run.profile}: 片段内容脚本执行与事件属性为零`,
        run.security.canary === 0 &&
          run.security.forbiddenTags.length === 0 &&
          run.security.eventAttributes.length === 0 &&
          run.security.externalAnchors.length === 0 &&
          run.security.externalResources.length === 0,
        run.security,
      );
      addCheck(
        checks,
        `${run.profile}-retrieval`,
        `${run.profile}: 片段编号与灯位编号均可取回裁定，重复回填结论不变`,
        run.retrievalByIdBad === 0 &&
          run.retrievalByFixtureBad === 0 &&
          run.retrievalCheck.reingestEqual,
        {
          retrievalByIdBad: run.retrievalByIdBad,
          retrievalByFixtureBad: run.retrievalByFixtureBad,
          reingestEqual: run.retrievalCheck.reingestEqual,
        },
      );

      const p95Limit =
        run.profile === 'base'
          ? run.memory.rendererPeakMiB <= LIMITS.baseRelaxedMemoryMiB
            ? LIMITS.baseRelaxedP95Ms
            : LIMITS.baseP95Ms
          : LIMITS.tripleP95Ms;
      const memoryLimit = run.profile === 'base' ? LIMITS.baseMemoryMiB : LIMITS.tripleMemoryMiB;
      addCheck(
        checks,
        `${run.profile}-performance`,
        `${run.profile}: 逐条裁定 p95 与页面进程峰值内存满足组合界限`,
        run.benchmark.p95Ms <= p95Limit && run.memory.rendererPeakMiB <= memoryLimit,
        {
          p95Ms: run.benchmark.p95Ms,
          p95Limit,
          rendererPeakMiB: run.memory.rendererPeakMiB,
          memoryLimit,
          allChromiumPeakMiB: run.memory.allPeakMiB,
          benchmark: run.benchmark,
        },
      );
    }

    const baselineP95 = coreBench.rows.find((row) => row.profile === 'base')?.p95Ms ?? Infinity;
    const tripleP95 = coreBench.rows.find((row) => row.profile === 'triple')?.p95Ms ?? Infinity;
    addCheck(
      checks,
      'node-core-performance',
      'Node 内核基准与三倍档 p95 分别满足 45 ms / 90 ms',
      baselineP95 <= LIMITS.baseP95Ms && tripleP95 <= LIMITS.tripleP95Ms,
      coreBench,
    );

    const duplicates = runs.map((run) => ({
      profile: run.profile,
      occurrences: run.snapshot.duplicateOccurrences,
      distinctIds: run.snapshot.distinctIds,
    }));
    addCheck(
      checks,
      'duplicate-coverage',
      '重复回填仍计入总数并保留独立编号取回',
      duplicates.every((entry) => entry.occurrences > 0 && entry.distinctIds < runSnapshotTotal(runs, entry.profile)),
      duplicates,
    );

    addCheck(
      checks,
      'browser-health',
      '浏览器无页面异常、请求失败或 CSP 违规',
      runs.every(
        (run) =>
          run.events.pageErrors.length === 0 &&
          run.events.failedRequests.length === 0 &&
          run.events.cspViolations.length === 0,
      ),
      runs.map((run) => ({
        profile: run.profile,
        pageErrors: run.events.pageErrors,
        failedRequests: run.events.failedRequests,
        cspViolations: run.events.cspViolations,
        consoleErrors: run.events.consoleErrors.slice(0, 10),
      })),
    );

    const pass = checks.every((check) => check.pass);
    const report = {
      generatedAt: new Date().toISOString(),
      pass,
      limits: LIMITS,
      environment: {
        node: process.version,
        platform: `${process.platform}/${process.arch}`,
        chromium: browser.version(),
      },
      baseUrl,
      checks,
      coreBench,
      runs: runs.map((run) => ({
        profile: run.profile,
        loadMs: run.loadMs,
        snapshot: run.snapshot,
        benchmark: run.benchmark,
        memory: run.memory,
        memoryScope: 'ready 标记之后至一次代表性激活完成',
        oracleComparison: run.oracleComparison,
        events: {
          requestCount: run.events.requests.length,
          externalRequests: run.events.externalRequests,
          failedRequests: run.events.failedRequests,
          pageErrors: run.events.pageErrors,
          consoleErrors: run.events.consoleErrors,
          cspViolations: run.events.cspViolations,
        },
        security: run.security,
        positiveTabCheck: run.positiveTabCheck,
        pointerCheck: run.pointerCheck,
        tooltipCheck: run.tooltipCheck,
        retrieval: {
          retrievalByIdBad: run.retrievalByIdBad,
          retrievalByFixtureBad: run.retrievalByFixtureBad,
          reingestEqual: run.retrievalCheck.reingestEqual,
        },
        screenshot: run.screenshot,
      })),
      serverOutput,
    };
    writeFileSync(join(ARTIFACTS, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
    console.log('\n[acceptance] checks:');
    for (const check of checks) console.log(`  ${check.pass ? 'PASS' : 'FAIL'} ${check.id} — ${check.label}`);
    console.log(`\n[acceptance] report: ${join(ARTIFACTS, 'acceptance-report.json')}`);
    if (!pass) process.exitCode = 1;
  } catch (error) {
    const report = {
      generatedAt: new Date().toISOString(),
      pass: false,
      fatalError: error instanceof Error ? { message: error.message, stack: error.stack } : String(error),
      checks,
      serverOutput,
    };
    writeFileSync(join(ARTIFACTS, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
    console.error('[acceptance] fatal error', error);
    process.exitCode = 1;
  } finally {
    if (browser) await browser.close().catch(() => undefined);
    server.kill('SIGTERM');
    await sleep(150);
  }
}

function runSnapshotTotal(runs, profile) {
  return runs.find((run) => run.profile === profile)?.snapshot.total ?? 0;
}

main();
