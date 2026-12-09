#!/usr/bin/env node
// 巡检控制台交付验收：同一产物、同一批配置数据下，用真实 Chromium 测量全部 8 项要求。
// 输出 artifacts/acceptance-report.{json,md} 与 artifacts/gate-results.json，任一闸门失败退出码非 0。
import { chromium } from 'playwright-core';
import { spawn, execSync } from 'node:child_process';
import { createServer as createNetServer } from 'node:net';
import { mkdir, writeFile, readFile, mkdtemp, rm } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build as esbuildBuild } from 'esbuild';
import { scanDistDirectory, scanHttpResponses, distUrlList } from './lib/clues.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist');
const DATA_DIR = join(ROOT, 'data', 'inspection');
const ART = join(ROOT, 'artifacts');
const CACHE_DIR = join(ART, '.cache');

const TTI_SAMPLES = Number(process.env.ACCEPT_SAMPLES ?? 20);
const SCALE_SAMPLES = Number(process.env.ACCEPT_SCALE_SAMPLES ?? 11);
const QUICK = process.env.ACCEPT_QUICK === '1';

const PROFILES = {
  'normal-desktop': { viewport: { width: 1440, height: 900 }, touch: false, deviceScaleFactor: 1, throttle: null },
  'normal-tablet': { viewport: { width: 768, height: 1024 }, touch: true, deviceScaleFactor: 2, throttle: null },
  'restricted-desktop': {
    viewport: { width: 1440, height: 900 }, touch: false, deviceScaleFactor: 1,
    throttle: { latency: 180, down: 256 * 1024, up: 256 * 1024 },
  },
  'restricted-tablet': {
    viewport: { width: 768, height: 1024 }, touch: true, deviceScaleFactor: 2,
    throttle: { latency: 180, down: 256 * 1024, up: 256 * 1024 },
  },
};

const GATES = [];
function gate(id, requirement, name, passed, measured, threshold, extra = {}) {
  const record = { id, requirement, name, passed: Boolean(passed), measured: measured ?? null, threshold: threshold ?? null, ...extra };
  GATES.push(record);
  console.log(`${passed ? 'PASS' : 'FAIL'}  ${id}  ${name}  ${JSON.stringify(measured ?? '')}${threshold ? ` (限 ${threshold})` : ''}`);
  return record;
}

function percentileNearest(values, p) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(p * sorted.length) - 1);
  return sorted[index];
}

function percentileLinear(values, p) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const position = (sorted.length - 1) * p;
  const base = Math.floor(position);
  const fraction = position - base;
  return sorted[base] + (sorted[Math.min(sorted.length - 1, base + 1)] - sorted[base]) * fraction;
}

function normalizeText(value) {
  return String(value ?? '').replace(/\s+/g, '').trim();
}

function findChromium() {
  if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE && existsSync(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE)) {
    return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
  }
  const candidates = [
    '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
    '/home/liang/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome',
    '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome',
  ];
  return candidates.find((path) => existsSync(path)) ?? null;
}

function browserEnv() {
  const env = { ...process.env };
  const libDir = '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu';
  if (existsSync(join(libDir, 'libnss3.so'))) {
    env.LD_LIBRARY_PATH = env.LD_LIBRARY_PATH ? `${libDir}:${env.LD_LIBRARY_PATH}` : libDir;
  }
  if (FONT_CONFIG_FILE) env.FONTCONFIG_FILE = FONT_CONFIG_FILE;
  return env;
}

let FONT_CONFIG_FILE = '';

// 本运行环境的 HOME 被重定向到 runtime-home，fontconfig 默认扫描不到
// /home/liang/.local/share/fonts 下的 Noto Sans SC / 文泉驿；
// 生成显式 fonts.conf 并通过 FONTCONFIG_FILE 传给 Chromium，保证中文真实字形渲染。
async function ensureFontConfig() {
  const configDir = join(ART, 'fontconfig');
  await mkdir(configDir, { recursive: true });
  const candidateDirs = [
    '/home/liang/.local/share/fonts',
    '/home/liang/.fonts',
    join(process.env.HOME ?? '', '.local', 'share', 'fonts'),
    join(process.env.HOME ?? '', '.fonts'),
  ].filter((directory) => directory && existsSync(directory));
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
${candidateDirs.map((directory) => `  <dir>${directory}</dir>`).join('\n')}
  <cachedir>/tmp/inspection-fontconfig-cache</cachedir>
</fontconfig>
`;
  FONT_CONFIG_FILE = join(configDir, 'fonts.conf');
  await writeFile(FONT_CONFIG_FILE, xml, 'utf8');
  console.log(`[acceptance] fontconfig: ${FONT_CONFIG_FILE} dirs=${candidateDirs.length}`);
}

const CHROME_ARGS = [
  '--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--disable-setuid-sandbox',
  '--disable-extensions', '--disable-background-networking', '--disable-default-apps',
  '--disable-component-update', '--disable-sync', '--no-first-run', '--no-default-browser-check',
  '--disable-software-rasterizer',
];

function freePort() {
  return new Promise((resolvePromise, reject) => {
    const server = createNetServer();
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolvePromise(port));
    });
    server.on('error', reject);
  });
}

function startStaticServer(port) {
  return new Promise((resolvePromise, reject) => {
    const child = spawn(process.execPath, [join(ROOT, 'scripts', 'serve.mjs'), DIST, String(port)], {
      cwd: ROOT, env: process.env, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let settled = false;
    const onData = (chunk) => {
      const match = chunk.toString().match(/SERVE_READY http:\/\/127\.0\.0\.1:(\d+)\//);
      if (match && !settled) {
        settled = true;
        resolvePromise({ child, baseUrl: `http://127.0.0.1:${match[1]}` });
      }
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', () => {});
    child.on('error', reject);
    setTimeout(() => { if (!settled) reject(new Error('静态服务启动超时')); }, 15000);
  });
}

function classifyUrl(url) {
  if (url.includes('/help/img/')) return 'help-image';
  if (url.includes('/manuals/')) return 'device-manual';
  if (/\/help\/[^?#]+\.html/.test(url)) return 'help-page';
  return 'critical';
}

function attachNetworkCollector(client) {
  const requests = new Map();
  client.on('Network.requestWillBeSent', (event) => {
    requests.set(event.requestId, { url: event.request.url, type: event.type });
  });
  client.on('Network.responseReceived', (event) => {
    const record = requests.get(event.requestId) ?? { url: event.response.url };
    record.status = event.response.status;
    record.mime = event.response.mimeType;
    record.contentLength = Number(event.response.headers['content-length'] ?? 0);
    requests.set(event.requestId, record);
  });
  client.on('Network.loadingFinished', (event) => {
    const record = requests.get(event.requestId) ?? {};
    record.encoded = event.encodedDataLength ?? 0;
    record.finished = true;
    requests.set(event.requestId, record);
  });
  return {
    summary() {
      const byClass = { critical: 0, 'help-image': 0, 'device-manual': 0, 'help-page': 0 };
      const records = [...requests.values()].filter((r) => r.finished || r.encoded !== undefined);
      let total = 0;
      for (const record of records) {
        const cls = classifyUrl(record.url ?? '');
        const bytes = Number(record.encoded ?? record.contentLength ?? 0);
        if (byClass[cls] === undefined) byClass[cls] = 0;
        byClass[cls] += bytes;
        total += bytes;
      }
      return { byClass, total, requests: records.map((r) => ({ url: r.url, cls: classifyUrl(r.url ?? ''), bytes: Number(r.encoded ?? r.contentLength ?? 0), status: r.status ?? null, mime: r.mime ?? null })) };
    },
  };
}

async function applyProfile(page, profileName) {
  const profile = PROFILES[profileName];
  const client = await page.context().newCDPSession(page);
  await client.send('Network.enable');
  await client.send('Network.setCacheDisabled', { cacheDisabled: true });
  if (profile.throttle) {
    await client.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: profile.throttle.latency,
      downloadThroughput: profile.throttle.down,
      uploadThroughput: profile.throttle.up,
    });
  }
  return { client, collector: attachNetworkCollector(client) };
}

async function newContext(browser, profileName) {
  const profile = PROFILES[profileName];
  return browser.newContext({
    viewport: profile.viewport,
    hasTouch: profile.touch,
    deviceScaleFactor: profile.deviceScaleFactor,
  });
}

async function openPage(context, pageKind, batch, profileName, baseUrl, expectedCount) {
  const page = await context.newPage();
  const network = await applyProfile(page, profileName);
  const file = pageKind === 'rules' ? 'index.html' : 'devices.html';
  const url = `${baseUrl}/${file}?batch=${batch}`;
  const wallStart = Date.now();
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction((count) => {
    const state = window.__INSPECTION_CONSOLE__;
    return Boolean(state && state.ready && state.count === count);
  }, expectedCount, { timeout: 20000 });
  await page.waitForLoadState('load', { timeout: 10000 }).catch(() => undefined);
  await page.waitForTimeout(300);
  const clsReadyWindow = await page.evaluate(() => window.__INSPECTION_CONSOLE__?.clsAfterReady ?? 0);
  // 开启“完整呈现后”的干净 CLS 窗口，排除首屏原子渲染时刻的位移归属
  await page.evaluate(() => {
    const state = window.__INSPECTION_CONSOLE__;
    if (state) { state.clsAfterReady = 0; state.clsWindowStart = performance.now(); }
  });
  await page.waitForTimeout(250);
  const state = await page.evaluate(() => window.__INSPECTION_CONSOLE__);
  const timing = await page.evaluate(() => {
    const nav = performance.getEntriesByType('navigation')[0];
    const fcp = performance.getEntriesByName('first-contentful-paint')[0];
    return {
      domInteractiveMs: nav ? Number(nav.domInteractive.toFixed(2)) : null,
      loadEventEndMs: nav ? Number(nav.loadEventEnd.toFixed(2)) : null,
      fcpMs: fcp ? Number(fcp.startTime.toFixed(2)) : null,
    };
  });
  return { page, network: network.collector, state, timing, url, wallMs: Date.now() - wallStart, clsReadyWindow };
}

async function extractRules(page) {
  return page.evaluate(() => Array.from(document.querySelectorAll('#rule-list .row[data-rule-id]')).map((row) => {
    const fields = {};
    row.querySelectorAll('[data-field]').forEach((cell) => { fields[cell.dataset.field] = cell.textContent ?? ''; });
    const link = row.querySelector('a.help-link');
    return { id: row.dataset.ruleId, fields, helpHref: link?.getAttribute('href') ?? null };
  }));
}

async function extractDevices(page) {
  return page.evaluate(() => Array.from(document.querySelectorAll('#device-list .row[data-device-id]')).map((row) => {
    const fields = {};
    row.querySelectorAll('[data-field]').forEach((cell) => { fields[cell.dataset.field] = cell.textContent ?? ''; });
    const link = row.querySelector('a.manual-link');
    const badge = row.querySelector('.status-badge');
    return {
      id: row.dataset.deviceId,
      fields,
      manualHref: link?.getAttribute('href') ?? null,
      badgeStatus: badge?.dataset.status ?? null,
    };
  }));
}

const RULE_FIELD_MAP = ['code', 'itemName', 'unit', 'rangeText', 'methodCycle', 'helpLabel'];
const DEVICE_FIELD_MAP = ['deviceCode', 'deviceName', 'reading', 'status', 'locationModel', 'checkedAt', 'manualLabel'];

function compareRules(rendered, config) {
  const mismatches = [];
  const byId = new Map(rendered.map((row) => [row.id, row]));
  const duplicateIds = rendered.length - new Set(rendered.map((r) => r.id)).size;
  for (const rule of config.rules) {
    const row = byId.get(rule.id);
    if (!row) { mismatches.push({ id: rule.id, field: '__row__', expected: 'rendered row', actual: 'missing' }); continue; }
    for (const field of RULE_FIELD_MAP) {
      const expected = fmt.expectedRuleCell(rule, field);
      const actual = row.fields[field] ?? '';
      if (normalizeText(actual) !== normalizeText(expected)) {
        mismatches.push({ id: rule.id, field, expected, actual: actual.slice(0, 120) });
      }
    }
    if (row.helpHref !== rule.helpUrl) {
      mismatches.push({ id: rule.id, field: 'helpUrl', expected: rule.helpUrl, actual: row.helpHref });
    }
  }
  return { rowCount: rendered.length, expectedCount: config.rules.length, duplicateIds, mismatches };
}

function compareDevices(rendered, config) {
  const mismatches = [];
  const byId = new Map(rendered.map((row) => [row.id, row]));
  const duplicateIds = rendered.length - new Set(rendered.map((r) => r.id)).size;
  for (const device of config.devices) {
    const row = byId.get(device.id);
    if (!row) { mismatches.push({ id: device.id, field: '__row__', expected: 'rendered row', actual: 'missing' }); continue; }
    for (const field of DEVICE_FIELD_MAP) {
      const expected = fmt.expectedDeviceCell(device, field);
      const actual = row.fields[field] ?? '';
      if (normalizeText(actual) !== normalizeText(expected)) {
        mismatches.push({ id: device.id, field, expected, actual: actual.slice(0, 120) });
      }
    }
    if (row.manualHref !== device.manualUrl) {
      mismatches.push({ id: device.id, field: 'manualUrl', expected: device.manualUrl, actual: row.manualHref });
    }
    if (row.badgeStatus !== device.status) {
      mismatches.push({ id: device.id, field: 'badgeStatus', expected: device.status, actual: row.badgeStatus });
    }
  }
  return { rowCount: rendered.length, expectedCount: config.devices.length, duplicateIds, mismatches };
}

async function runInteractions(page, kind, mode) {
  const full = mode === 'full';
  const chipSelector = kind === 'rules' ? '#category-chips .chip' : '#status-chips .chip';
  const searchSelector = kind === 'rules' ? '#rule-search' : '#device-search';
  const rowSelector = kind === 'rules' ? '.rule-row' : '.device-row';
  const chipCount = await page.locator(chipSelector).count();
  const chipLimit = full ? chipCount : Math.min(3, chipCount);
  for (let i = 0; i < chipLimit; i += 1) {
    await page.locator(chipSelector).nth(i).click({ timeout: 5000 });
    await page.waitForTimeout(12);
  }
  const search = page.locator(searchSelector);
  const queries = full ? ['油温', 'GZ-DQ', '消防', '正常', ''] : ['变压器', ''];
  for (const keyword of queries) {
    await search.fill(keyword, { timeout: 5000 });
    await page.waitForTimeout(12);
  }
  const rowCount = await page.locator(rowSelector).count();
  const rowLimit = full ? Math.min(8, rowCount) : Math.min(3, rowCount);
  for (let i = 0; i < rowLimit; i += 1) {
    await page.locator(rowSelector).nth(i).click({ timeout: 5000 });
    await page.waitForSelector('[role="dialog"]', { timeout: 5000 });
    await page.locator('.modal [data-modal-close]').first().click({ timeout: 5000 });
    await page.waitForSelector('[role="dialog"]', { state: 'detached', timeout: 5000 });
    await page.waitForTimeout(8);
  }
  await page.locator(rowSelector).first().focus();
  await page.keyboard.press('Enter');
  await page.waitForSelector('[role="dialog"]', { timeout: 5000 });
  await page.keyboard.press('Escape');
  await page.waitForSelector('[role="dialog"]', { state: 'detached', timeout: 5000 });
  await page.waitForTimeout(160);
  return page.evaluate(() => {
    const state = window.__INSPECTION_CONSOLE__;
    return {
      interactions: (state?.interactions ?? []).map((s) => ({ ...s })),
      eventTimings: (state?.eventTimings ?? []).map((s) => ({ ...s })),
      clsAfterReady: state?.clsAfterReady ?? 0,
    };
  });
}

function latencyStats(samples) {
  const values = samples.map((s) => s.ms).filter((v) => Number.isFinite(v));
  return {
    count: values.length,
    p95Nearest: Number(percentileNearest(values, 0.95)?.toFixed(2) ?? null),
    p95Linear: Number(percentileLinear(values, 0.95)?.toFixed(2) ?? null),
    median: Number(percentileLinear(values, 0.5)?.toFixed(2) ?? null),
    max: Number(Math.max(0, ...values).toFixed(2)),
  };
}

function eventTimingStats(entries) {
  const values = entries.map((e) => e.duration).filter((v) => Number.isFinite(v));
  return {
    count: values.length,
    p95Nearest: Number(percentileNearest(values, 0.95)?.toFixed(2) ?? null),
    p95Linear: Number(percentileLinear(values, 0.95)?.toFixed(2) ?? null),
    max: Number(Math.max(0, ...values).toFixed(2)),
  };
}

/* ---------------- 主流程 ---------------- */

await mkdir(ART, { recursive: true });
await mkdir(CACHE_DIR, { recursive: true });
await ensureFontConfig();
const startedAt = new Date().toISOString();
console.log(`[acceptance] Node ${process.version}，样本数 TTI=${TTI_SAMPLES} scale=${SCALE_SAMPLES} quick=${QUICK}`);

const chromiumPath = findChromium();
if (!chromiumPath) throw new Error('未找到可用 Chromium');
console.log(`[acceptance] Chromium: ${chromiumPath}`);

// 编译与页面共用的字段格式化口径
const formatOut = join(CACHE_DIR, 'format.mjs');
await esbuildBuild({
  entryPoints: [join(ROOT, 'src', 'shared', 'format.ts')],
  bundle: true, format: 'esm', outfile: formatOut, logLevel: 'silent',
});
const fmt = await import(pathToFileURL(formatOut).href);

const loadConfig = async (batch, kind) => JSON.parse(await readFile(join(DATA_DIR, batch, `${kind}.json`), 'utf8'));
const configs = {
  original: { rules: await loadConfig('original', 'rules'), devices: await loadConfig('original', 'devices') },
  scale3: { rules: await loadConfig('scale3', 'rules'), devices: await loadConfig('scale3', 'devices') },
};

const port = await freePort();
const server = await startStaticServer(port);
const baseUrl = server.baseUrl;
console.log(`[acceptance] 静态服务 ${baseUrl}`);

const report = {
  startedAt,
  node: process.version,
  chromium: chromiumPath,
  baseUrl,
  samples: { tti: TTI_SAMPLES, scale: SCALE_SAMPLES, quick: QUICK },
  profiles: Object.fromEntries(Object.entries(PROFILES).map(([name, p]) => [name, { viewport: p.viewport, throttle: p.throttle }])),
  gates: GATES,
};
let browser = null;

try {
  /* 1. 零映射线索：产物目录 + 实际 HTTP 响应 + 额外探测 */
  console.log('\n== 1. 映射线索扫描（产物 + 静态响应） ==');
  const distScan = await scanDistDirectory(DIST);
  const httpUrls = distUrlList(distScan.scanned);
  const httpScan = await scanHttpResponses(baseUrl, httpUrls);
  const probeFindings = [];
  const extraProbes = {};
  const probeUrls = ['/assets/', '/assets/does-not-exist.js.map', '/%2e%2e/%2e%2e/package.json', '/scripts/acceptance.mjs'];
  for (const pathname of probeUrls) {
    const response = await fetch(new URL(pathname, baseUrl), { redirect: 'manual' });
    extraProbes[pathname] = { status: response.status, contentType: response.headers.get('content-type') };
    const body = await response.text();
    if (pathname.endsWith('.map') && response.status === 200) {
      probeFindings.push({ ruleId: 'SM-PROBE', kind: 'sourcemap', target: pathname, matched: 'map reachable' });
    }
    if (pathname === '/assets/' && response.status === 200 && body.includes('Index of')) {
      probeFindings.push({ ruleId: 'MP-LISTING', kind: 'module-path', target: pathname, matched: 'directory listing' });
    }
    if (pathname.includes('..') && response.status === 200 && body.includes('"name"')) {
      probeFindings.push({ ruleId: 'PV-TRAVERSAL', kind: 'provenance', target: pathname, matched: 'path traversal reached project file' });
    }
    if (pathname.endsWith('acceptance.mjs') && response.status === 200) {
      probeFindings.push({ ruleId: 'PV-SCRIPT', kind: 'provenance', target: pathname, matched: 'scripts directory served' });
    }
  }
  const clueFindings = [...distScan.findings, ...httpScan.findings, ...probeFindings];
  const clueReport = {
    clueEntryCount: clueFindings.length,
    distFileCount: distScan.fileCount,
    httpUrlCount: httpUrls.length,
    extraProbes,
    findings: clueFindings,
    httpResponses: httpScan.responses.map((r) => ({ url: r.url, status: r.status, headers: r.headers })),
  };
  await writeFile(join(ART, 'clue-report.json'), JSON.stringify(clueReport, null, 2), 'utf8');
  report.clues = { clueEntryCount: clueFindings.length, distFileCount: distScan.fileCount, httpUrlCount: httpUrls.length, findings: clueFindings };
  gate('G1', '要求1/8：产物与静态响应零映射线索', '映射引用线索条目数为 0', clueFindings.length === 0,
    { clueEntries: clueFindings.length, distFiles: distScan.fileCount, httpUrls: httpUrls.length }, 0,
    { findings: clueFindings.slice(0, 20) });

  // 泛化哈希文件名结构检查
  const assetFiles = distScan.scanned.filter((s) => s.target.startsWith('dist/assets/')).map((s) => s.target.replace('dist/', ''));
  const badNames = assetFiles.filter((name) => !/^assets\/[A-Za-z0-9_-]{8}\.(js|css)$/.test(name));
  const mapFiles = distScan.scanned.filter((s) => /\.map$/i.test(s.target));
  gate('G1b', '要求1：产物文件名无模块语义且无 map 文件', 'assets 全部哈希泛化命名、无 .map', badNames.length === 0 && mapFiles.length === 0,
    { assetFiles, badNames, mapFiles: mapFiles.map((m) => m.target) }, 0);

  browser = await chromium.launch({
    executablePath: chromiumPath,
    headless: true,
    args: CHROME_ARGS,
    env: browserEnv(),
  });
  const browserVersion = await browser.version();
  console.log(`[acceptance] 浏览器 ${browserVersion}`);

  /* 2. 16 格矩阵：2 网络 × 2 视口 × 2 页 × 2 批，逐字段比对 + CLS + 轻交互 + 字节归属 */
  console.log('\n== 2. 全条件矩阵（正确性 / CLS / 字节） ==');
  const matrix = [];
  const allInteractionSamples = [];
  const allEventTimings = [];
  const clsObservations = [];
  const byteRatios = [];
  let correctnessFailure = null;

  for (const profileName of Object.keys(PROFILES)) {
    for (const pageKind of ['rules', 'devices']) {
      for (const batch of ['original', 'scale3']) {
        const expected = configs[batch][pageKind];
        const expectedCount = pageKind === 'rules' ? expected.rules.length : expected.devices.length;
        const context = await newContext(browser, profileName);
        const opened = await openPage(context, pageKind, batch, profileName, baseUrl, expectedCount);
        const rendered = pageKind === 'rules' ? await extractRules(opened.page) : await extractDevices(opened.page);
        const comparison = pageKind === 'rules'
          ? compareRules(rendered, configs[batch].rules)
          : compareDevices(rendered, configs[batch].devices);
        const clsClean = opened.state.clsAfterReady ?? 0;
        const clsAtLoad = Math.max(opened.clsReadyWindow ?? 0, clsClean);
        clsObservations.push({ profile: profileName, page: pageKind, batch, clsReadyWindow: Number((opened.clsReadyWindow ?? 0).toFixed(4)), clsCleanWindow: Number(clsClean.toFixed(4)), clsAfterReady: Number(clsAtLoad.toFixed(4)), clsTotal: Number((opened.state.cls ?? 0).toFixed(4)) });
        const shotDir = join(ART, 'screenshots');
        await mkdir(shotDir, { recursive: true });
        await opened.page.screenshot({ path: join(shotDir, `${profileName}-${pageKind}-${batch}.png`), fullPage: false }).catch(() => undefined);
        const light = QUICK ? null : await runInteractions(opened.page, pageKind, 'light');
        if (light) {
          light.interactions.forEach((s) => allInteractionSamples.push({ ...s, profile: profileName, page: pageKind, batch }));
          light.eventTimings.forEach((s) => allEventTimings.push({ ...s, profile: profileName, page: pageKind, batch }));
        }
        const bytes = opened.network.summary();
        const deferredNamed = bytes.byClass['help-image'] + bytes.byClass['device-manual'];
        const ratio = bytes.total > 0 ? deferredNamed / bytes.total : 0;
        byteRatios.push({ profile: profileName, page: pageKind, batch, totalBytes: bytes.total, byClass: bytes.byClass, deferredNamedBytes: deferredNamed, ratio: Number(ratio.toFixed(6)), requests: bytes.requests.length });
        const cell = {
          profile: profileName, page: pageKind, batch,
          readyAtMs: Number(opened.state.readyAt.toFixed(2)),
          wallMs: opened.wallMs, timing: opened.timing,
          rowCount: comparison.rowCount, expectedCount: comparison.expectedCount,
          duplicateIds: comparison.duplicateIds, mismatchCount: comparison.mismatches.length,
          mismatches: comparison.mismatches.slice(0, 10),
          clsAfterReady: Number(clsAtLoad.toFixed(4)), clsReadyWindow: Number((opened.clsReadyWindow ?? 0).toFixed(4)), clsCleanWindow: Number(clsClean.toFixed(4)),
          byteRatio: Number(ratio.toFixed(6)),
        };
        matrix.push(cell);
        console.log(`  ${profileName.padEnd(20)} ${pageKind.padEnd(8)} ${batch.padEnd(8)} rows=${cell.rowCount}/${cell.expectedCount} mismatches=${cell.mismatchCount} ready=${cell.readyAtMs}ms cls=${cell.clsAfterReady} bytes=${bytes.total}`);
        if (comparison.mismatches.length > 0 && !correctnessFailure) {
          correctnessFailure = { cell, mismatches: comparison.mismatches.slice(0, 20) };
        }
        await context.close();
      }
    }
  }
  await writeFile(join(ART, 'correctness-report.json'), JSON.stringify({ matrix, failure: correctnessFailure }, null, 2), 'utf8');

  const matrixMismatches = matrix.reduce((sum, cell) => sum + cell.mismatchCount, 0);
  const matrixCountOk = matrix.every((c) => c.rowCount === c.expectedCount && c.duplicateIds === 0);
  gate('G2', '要求1/6：原始批两页逐字段一致', 'original 批规则/设备字段、单位、状态、链接零错配且条目数一致',
    matrixMismatches === 0 && matrixCountOk && matrix.every((c) => c.batch !== 'original' || c.mismatchCount === 0),
    { cells: matrix.filter((c) => c.batch === 'original').length, totalMismatches: matrixMismatches }, 0);
  gate('G3', '要求5/8：三倍批正确性不放宽', 'scale3 批 252 规则 / 216 设备逐字段零错配',
    matrix.every((c) => c.batch !== 'scale3' || (c.mismatchCount === 0 && c.rowCount === c.expectedCount)),
    { scale3Cells: matrix.filter((c) => c.batch === 'scale3').length, mismatches: matrix.filter((c) => c.batch === 'scale3').reduce((s, c) => s + c.mismatchCount, 0) }, 0);
  gate('G12', '要求6/8：四条件 × 两页 × 两批 16 格全覆盖', '常规/受限 × 桌面/平板下均完成可交互与完整呈现',
    matrix.length === 16 && matrix.every((c) => c.readyAtMs > 0 && c.rowCount === c.expectedCount),
    { cells: matrix.length }, 16);

  const maxCls = Math.max(...clsObservations.map((c) => c.clsAfterReady));
  await writeFile(join(ART, 'cls-report.json'), JSON.stringify({ observations: clsObservations, maxAfterReady: maxCls }, null, 2), 'utf8');
  gate('G8', '要求4：可交互后累计布局偏移 ≤ 0.1', '16 格首屏加载窗口 CLS 最大值', maxCls <= 0.1, { maxCls: Number(maxCls.toFixed(4)), observations: clsObservations }, 0.1);

  const maxByteRatio = Math.max(...byteRatios.map((b) => b.ratio));
  const totalDeferredNamed = byteRatios.reduce((sum, b) => sum + b.deferredNamedBytes, 0);
  await writeFile(join(ART, 'byte-attribution.json'), JSON.stringify({ cells: byteRatios, maxRatio: maxByteRatio, totalDeferredNamedBytes: totalDeferredNamed }, null, 2), 'utf8');
  gate('G7', '要求3：首屏不呈现资源字节占比 ≤ 12%', '帮助附图 + 设备详册在首屏捕获中占比最大值',
    maxByteRatio <= 0.12 && totalDeferredNamed === 0,
    { maxRatio: Number(maxByteRatio.toFixed(6)), threshold: 0.12, totalDeferredNamedBytes: totalDeferredNamed }, 0.12);

  /* 3. TTI 95 分位（规则页为主闸门，设备页同门槛自检） */
  console.log(`\n== 3. TTI 采样（每格 ${TTI_SAMPLES} 次冷缓存导航） ==`);
  const ttiResults = {};
  const ttiByteAgg = { totalBytes: 0, deferredNamedBytes: 0, runs: 0 };
  for (const profileName of ['normal-desktop', 'restricted-desktop']) {
    for (const pageKind of ['rules', 'devices']) {
      const key = `${profileName}:${pageKind}:original`;
      const samples = [];
      const byteSamples = [];
      for (let i = 0; i < TTI_SAMPLES; i += 1) {
        const context = await newContext(browser, profileName);
        const expectedCount = pageKind === 'rules' ? configs.original.rules.rules.length : configs.original.devices.devices.length;
        const opened = await openPage(context, pageKind, 'original', profileName, baseUrl, expectedCount);
        samples.push(opened.state.readyAt);
        const byteSummary = opened.network.summary();
        byteSamples.push(byteSummary);
        ttiByteAgg.totalBytes += byteSummary.total;
        ttiByteAgg.deferredNamedBytes += byteSummary.byClass['help-image'] + byteSummary.byClass['device-manual'];
        ttiByteAgg.runs += 1;
        await context.close();
        if (QUICK) break;
      }
      const stats = {
        n: samples.length,
        p95Nearest: Number(percentileNearest(samples, 0.95).toFixed(2)),
        p95Linear: Number(percentileLinear(samples, 0.95).toFixed(2)),
        median: Number(percentileLinear(samples, 0.5).toFixed(2)),
        max: Number(Math.max(...samples).toFixed(2)),
        samples: samples.map((v) => Number(v.toFixed(2))),
      };
      ttiResults[key] = stats;
      const avgTotalBytes = byteSamples.reduce((s, b) => s + b.total, 0) / byteSamples.length;
      console.log(`  ${key} p95(nearest)=${stats.p95Nearest}ms p95(linear)=${stats.p95Linear}ms median=${stats.median} max=${stats.max} avgWireBytes=${Math.round(avgTotalBytes)}`);
    }
  }
  report.performance = report.performance ?? {};
  report.performance.tti = ttiResults;
  gate('G4', '要求2：常规网络规则列表可点击 TTI p95 ≤ 2.0s', 'normal-desktop / rules / original',
    ttiResults['normal-desktop:rules:original'].p95Nearest <= 2000,
    { p95NearestMs: ttiResults['normal-desktop:rules:original'].p95Nearest, p95LinearMs: ttiResults['normal-desktop:rules:original'].p95Linear, n: ttiResults['normal-desktop:rules:original'].n }, 2000);
  gate('G5', '要求2：受限网络规则列表可点击 TTI p95 ≤ 3.2s', 'restricted-desktop / rules / original（180ms RTT, 256KiB/s）',
    ttiResults['restricted-desktop:rules:original'].p95Nearest <= 3200,
    { p95NearestMs: ttiResults['restricted-desktop:rules:original'].p95Nearest, p95LinearMs: ttiResults['restricted-desktop:rules:original'].p95Linear, n: ttiResults['restricted-desktop:rules:original'].n }, 3200);
  gate('G4b', '要求8：设备页两档网络 TTI 同门槛自检', 'devices 页 normal ≤2000 / restricted ≤3200',
    ttiResults['normal-desktop:devices:original'].p95Nearest <= 2000 && ttiResults['restricted-desktop:devices:original'].p95Nearest <= 3200,
    { normalP95: ttiResults['normal-desktop:devices:original'].p95Nearest, restrictedP95: ttiResults['restricted-desktop:devices:original'].p95Nearest }, '2000/3200');

  /* 4. 完整交互时延序列（两页 × 两网络，full 序列） */
  console.log('\n== 4. 交互响应时延（真实点击/输入序列） ==');
  const interactionSuite = {};
  for (const profileName of ['normal-desktop', 'restricted-desktop']) {
    for (const pageKind of ['rules', 'devices']) {
      const context = await newContext(browser, profileName);
      const expectedCount = pageKind === 'rules' ? configs.original.rules.rules.length : configs.original.devices.devices.length;
      const opened = await openPage(context, pageKind, 'original', profileName, baseUrl, expectedCount);
      const result = await runInteractions(opened.page, pageKind, QUICK ? 'light' : 'full');
      result.interactions.forEach((s) => allInteractionSamples.push({ ...s, profile: profileName, page: pageKind, batch: 'original' }));
      result.eventTimings.forEach((s) => allEventTimings.push({ ...s, profile: profileName, page: pageKind, batch: 'original' }));
      const stats = latencyStats(result.interactions);
      const eventStats = eventTimingStats(result.eventTimings);
      interactionSuite[`${profileName}:${pageKind}`] = { app: stats, eventTiming: eventStats };
      console.log(`  ${profileName} ${pageKind}: app p95=${stats.p95Nearest}ms max=${stats.max} n=${stats.count} | event p95=${eventStats.p95Nearest}ms max=${eventStats.max} n=${eventStats.count}`);
      await context.close();
    }
  }
  const pooledInteraction = latencyStats(allInteractionSamples);
  const pooledEvent = eventTimingStats(allEventTimings);
  report.performance.interactions = { suite: interactionSuite, pooledApp: pooledInteraction, pooledEventTiming: pooledEvent };
  await writeFile(join(ART, 'performance-report.json'), JSON.stringify({ tti: ttiResults, interactions: report.performance.interactions }, null, 2), 'utf8');
  gate('G6', '要求2/7：页面内交互响应时延 p95 ≤ 200ms', '应用埋点 + 浏览器 Event Timing 双口径池化',
    pooledInteraction.p95Nearest <= 200 && pooledEvent.p95Nearest <= 200,
    { appP95NearestMs: pooledInteraction.p95Nearest, appMaxMs: pooledInteraction.max, eventP95NearestMs: pooledEvent.p95Nearest, eventMaxMs: pooledEvent.max, samples: pooledInteraction.count }, 200);

  /* 5. 三倍规模倍率 + 三倍交互时延（常规网络） */
  console.log('\n== 5. 三倍规模倍率与交互 ==');
  const scale = { ratio: {}, scale3Interaction: null };
  for (const pageKind of ['rules', 'devices']) {
    const counts = {
      original: pageKind === 'rules' ? configs.original.rules.rules.length : configs.original.devices.devices.length,
      scale3: pageKind === 'rules' ? configs.scale3.rules.rules.length : configs.scale3.devices.devices.length,
    };
    const series = {};
    for (const batch of ['original', 'scale3']) {
      const samples = [];
      for (let i = 0; i < SCALE_SAMPLES; i += 1) {
        const context = await newContext(browser, 'normal-desktop');
        const opened = await openPage(context, pageKind, batch, 'normal-desktop', baseUrl, counts[batch]);
        samples.push(opened.state.readyAt);
        await context.close();
        if (QUICK && i >= 2) break;
      }
      series[batch] = {
        n: samples.length,
        p95Nearest: percentileNearest(samples, 0.95),
        p95Linear: percentileLinear(samples, 0.95),
        median: percentileLinear(samples, 0.5),
      };
    }
    const ratioP95 = series.scale3.p95Linear / series.original.p95Linear;
    const ratioMedian = series.scale3.median / series.original.median;
    scale.ratio[pageKind] = {
      original: { p95Linear: Number(series.original.p95Linear.toFixed(2)), median: Number(series.original.median.toFixed(2)) },
      scale3: { p95Linear: Number(series.scale3.p95Linear.toFixed(2)), median: Number(series.scale3.median.toFixed(2)) },
      ratioP95Linear: Number(ratioP95.toFixed(3)),
      ratioMedian: Number(ratioMedian.toFixed(3)),
    };
    console.log(`  ${pageKind}: original p95=${scale.ratio[pageKind].original.p95Linear}ms -> scale3 p95=${scale.ratio[pageKind].scale3.p95Linear}ms ratioP95=${ratioP95.toFixed(2)} ratioMedian=${ratioMedian.toFixed(2)}`);
  }
  // 三倍批交互时延
  {
    const context = await newContext(browser, 'normal-desktop');
    const opened = await openPage(context, 'rules', 'scale3', 'normal-desktop', baseUrl, configs.scale3.rules.rules.length);
    const result = await runInteractions(opened.page, 'rules', QUICK ? 'light' : 'full');
    scale.scale3Interaction = latencyStats(result.interactions);
    scale.scale3EventTiming = eventTimingStats(result.eventTimings);
    await context.close();
    console.log(`  scale3 rules interaction app p95=${scale.scale3Interaction.p95Nearest}ms max=${scale.scale3Interaction.max}`);
  }
  report.scale = scale;
  await writeFile(join(ART, 'scale-report.json'), JSON.stringify(scale, null, 2), 'utf8');
  gate('G9', '要求5：三倍批首屏可交互 ≤ 原始 1.8 倍', '两页 p95 线性分位倍率（常规网络）',
    scale.ratio.rules.ratioP95Linear <= 1.8 && scale.ratio.devices.ratioP95Linear <= 1.8,
    { rulesRatio: scale.ratio.rules.ratioP95Linear, devicesRatio: scale.ratio.devices.ratioP95Linear, rulesMedianRatio: scale.ratio.rules.ratioMedian, devicesMedianRatio: scale.ratio.devices.ratioMedian }, 1.8);
  gate('G10', '要求5：三倍批交互时延 p95 ≤ 200ms', 'scale3 规则页 full 交互序列',
    scale.scale3Interaction.p95Nearest <= 200 && scale.scale3EventTiming.p95Nearest <= 200,
    { appP95: scale.scale3Interaction.p95Nearest, eventP95: scale.scale3EventTiming.p95Nearest, appMax: scale.scale3Interaction.max }, 200);

  /* 6. 入口切换（含批次保持、切换 CLS、切换交互） */
  console.log('\n== 6. 入口切换 ==');
  const switchReport = { chains: [], interactionSamples: [] };
  async function switchChain(profileName, batch, rounds) {
    const context = await newContext(browser, profileName);
    const chain = { profile: profileName, batch, hops: [] };
    let opened = await openPage(context, 'rules', batch, profileName, baseUrl, batch === 'scale3' ? configs.scale3.rules.rules.length : configs.original.rules.rules.length);
    let switchLatencySamples = [];
    for (let round = 0; round < rounds; round += 1) {
      // rules -> devices
      const clickWall = Date.now();
      await opened.page.click('nav.topnav a[data-nav="devices"]', { timeout: 5000 });
      await opened.page.waitForFunction((count) => {
        const s = window.__INSPECTION_CONSOLE__;
        return Boolean(s && s.ready && s.count === count && s.page === 'devices');
      }, batch === 'scale3' ? configs.scale3.devices.devices.length : configs.original.devices.devices.length, { timeout: 20000 });
      await opened.page.waitForLoadState('load', { timeout: 10000 }).catch(() => undefined);
      await opened.page.waitForTimeout(250);
      const devState = await opened.page.evaluate(() => window.__INSPECTION_CONSOLE__);
      const navHref = await opened.page.getAttribute('nav.topnav a[data-nav="rules"]', 'href');
      const devInter = await runInteractions(opened.page, 'devices', 'light');
      switchLatencySamples.push(...devInter.interactions);
      chain.hops.push({ from: 'rules', to: 'devices', round, readyAtMs: Number(devState.readyAt.toFixed(2)), wallMs: Date.now() - clickWall, clsAfterReady: Number((devState.clsAfterReady ?? 0).toFixed(4)), rulesNavHref: navHref, interactionCount: devInter.interactions.length });
      // devices -> rules
      const clickWall2 = Date.now();
      await opened.page.click('nav.topnav a[data-nav="rules"]', { timeout: 5000 });
      await opened.page.waitForFunction((count) => {
        const s = window.__INSPECTION_CONSOLE__;
        return Boolean(s && s.ready && s.count === count && s.page === 'rules');
      }, batch === 'scale3' ? configs.scale3.rules.rules.length : configs.original.rules.rules.length, { timeout: 20000 });
      await opened.page.waitForLoadState('load', { timeout: 10000 }).catch(() => undefined);
      await opened.page.waitForTimeout(250);
      const ruleState = await opened.page.evaluate(() => window.__INSPECTION_CONSOLE__);
      const devNavHref = await opened.page.getAttribute('nav.topnav a[data-nav="devices"]', 'href');
      const ruleInter = await runInteractions(opened.page, 'rules', 'light');
      switchLatencySamples.push(...ruleInter.interactions);
      chain.hops.push({ from: 'devices', to: 'rules', round, readyAtMs: Number(ruleState.readyAt.toFixed(2)), wallMs: Date.now() - clickWall2, clsAfterReady: Number((ruleState.clsAfterReady ?? 0).toFixed(4)), devicesNavHref: devNavHref, interactionCount: ruleInter.interactions.length });
    }
    const stats = latencyStats(switchLatencySamples);
    chain.interaction = stats;
    switchReport.interactionSamples.push(...switchLatencySamples);
    switchReport.chains.push(chain);
    await context.close();
    console.log(`  switch ${profileName} ${batch}: hops=${chain.hops.length} maxCls=${Math.max(...chain.hops.map((h) => h.clsAfterReady))} interactionP95=${stats.p95Nearest}`);
    return chain;
  }
  const chainNormal = await switchChain('normal-desktop', 'original', QUICK ? 1 : 3);
  const chainScale = await switchChain('normal-desktop', 'scale3', 1);
  const chainRestricted = await switchChain('restricted-desktop', 'original', QUICK ? 1 : 2);
  await writeFile(join(ART, 'switch-report.json'), JSON.stringify(switchReport, null, 2), 'utf8');
  const allSwitchCls = [...chainNormal.hops, ...chainScale.hops, ...chainRestricted.hops].map((h) => h.clsAfterReady);
  const switchClsMax = Math.max(...allSwitchCls);
  const switchLatencyPool = latencyStats(switchReport.interactionSamples);
  const scaleHrefOk = chainScale.hops.every((h) => (h.devicesNavHref ?? '').includes('batch=scale3') || (h.rulesNavHref ?? '').includes('batch=scale3'));
  gate('G13', '要求7：入口切换对应成立、切换交互 p95 ≤200、切换 CLS ≤0.1', '三链（常规原始/常规三倍/受限原始）往返切换',
    switchClsMax <= 0.1 && switchLatencyPool.p95Nearest <= 200 && scaleHrefOk && chainScale.hops.length >= 2,
    { maxCls: Number(switchClsMax.toFixed(4)), interactionP95: switchLatencyPool.p95Nearest, interactionSamples: switchLatencyPool.count, scaleBatchKept: scaleHrefOk, hops: allSwitchCls.length },
    'CLS≤0.1 / p95≤200ms');

  /* 7. 按需资源可达性与首屏未请求证据 */
  console.log('\n== 7. 帮助附图 / 设备详册按需加载验证 ==');
  const onDemand = { httpAssets: [], popup: null, inPageFetch: null, firstScreenDeferredRequests: [] };
  for (const pathname of [
    '/help/rules-help.html', '/help/devices-help.html',
    '/help/img/rules-overview.png', '/help/img/field-unit-map.png', '/help/img/status-legend.png',
    ...configs.original.devices.devices.map((d) => d.manualUrl).filter((v, i, arr) => arr.indexOf(v) === i),
  ]) {
    const response = await fetch(new URL(pathname, baseUrl));
    const buffer = Buffer.from(await response.arrayBuffer());
    onDemand.httpAssets.push({ path: pathname, status: response.status, contentType: response.headers.get('content-type'), bytes: buffer.length, magic: buffer.subarray(0, 5).toString('latin1') });
  }
  const context = await newContext(browser, 'normal-desktop');
  const opened = await openPage(context, 'rules', 'original', 'normal-desktop', baseUrl, configs.original.rules.rules.length);
  const popupPromise = context.waitForEvent('page', { timeout: 10000 });
  await opened.page.locator('.rule-row a.help-link').first().click();
  const popup = await popupPromise;
  await popup.waitForLoadState('load', { timeout: 10000 }).catch(() => undefined);
  await popup.waitForFunction(() => Array.from(document.images).every((img) => img.complete && img.naturalWidth > 0), null, { timeout: 10000 });
  onDemand.popup = await popup.evaluate(() => ({
    url: location.href,
    images: Array.from(document.images).map((img) => ({ src: img.getAttribute('src'), naturalWidth: img.naturalWidth, naturalHeight: img.naturalHeight })),
  }));
  await popup.close();
  onDemand.inPageFetch = await opened.page.evaluate(async () => {
    const help = await fetch('/help/rules-help.html');
    const manual = await fetch('/manuals/electrical-primary-detail.pdf');
    const buffer = await manual.arrayBuffer();
    return { helpStatus: help.status, manualStatus: manual.status, manualBytes: buffer.byteLength, manualMagic: new TextDecoder().decode(new Uint8Array(buffer, 0, 5)) };
  });
  await context.close();
  onDemand.firstScreenDeferredRequests = {
    matrixDeferredNamedBytes: totalDeferredNamed,
    matrixCells: byteRatios.length,
    ttiAggregate: ttiByteAgg,
  };
  await writeFile(join(ART, 'on-demand-report.json'), JSON.stringify(onDemand, null, 2), 'utf8');
  const assetsOk = onDemand.httpAssets.every((a) => a.status === 200 && a.bytes > 0 && (a.path.endsWith('.pdf') ? a.magic === '%PDF-' : true));
  const popupOk = onDemand.popup && onDemand.popup.url.includes('/help/rules-help.html#') && onDemand.popup.images.length === 2 && onDemand.popup.images.every((i) => i.naturalWidth > 0);
  const fetchOk = onDemand.inPageFetch.helpStatus === 200 && onDemand.inPageFetch.manualStatus === 200 && onDemand.inPageFetch.manualMagic === '%PDF-';
  gate('G14', '要求3/6：帮助附图与设备详册真实可达且仅按需加载', 'HTTP 资源 + 弹窗附图 + 页内 fetch 全通过',
    assetsOk && popupOk && fetchOk && totalDeferredNamed === 0,
    { httpAssets: onDemand.httpAssets.length, popupImages: onDemand.popup?.images?.length ?? 0, popupUrl: onDemand.popup?.url ?? null, inPageFetch: onDemand.inPageFetch },
    '全部 200 / 首屏 0 请求');

  await browser.close().catch(() => undefined);
  /* 8. 三倍规模页面进程峰值内存（独立浏览器 + 唯一 profile 进程树采样） */
  console.log('\n== 8. 三倍批渲染进程峰值内存 ==');
  const memory = await measureMemory(browserEnv(), chromiumPath, baseUrl, configs.scale3);
  report.memory = memory;
  await writeFile(join(ART, 'memory-scale3.json'), JSON.stringify(memory, null, 2), 'utf8');
  gate('G11', '要求5：三倍批页面进程峰值内存 ≤ 512 MiB', '独立 Chromium，按渲染进程 RSS 峰值采样',
    memory.rendererPeakMiB <= 512,
    { rendererPeakMiB: memory.rendererPeakMiB, treePeakMiB: memory.treePeakMiB, samples: memory.sampleCount }, 512);

  /* 9. 汇总报告 */
  const passed = GATES.filter((g) => g.passed).length;
  const allPassed = GATES.every((g) => g.passed);
  report.finishedAt = new Date().toISOString();
  report.summary = { totalGates: GATES.length, passedGates: passed, allPassed };
  await writeFile(join(ART, 'acceptance-report.json'), JSON.stringify(report, null, 2), 'utf8');
  await writeFile(join(ART, 'gate-results.json'), JSON.stringify({ generatedAt: report.finishedAt, allPassed, gates: GATES }, null, 2), 'utf8');
  await writeMarkdownReport(report, { matrix, ttiResults, pooledInteraction, pooledEvent, scale, switchReport, switchClsMax, switchLatencyPool, maxCls, maxByteRatio, clueFindings, totalDeferredNamed, memory, onDemand });
  console.log(`\n[acceptance] 闸门 ${passed}/${GATES.length} 通过；报告 ${join(ART, 'acceptance-report.md')}`);
  server.child.kill('SIGTERM');
  process.exitCode = allPassed ? 0 : 1;
} catch (error) {
  console.error('[acceptance] 执行异常：', error);
  report.finishedAt = new Date().toISOString();
  report.fatalError = String(error?.stack ?? error);
  await writeFile(join(ART, 'acceptance-report.json'), JSON.stringify(report, null, 2), 'utf8').catch(() => undefined);
  await browser?.close().catch(() => undefined);
  server.child.kill('SIGTERM');
  process.exitCode = 2;
}

/* ---------------- 内存采样 ---------------- */

function psProcesses() {
  const output = execSync('ps -eo pid=,ppid=,rss=,args=', { encoding: 'utf8' });
  return output.trim().split('\n').map((line) => {
    const match = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
    return match ? { pid: Number(match[1]), ppid: Number(match[2]), rssKb: Number(match[3]), args: match[4] } : null;
  }).filter(Boolean);
}

function descendants(rootPid, rows) {
  const children = new Map();
  for (const row of rows) {
    if (!children.has(row.ppid)) children.set(row.ppid, []);
    children.get(row.ppid).push(row);
  }
  const result = new Set([rootPid]);
  const queue = [rootPid];
  while (queue.length) {
    const pid = queue.shift();
    for (const child of children.get(pid) ?? []) {
      if (!result.has(child.pid)) { result.add(child.pid); queue.push(child.pid); }
    }
  }
  return result;
}

async function measureMemory(env, executablePath, baseUrl, scale3Config) {
  const profileDir = await mkdtemp(join(CACHE_DIR, 'mem-profile-'));
  const context = await chromium.launchPersistentContext(profileDir, {
    executablePath,
    headless: true,
    args: CHROME_ARGS,
    env,
    viewport: { width: 1440, height: 900 },
  });
  const page = context.pages()[0] ?? await context.newPage();

  // 用唯一 user-data-dir 定位本次内存探测浏览器主进程，避免与并行任务的 Chromium 混淆
  let mainPid = null;
  for (let attempt = 0; attempt < 50 && !mainPid; attempt += 1) {
    const rows = psProcesses();
    mainPid = rows.find((row) => row.args.includes(profileDir) && !row.args.includes('--type='))?.pid ?? null;
    if (!mainPid) await new Promise((resolvePromise) => setTimeout(resolvePromise, 100));
  }
  if (!mainPid) throw new Error('未能定位内存探测浏览器主进程');

  let rendererPeakKb = 0;
  let treePeakKb = 0;
  let sampleCount = 0;
  const sampler = setInterval(() => {
    try {
      const rows = psProcesses();
      const pids = descendants(mainPid, rows);
      let treeKb = 0;
      for (const row of rows) {
        if (!pids.has(row.pid)) continue;
        treeKb += row.rssKb;
        if (row.args.includes('--type=renderer')) rendererPeakKb = Math.max(rendererPeakKb, row.rssKb);
      }
      treePeakKb = Math.max(treePeakKb, treeKb);
      sampleCount += 1;
    } catch { /* 采样瞬时失败忽略 */ }
  }, 100);
  try {
    await page.goto(`${baseUrl}/index.html?batch=scale3`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction((count) => window.__INSPECTION_CONSOLE__?.ready === true && window.__INSPECTION_CONSOLE__.count === count,
      scale3Config.rules.rules.length, { timeout: 20000 });
    await runInteractions(page, 'rules', QUICK ? 'light' : 'full');
    await page.goto(`${baseUrl}/devices.html?batch=scale3`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction((count) => window.__INSPECTION_CONSOLE__?.ready === true && window.__INSPECTION_CONSOLE__.count === count,
      scale3Config.devices.devices.length, { timeout: 20000 });
    await runInteractions(page, 'devices', QUICK ? 'light' : 'full');
    await page.waitForTimeout(1200);
  } finally {
    clearInterval(sampler);
    await context.close().catch(() => undefined);
    await rm(profileDir, { recursive: true, force: true }).catch(() => undefined);
  }
  return {
    mainPid,
    rendererPeakMiB: Number((rendererPeakKb / 1024).toFixed(1)),
    treePeakMiB: Number((treePeakKb / 1024).toFixed(1)),
    sampleCount,
    note: 'rendererPeakMiB 为承载页面的 Chromium 渲染进程 RSS 峰值；treePeakMiB 为该浏览器进程树 RSS 合计（共享库重复计页，仅作透明记录）',
  };
}

async function writeMarkdownReport(report, ctx) {
  const lines = [];
  lines.push('# 巡检控制台交付验收报告');
  lines.push('');
  lines.push(`- 生成时间：${report.finishedAt}`);
  lines.push(`- 环境：Node ${report.node} / Chromium ${report.chromium}`);
  lines.push(`- 静态服务：${report.baseUrl}（scripts/serve.mjs，仅托管 dist）`);
  lines.push(`- 采样：TTI 每格 ${report.samples.tti} 次冷导航（CDP 关缓存）；三倍倍率 ${report.samples.scale} 次`);
  lines.push(`- 闸门：**${report.summary.passedGates}/${report.summary.totalGates} 通过**，总体结论：${report.summary.allPassed ? '✅ 全部达标' : '❌ 存在未达标项'}`);
  lines.push('');
  lines.push('## 闸门结果');
  lines.push('');
  lines.push('| 闸门 | 要求 | 结果 | 实测 | 界限 |');
  lines.push('| --- | --- | --- | --- | --- |');
  for (const gateRecord of report.gates) {
    const measured = typeof gateRecord.measured === 'object' ? JSON.stringify(gateRecord.measured) : String(gateRecord.measured ?? '');
    lines.push(`| ${gateRecord.id} | ${gateRecord.requirement} | ${gateRecord.passed ? 'PASS' : 'FAIL'} | ${measured.replaceAll('|', '/').slice(0, 220)} | ${gateRecord.threshold ?? '—'} |`);
  }
  lines.push('');
  lines.push('## 关键指标');
  lines.push('');
  lines.push('### TTI（导航开始 → 规则/设备列表可响应点击，in-page performance.now 相对 timeOrigin）');
  lines.push('');
  lines.push('| 网络 | 页面 | n | p95 最近秩 | p95 线性 | 中位数 | 最大 | 门槛 |');
  lines.push('| --- | --- | --- | --- | --- | --- | --- | --- |');
  for (const [key, stats] of Object.entries(ctx.ttiResults)) {
    const [profile, page] = key.split(':');
    const limit = profile === 'normal-desktop' ? (page === 'rules' ? 2000 : 2000) : 3200;
    lines.push(`| ${profile} | ${page} | ${stats.n} | ${stats.p95Nearest} ms | ${stats.p95Linear} ms | ${stats.median} ms | ${stats.max} ms | ${limit} ms |`);
  }
  lines.push('');
  lines.push('### 交互响应时延');
  lines.push('');
  lines.push(`- 应用埋点池化：n=${ctx.pooledInteraction.count}，p95(最近秩)=${ctx.pooledInteraction.p95Nearest} ms，p95(线性)=${ctx.pooledInteraction.p95Linear} ms，max=${ctx.pooledInteraction.max} ms（门槛 p95 ≤ 200 ms）`);
  lines.push(`- 浏览器 Event Timing 池化：n=${ctx.pooledEvent.count}，p95=${ctx.pooledEvent.p95Nearest} ms，max=${ctx.pooledEvent.max} ms`);
  for (const [suite, stats] of Object.entries(report.performance.interactions.suite)) {
    lines.push(`- ${suite}：app p95=${stats.app.p95Nearest} ms / max=${stats.app.max} ms（n=${stats.app.count}）；event p95=${stats.eventTiming.p95Nearest} ms`);
  }
  lines.push('');
  lines.push('### 布局偏移与字节归属');
  lines.push('');
  lines.push(`- 16 格矩阵可交互后 CLS 最大值：**${ctx.maxCls}**（门槛 ≤ 0.1）`);
  lines.push(`- 首屏捕获中帮助附图+设备详册字节占比最大值：**${(ctx.maxByteRatio * 100).toFixed(3)}%**（门槛 ≤ 12%）；矩阵 16 格首屏实际请求到的延迟资源字节合计：${ctx.totalDeferredNamed} 字节（TTI 采样聚合同为 0，见 on-demand-report.json）`);
  lines.push(`- 线索条目数：**${ctx.clueFindings.length}**（产物 ${report.clues.distFileCount} 文件 + HTTP ${report.clues.httpUrlCount} URL）`);
  lines.push('');
  lines.push('### 三倍规模');
  lines.push('');
  for (const [page, ratio] of Object.entries(ctx.scale.ratio)) {
    lines.push(`- ${page}：original p95=${ratio.original.p95Linear} ms → scale3 p95=${ratio.scale3.p95Linear} ms，倍率 p95=${ratio.ratioP95Linear}、中位=${ratio.ratioMedian}（门槛 ≤ 1.8）`);
  }
  lines.push(`- scale3 规则页交互 p95=${ctx.scale.scale3Interaction.p95Nearest} ms，max=${ctx.scale.scale3Interaction.max} ms（门槛 ≤ 200 ms）`);
  lines.push(`- 三倍批渲染进程 RSS 峰值：**${report.memory.rendererPeakMiB} MiB**；进程树合计峰值 ${report.memory.treePeakMiB} MiB（仅记录）；门槛 512 MiB`);
  lines.push('');
  lines.push('### 入口切换');
  lines.push('');
  lines.push(`- 切换链 hops=${ctx.switchReport.chains.reduce((s, c) => s + c.hops.length, 0)}，切换后 CLS 最大值=${ctx.switchClsMax}，切换交互池化 p95=${ctx.switchLatencyPool.p95Nearest} ms`);
  lines.push('');
  lines.push('## 复现方式');
  lines.push('');
  lines.push('```bash');
  lines.push('npm install');
  lines.push('npm run acceptance   # 生成数据/资源 → typecheck + Vite 构建 → 拷贝数据 → Playwright/Chromium 全量验收');
  lines.push('npm test             # 数据一致性单元测试');
  lines.push('npm run serve        # 仅启动静态服务 http://127.0.0.1:8179/');
  lines.push('```');
  lines.push('');
  await writeFile(join(ART, 'acceptance-report.md'), lines.join('\n') + '\n', 'utf8');
}
