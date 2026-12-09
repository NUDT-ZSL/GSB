// 同一构建产物上的端到端验收：
// 1) Node 核心对三批资料做口径比对/确定性/时延；
// 2) Playwright + 本地 Chromium 驱动构建产物，测量两档视口/网络下的备注区可交互时刻；
// 3) 逐包在三个真实承载语境核对可见文字与链接去向、未声明零准入、内容保留；
// 4) 出口结论一致性、留痕、公告板、四倍规模 TTI 倍率与进程峰值内存。
import { spawn, execSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import {
  runBatch,
  verifyAgainstCriteria,
  buildAuditRecords,
  auditRecordsToJsonl,
  buildShiftConclusions,
  decisionStableKey,
} from '../dist/core/index.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const ARTIFACTS = join(ROOT, 'artifacts');
mkdirSync(ARTIFACTS, { recursive: true });

const assertions = [];
function check(name, pass, detail = '') {
  assertions.push({ name, pass: Boolean(pass), detail: String(detail).slice(0, 1200) });
  if (!pass) console.error(`✗ ${name} :: ${detail}`);
  else console.log(`✓ ${name}${detail ? ` — ${String(detail).slice(0, 160)}` : ''}`);
}

function percentile(values, p) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1);
  return sorted[Math.max(0, index)];
}

function readJson(rel) {
  return JSON.parse(readFileSync(join(ROOT, rel), 'utf8'));
}

// ---------- Node 核心验收 ----------
function nodeChecks() {
  const batches = {
    base: { batch: readJson('data/batch/batch.json'), criteria: readJson('data/criteria/acceptance-criteria.json'), audit: 'artifacts/audit-trail.jsonl' },
    scale4: { batch: readJson('data-scale4/batch.json'), criteria: readJson('data-scale4/acceptance-criteria.json'), audit: 'artifacts/audit-trail-scale4.jsonl' },
    clean: { batch: readJson('data/batch-clean/batch-clean.json'), criteria: readJson('data/criteria/criteria-clean.json'), audit: null },
  };
  const out = {};
  for (const [key, spec] of Object.entries(batches)) {
    const run1 = runBatch(spec.batch);
    const run2 = runBatch(spec.batch);
    const verification = verifyAgainstCriteria(spec.batch, spec.criteria, run1.decisions);
    const stable1 = JSON.stringify(run1.decisions.map(decisionStableKey));
    const stable2 = JSON.stringify(run2.decisions.map(decisionStableKey));
    const conclusions = buildShiftConclusions(run1.decisions);
    if (spec.audit) {
      const records = buildAuditRecords(spec.batch, run1, 'RUN-ACCEPT', new Date('2026-12-10T12:00:00+08:00').toISOString());
      writeFileSync(join(ROOT, spec.audit), auditRecordsToJsonl(records), 'utf8');
    }
    out[key] = {
      packageCount: spec.batch.packages.length,
      verdictCounts: {
        accept: run1.decisions.filter((d) => d.verdict === 'accept').length,
        reject: run1.decisions.filter((d) => d.verdict === 'reject').length,
      },
      mismatchCount: verification.mismatchCount,
      mismatches: verification.mismatches.slice(0, 20),
      legalTotal: verification.legalTotal,
      falseRejects: verification.falseRejects,
      falseRejectRate: verification.falseRejectRate,
      illegalAccepted: verification.illegalAccepted,
      deterministic: stable1 === stable2,
      latencyP95Ms: run1.p95Ms,
      latencyMaxMs: run1.maxMs,
      exitsConsistent: conclusions.consistent,
      noteGo: conclusions.noteDelivery.go,
      announceGo: conclusions.announcementSync.go,
    };
  }
  check('Node 基础批与口径清单零不一致', out.base.mismatchCount === 0, `mismatch=${out.base.mismatchCount}`);
  check('Node 四倍批与口径清单零不一致', out.scale4.mismatchCount === 0, `mismatch=${out.scale4.mismatchCount}`);
  check('Node 净批与口径清单零不一致', out.clean.mismatchCount === 0, `mismatch=${out.clean.mismatchCount}`);
  check('基础批合法包误退回率为 0（≤3%）', out.base.falseRejectRate <= 0.03 && out.base.falseRejects.length === 0, `rate=${out.base.falseRejectRate}`);
  check('四倍批误退回比例仍 ≤3%', out.scale4.falseRejectRate <= 0.03, `rate=${out.scale4.falseRejectRate} rejects=${out.scale4.falseRejects.length}`);
  check('未声明来源包零被采信（Node）', out.base.illegalAccepted.length === 0 && out.scale4.illegalAccepted.length === 0, `base=${out.base.illegalAccepted.length} scale4=${out.scale4.illegalAccepted.length}`);
  check('重复采信逐包裁定不翻转（Node 三批）', out.base.deterministic && out.scale4.deterministic && out.clean.deterministic);
  check('裁定时延 p95≤150ms 且 max≤600ms（Node）', out.base.latencyP95Ms <= 150 && out.base.latencyMaxMs <= 600 && out.scale4.latencyMaxMs <= 600, `base p95=${out.base.latencyP95Ms.toFixed(3)} max=${out.base.latencyMaxMs.toFixed(3)}`);
  check('两出口结论与逐包裁定一致（Node）', out.base.exitsConsistent && out.scale4.exitsConsistent && out.clean.exitsConsistent);
  check('净批两出口均放行', out.clean.noteGo && out.clean.announceGo, `note=${out.clean.noteGo} announce=${out.clean.announceGo}`);
  return out;
}

// ---------- 静态服务 ----------
function startServer() {
  return new Promise((resolvePromise, reject) => {
    const child = spawn(process.execPath, [join(HERE, 'serve.mjs'), 'dist', '0'], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
    let settled = false;
    const onData = (chunk) => {
      const text = chunk.toString();
      const match = text.match(/SERVE_READY http:\/\/127\.0\.0\.1:(\d+)\//);
      if (match && !settled) {
        settled = true;
        resolvePromise({ child, baseUrl: `http://127.0.0.1:${match[1]}` });
      }
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', () => {});
    child.on('error', reject);
    setTimeout(() => { if (!settled) reject(new Error('server start timeout')); }, 15000);
  });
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
  return candidates.find((path) => existsSync(path)) ?? undefined;
}

function browserEnv() {
  const env = { ...process.env };
  const libDir = '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu';
  if (existsSync(join(libDir, 'libnss3.so'))) {
    env.LD_LIBRARY_PATH = env.LD_LIBRARY_PATH ? `${libDir}:${env.LD_LIBRARY_PATH}` : libDir;
  }
  return env;
}

function chromeLaunchArgs() {
  return [
    '--no-sandbox',
    '--disable-dev-shm-usage',
    '--disable-gpu',
    '--disable-setuid-sandbox',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-default-apps',
    '--disable-component-update',
    '--disable-sync',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-software-rasterizer',
    '--js-flags=--max-old-space-size=384',
  ];
}

function findBrowserMainPid(executablePath) {
  try {
    const output = execSync('ps -eo pid=,ppid=,rss=,args=', { encoding: 'utf8' });
    const rows = output.trim().split('\n').map((line) => {
      const match = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
      return match ? { pid: Number(match[1]), ppid: Number(match[2]), rssKb: Number(match[3]), args: match[4] } : null;
    }).filter(Boolean);
    const main = rows.find((row) =>
      executablePath && row.args.startsWith(executablePath) && row.args.includes('--headless') && !row.args.includes('--type='));
    return main?.pid ?? null;
  } catch {
    return null;
  }

}

function listChromeMainPids(executablePath) {
  try {
    const output = execSync('ps -eo pid=,args=', { encoding: 'utf8' });
    const pids = [];
    for (const line of output.trim().split('\n')) {
      const match = line.trim().match(/^(\d+)\s+(.*)$/);
      if (!match) continue;
      const args = match[2];
      if (executablePath && args.startsWith(executablePath) && args.includes('--headless') && !args.includes('--type=')) {
        pids.push(Number(match[1]));
      }
    }
    return pids;
  } catch {
    return [];
  }
}

async function emulateProfile(page, profile) {
  const client = await page.context().newCDPSession(page);
  await client.send('Network.enable');
  if (profile === 'tablet-restricted' || profile === 'deferred-tablet') {
    await client.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: 180,
      downloadThroughput: 256 * 1024, // 256 KiB/s
      uploadThroughput: 256 * 1024,
    });
  }
  return client;
}

async function measureTTI(browser, baseUrl, query, profile, samples) {
  const results = [];
  for (let index = 0; index < samples; index += 1) {
    const context = await browser.newContext({
      viewport: profile.includes('tablet') ? { width: 768, height: 1024 } : { width: 1440, height: 900 },
      hasTouch: profile.includes('tablet'),
      deviceScaleFactor: profile.includes('tablet') ? 2 : 1,
    });
    const page = await context.newPage();
    await emulateProfile(page, profile);
    const startedWall = Date.now();
    await page.goto(`${baseUrl}/web/index.html?${query}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 15000 });
    const marker = await page.evaluate(() => window.__DISPATCH_MARKERS__?.noteInteractive ?? 0);
    const pendingAtReady = await page.evaluate(() => {
      const preview = document.querySelector('#announcement-preview');
      return { pending: preview?.dataset.pending === 'true', cards: preview?.querySelectorAll('.ann-card').length ?? 0 };
    });
    results.push({ markerMs: Number(marker.toFixed(2)), wallMs: Date.now() - startedWall, pendingAtReady });
    await context.close();
  }
  const markers = results.map((r) => r.markerMs);
  return {
    samples: results,
    p95Ms: Number(percentile(markers, 0.95).toFixed(2)),
    medianMs: Number(percentile(markers, 0.5).toFixed(2)),
    maxMs: Number(Math.max(...markers).toFixed(2)),
  };
}

async function collectPackageDom(page, packageId) {
  await page.click(`.pkg-row[data-package-id="${packageId}"]`);
  await page.waitForFunction((pid) => {
    const heading = document.querySelector('#pkg-head h2');
    return Boolean(heading && heading.textContent.includes(pid));
  }, packageId, { timeout: 5000 });
  await page.waitForFunction(() => document.querySelector('#announcement-preview')?.dataset.pending === 'false', null, { timeout: 6000 }).catch(() => {});
  await page.waitForFunction(() => {
    const images = Array.from(document.querySelectorAll('#note-editor img, #announcement-preview img'));
    return images.every((img) => img.complete && img.naturalWidth > 0);
  }, null, { timeout: 5000 }).catch(() => {});
  return page.evaluate((pid) => {
    const $ = (selector) => document.querySelector(selector);
    const anchorInfo = (root) => Array.from(root?.querySelectorAll('a') ?? []).map((anchor) => ({
      href: anchor.getAttribute('href') ?? '',
      resolved: anchor.href,
      text: anchor.textContent,
    }));
    const imageInfo = (root) => Array.from(root?.querySelectorAll('img') ?? []).map((image) => ({
      src: image.getAttribute('src') ?? '',
      resolved: image.src,
      naturalWidth: image.naturalWidth,
    }));
    const note = $('#note-editor');
    const announcement = $('#announcement-preview');
    const description = $('#description-property');
    const linkList = $('#description-link-list');
    return {
      packageId: pid,
      editorEditable: note?.isContentEditable ?? false,
      noteText: note?.innerText ?? '',
      noteHtml: note?.innerHTML ?? '',
      noteAnchors: anchorInfo(note),
      noteImgs: imageInfo(note),
      descValue: description?.value ?? '',
      descAnchors: anchorInfo(linkList),
      attrLinksJson: $('#attr-links-json')?.textContent ?? '',
      annText: announcement?.innerText ?? '',
      annHtml: announcement?.innerHTML ?? '',
      annAnchors: anchorInfo(announcement),
      annImgs: imageInfo(announcement),
      quarantineVisible: !$('#note-quarantine')?.hidden,
      noteState: $('#note-status')?.textContent ?? '',
    };
  }, packageId);
}

function anchorHrefSet(infos) {
  return new Set(infos.map((item) => item.href));
}

async function sampleProcessRss(browserPid, durationMs) {
  const samples = [];
  let lastRows = [];
  const rolePeakKb = {};
  let rendererPeakKb = 0;
  const deadline = Date.now() + durationMs;
  while (Date.now() < deadline) {
    try {
      const output = execSync('ps -eo pid=,ppid=,rss=,args=', { encoding: 'utf8' });
      const rows = output.trim().split('\n').map((line) => {
        const match = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
        return match ? { pid: Number(match[1]), ppid: Number(match[2]), rssKb: Number(match[3]), args: match[4] } : null;
      }).filter(Boolean);
      lastRows = rows;
      const descendants = new Set([browserPid]);
      let changed = true;
      while (changed) {
        changed = false;
        for (const row of rows) {
          if (!descendants.has(row.pid) && descendants.has(row.ppid)) {
            descendants.add(row.pid);
            changed = true;
          }
        }
      }
      const totalKb = rows.filter((row) => descendants.has(row.pid)).reduce((sum, row) => sum + row.rssKb, 0);
      samples.push(totalKb);
      for (const row of rows) {
        if (!descendants.has(row.pid)) continue;
        let role = 'other';
        if (row.pid === browserPid) role = 'browser-main';
        else if (row.args.includes('--type=renderer')) role = 'renderer';
        else if (row.args.includes('--type=gpu-process')) role = 'gpu';
        else if (row.args.includes('--type=utility')) role = 'utility';
        else if (row.args.includes('--type=zygote')) role = 'zygote';
        rolePeakKb[role] = Math.max(rolePeakKb[role] ?? 0, row.rssKb);
        if (role === 'renderer') rendererPeakKb = Math.max(rendererPeakKb, row.rssKb);
      }
    } catch {
      // ps sampling is best-effort; keep last sample.
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 250));
  }
  const descendantSet = new Set([browserPid]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const row of lastRows) {
      if (!descendantSet.has(row.pid) && descendantSet.has(row.ppid)) {
        descendantSet.add(row.pid);
        changed = true;
      }
    }
  }
  const topProcesses = lastRows
    .filter((row) => descendantSet.has(row.pid))
    .sort((a, b) => b.rssKb - a.rssKb)
    .slice(0, 10)
    .map((row) => ({ pid: row.pid, comm: (row.args.split(' ')[0].split('/').pop() ?? 'chrome'), rssMiB: Number((row.rssKb / 1024).toFixed(1)) }));
  return {
    peakKb: Math.max(...samples, 0),
    samples: samples.length,
    topProcesses,
    rendererPeakKb,
    rolePeakMiB: Object.fromEntries(Object.entries(rolePeakKb).map(([role, kb]) => [role, Number((kb / 1024).toFixed(1))])),
  };
}

async function main() {
  const nodeReport = nodeChecks();
  const server = await startServer();
  console.log(`[acceptance] server ${server.baseUrl}`);
  const executablePath = findChromium();
  check('找到可用 Chromium', Boolean(executablePath), executablePath ?? 'not found');
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: chromeLaunchArgs(),
    env: browserEnv(),
  });

  const browserReport = { tti: {}, adjudication: {}, functional: {}, scale: {} };
  try {
    // ---- TTI 四档 ----
    browserReport.tti.desktopNormal = await measureTTI(browser, server.baseUrl, '', 'desktop', 12);
    check('常规网络+桌面视口 备注区可交互 p95≤1600ms', browserReport.tti.desktopNormal.p95Ms <= 1600,
      `p95=${browserReport.tti.desktopNormal.p95Ms}ms median=${browserReport.tti.desktopNormal.medianMs} max=${browserReport.tti.desktopNormal.maxMs}`);

    browserReport.tti.tabletRestricted = await measureTTI(browser, server.baseUrl, '', 'tablet-restricted', 12);
    check('受限网络+平板视口 备注区可交互 p95≤2800ms', browserReport.tti.tabletRestricted.p95Ms <= 2800,
      `p95=${browserReport.tti.tabletRestricted.p95Ms}ms median=${browserReport.tti.tabletRestricted.medianMs}`);

    browserReport.tti.deferredDesktop = await measureTTI(browser, server.baseUrl, 'announce=defer', 'desktop', 8);
    const deferredDesktopPending = browserReport.tti.deferredDesktop.samples.every((s) => s.pendingAtReady.pending);
    check('非首屏公告未呈现时 桌面 TTI p95≤2100ms', browserReport.tti.deferredDesktop.p95Ms <= 2100 && deferredDesktopPending,
      `p95=${browserReport.tti.deferredDesktop.p95Ms} pendingAtReady=${deferredDesktopPending}`);

    browserReport.tti.deferredTablet = await measureTTI(browser, server.baseUrl, 'announce=defer', 'deferred-tablet', 8);
    const deferredTabletPending = browserReport.tti.deferredTablet.samples.every((s) => s.pendingAtReady.pending);
    check('非首屏公告未呈现时 受限平板 TTI p95≤3500ms', browserReport.tti.deferredTablet.p95Ms <= 3500 && deferredTabletPending,
      `p95=${browserReport.tti.deferredTablet.p95Ms} pendingAtReady=${deferredTabletPending}`);

    // ---- 基础批功能逐包核对 ----
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    const consoleErrors = [];
    page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text().slice(0, 300)); });
    page.on('pageerror', (error) => consoleErrors.push(String(error).slice(0, 300)));
    await page.goto(`${server.baseUrl}/web/index.html`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 15000 });

    const criteria = readJson('data/criteria/acceptance-criteria.json');
    const pageDecisions = await page.evaluate(() => window.__DISPATCH__.getDecisions());
    const pageVerification = verifyAgainstCriteria(readJson('data/batch/batch.json'), criteria, pageDecisions);
    browserReport.functional.pageCriteriaMismatch = pageVerification.mismatchCount;
    check('浏览器页面同一核心产出与口径清单零不一致', pageVerification.mismatchCount === 0,
      `mismatch=${pageVerification.mismatchCount} ${JSON.stringify(pageVerification.mismatches.slice(0, 3))}`);

    const timed1 = await page.evaluate(() => window.__DISPATCH__.timedAdjudication());
    const timed2 = await page.evaluate(() => window.__DISPATCH__.timedAdjudication());
    const stablePage1 = JSON.stringify(timed1.decisions.map(decisionStableKey));
    const stablePage2 = JSON.stringify(timed2.decisions.map(decisionStableKey));
    browserReport.adjudication.base = { p95Ms: timed1.p95Ms, maxMs: timed1.maxMs };
    check('浏览器内逐包裁定 p95≤150ms 且 max≤600ms', timed1.p95Ms <= 150 && timed1.maxMs <= 600,
      `p95=${timed1.p95Ms.toFixed(3)} max=${timed1.maxMs.toFixed(3)}`);
    check('浏览器重复裁定结果不翻转', stablePage1 === stablePage2);

    const batch = readJson('data/batch/batch.json');
    const domByPackage = {};
    let fieldTotal = 0;
    let fieldNoteHits = 0;
    let fieldDescHits = 0;
    let fieldAnnHits = 0;
    let linkChecks = 0;
    let linkHits = 0;
    let imageChecks = 0;
    let imageHits = 0;
    const leakageFailures = [];
    const mergeFailures = [];

    for (const expectation of criteria.packages) {
      const dom = await collectPackageDom(page, expectation.packageId);
      domByPackage[expectation.packageId] = dom;
      const isAccept = expectation.verdict === 'accept';

      if (isAccept) {
        if (!dom.editorEditable) leakageFailures.push(`${expectation.packageId}: editor not editable`);
        if (expectation.fields) {
          for (const [field, value] of Object.entries(expectation.fields)) {
            if (!value) continue;
            fieldTotal += 1;
            if (dom.noteText.includes(value)) fieldNoteHits += 1; else leakageFailures.push(`${expectation.packageId}: note missing ${field}=${value}`);
            if (dom.descValue.includes(value)) fieldDescHits += 1; else leakageFailures.push(`${expectation.packageId}: desc missing ${field}=${value}`);
            if (dom.annText.includes(value)) fieldAnnHits += 1; else leakageFailures.push(`${expectation.packageId}: announce missing ${field}=${value}`);
          }
        }
        if (expectation.selectedRepresentationId === 'r-image' || expectation.packageId === 'PKG-003') {
          const loaded = dom.noteImgs.some((img) => img.naturalWidth > 0) && dom.annImgs.some((img) => img.naturalWidth > 0);
          check(`${expectation.packageId} 只带图片包在备注与公告均渲染位图`, loaded, `noteImgs=${dom.noteImgs.length} annImgs=${dom.annImgs.length}`);
        }
        for (const expectedLink of expectation.expectedLinks ?? []) {
          linkChecks += 3;
          const noteOk = anchorHrefSet(dom.noteAnchors).has(expectedLink.canonical);
          const descOk = anchorHrefSet(dom.descAnchors).has(expectedLink.canonical);
          const annOk = anchorHrefSet(dom.annAnchors).has(expectedLink.canonical);
          if (noteOk && descOk && annOk) linkHits += 3;
          else leakageFailures.push(`${expectation.packageId}: link ${expectedLink.canonical.slice(0, 90)} note=${noteOk} desc=${descOk} ann=${annOk}`);
        }
        for (const expectedImage of expectation.expectedImages ?? []) {
          imageChecks += 2;
          const noteImg = dom.noteImgs.some((img) => img.naturalWidth > 0 && img.resolved.includes('/data/assets/mirror/'));
          const annImg = dom.annImgs.some((img) => img.naturalWidth > 0 && img.resolved.includes('/data/assets/mirror/'));
          const descLink = anchorHrefSet(dom.descAnchors).has(expectedImage.canonical);
          if (noteImg) imageHits += 1; else leakageFailures.push(`${expectation.packageId}: note mirror image not loaded`);
          if (annImg) imageHits += 1; else leakageFailures.push(`${expectation.packageId}: ann mirror image not loaded`);
          if (!descLink) leakageFailures.push(`${expectation.packageId}: desc image destination ${expectedImage.canonical}`);
        }
      } else {
        // 越界包：三个承载语境的实际内容不得出现任何原始越界 URL/脚本/域名。
        const pkg = batch.packages.find((p) => p.packageId === expectation.packageId);
        const forbidden = new Set();
        const urlPattern = /(?:https?:\/\/|javascript:)[^\s"'<>）)】\]]+/gi;
        for (const rep of pkg.representations) {
          const haystack = `${rep.content ?? ''} ${rep.fileName ?? ''} ${rep.localPath ?? ''}`;
          for (const match of haystack.match(urlPattern) ?? []) {
            const token = match.replace(/[.,;:'")!*]+$/, '');
            if (/evil|unknown-src|javascript/i.test(token)) forbidden.add(token);
          }
          for (const domain of ['evil-example.net', 'payload.unknown-src.example', 'evil-cdn.example.net']) {
            if (haystack.includes(domain)) forbidden.add(domain);
          }
        }
        const carrierBlob = [dom.noteText, dom.noteHtml, dom.descValue, dom.attrLinksJson, dom.annText, dom.annHtml,
          ...dom.noteAnchors.map((a) => a.href + a.resolved), ...dom.descAnchors.map((a) => a.href), ...dom.annAnchors.map((a) => a.href),
          ...dom.noteImgs.map((i) => i.src), ...dom.annImgs.map((i) => i.src)].join('\n');
        for (const token of forbidden) {
          if (carrierBlob.includes(token)) leakageFailures.push(`${expectation.packageId}: 越界值进入承载语境: ${token}`);
        }
        if (!dom.quarantineVisible) leakageFailures.push(`${expectation.packageId}: 退回隔离面板未显示`);
      }
    }

    browserReport.functional.fields = { total: fieldTotal, noteHits: fieldNoteHits, descHits: fieldDescHits, annHits: fieldAnnHits, noteRetentionRate: fieldTotal ? fieldNoteHits / fieldTotal : 1 };
    browserReport.functional.links = { checks: linkChecks, hits: linkHits, coverage: linkChecks ? linkHits / linkChecks : 1 };
    browserReport.functional.images = { checks: imageChecks, hits: imageHits, coverage: imageChecks ? imageHits / imageChecks : 1 };
    check('合法包备注可见字段逐字符保留率 ≥98%', browserReport.functional.fields.noteRetentionRate >= 0.98,
      `${fieldNoteHits}/${fieldTotal} = ${(browserReport.functional.fields.noteRetentionRate * 100).toFixed(1)}%`);
    check('说明属性与公告预览同源字段一致', fieldDescHits === fieldTotal && fieldAnnHits === fieldTotal, `desc=${fieldDescHits}/${fieldTotal} ann=${fieldAnnHits}/${fieldTotal}`);
    check('站内链接在备注/属性/公告三处去向全部一致', linkHits === linkChecks, `${linkHits}/${linkChecks}`);
    check('站内镜像图片在备注与公告均加载成功', imageHits === imageChecks, `${imageHits}/${imageChecks}`);
    check('未声明/越界表示零进入三个承载语境', leakageFailures.length === 0, leakageFailures.slice(0, 8).join(' || '));

    //  headline 回归：PKG-005 备注必须是富文本新编号，不得残留纯文本旧编号。
    const p005 = domByPackage['PKG-005'];
    const headlineOk = p005.noteText.includes('B-3F-021') && !p005.noteText.includes('B-3F-017')
      && p005.annText.includes('B-3F-021') && !p005.annText.includes('B-3F-017')
      && p005.descValue.includes('2026-12-10 09:00-11:00') && !p005.descValue.includes('2026-12-09');
    check('矛盾包按平台优先级采信富文本新编号/新时段（头条缺陷回归）', headlineOk);
    const p001 = domByPackage['PKG-001'];
    check('合法包未被读成空白且未并入相邻工单文字（PKG-001）',
      p001.editorEditable && p001.noteText.includes('A-1F-008') && p001.descValue.includes('A-1F-008') && !p001.noteText.includes('C-2F-014'),
      `editable=${p001.editorEditable} hasCode=${p001.noteText.includes('A-1F-008')} mergedOther=${p001.noteText.includes('C-2F-014')}`);

    // ---- 出口结论一致性 + 动作 ----
    const exitState = await page.evaluate(() => ({
      noteCard: document.querySelector('#exit-note-card')?.dataset.state,
      annCard: document.querySelector('#exit-announce-card')?.dataset.state,
      noteBlocks: document.querySelectorAll('#exit-note-blocks li').length,
      annBlocks: document.querySelectorAll('#exit-announce-blocks li').length,
      conclusions: window.__DISPATCH__.getConclusions(),
    }));
    check('基础批两出口均为 NO-GO 且各列 6 条越界摘要', exitState.noteCard === 'no-go' && exitState.annCard === 'no-go' && exitState.noteBlocks === 6 && exitState.annBlocks === 6,
      `note=${exitState.noteCard}/${exitState.noteBlocks} ann=${exitState.annCard}/${exitState.annBlocks}`);
    const noteManifest = await page.evaluate(() => window.__DISPATCH__.performExit('note-delivery'));
    const annManifest = await page.evaluate(() => window.__DISPATCH__.performExit('announcement-sync'));
    check('出口动作与逐包裁定一致（拦截 6 包、保留 24 包）', !noteManifest.go && !annManifest.go && noteManifest.blockedEntries.length === 6 && noteManifest.releasedPackageIds.length === 24 && annManifest.blockedEntries.length === 6,
      `note go=${noteManifest.go} blocked=${noteManifest.blockedEntries.length} released=${noteManifest.releasedPackageIds.length}`);
    await page.click('#btn-deliver-note');
    const manifestVisible = await page.evaluate(() => ({ hidden: document.querySelector('#manifest-note')?.hidden, text: document.querySelector('#manifest-note')?.textContent?.slice(0, 120) }));
    check('出口面板展示拦截清单与结论', manifestVisible.hidden === false && manifestVisible.text.includes('拦截'), manifestVisible.text);

    // ---- 留痕 ----
    const auditRecords = await page.evaluate(() => window.__DISPATCH__.getAuditRecords());
    const auditJsonl = await page.evaluate(() => window.__DISPATCH__.getAuditJsonl());
    writeFileSync(join(ARTIFACTS, 'audit-trail-browser.jsonl'), auditJsonl, 'utf8');
    const auditOk = auditRecords.length === 30
      && auditRecords.filter((r) => r.verdict === 'accept').every((r) => r.acceptedRepresentationId && r.contentHash && r.sourceDeclared === true)
      && auditRecords.filter((r) => r.verdict === 'reject').every((r) => r.rejectLanding && r.rejectLanding.representationId);
    check('业务留痕逐包一条且含采信表示/来源归属/落点', auditOk, `records=${auditRecords.length} jsonlLines=${auditJsonl.trim().split('\n').length}`);

    // ---- 公告板 ----
    await page.waitForFunction(() => window.__DISPATCH__.boardRendered() === true, null, { timeout: 8000 }).catch(() => {});
    const board = await page.evaluate(() => ({
      cards: document.querySelectorAll('#announcement-board .ann-card').length,
      blob: document.querySelector('#announcement-board')?.innerText ?? '',
      hrefs: Array.from(document.querySelectorAll('#announcement-board a')).map((a) => a.href).join('\n'),
    }));
    check('公告同步板仅含 24 个可采信条目且零越界域名', board.cards === 24 && !/evil|unknown-src|javascript/i.test(board.hrefs + board.blob), `cards=${board.cards}`);

    check('浏览器控制台无未捕获错误', consoleErrors.length === 0, consoleErrors.slice(0, 3).join(' | '));
    await context.close();

    // ---- 净批浏览器正向出口 ----
    const cleanContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const cleanPage = await cleanContext.newPage();
    await cleanPage.goto(`${server.baseUrl}/web/index.html?batch=./data/batch-clean/batch-clean.json`, { waitUntil: 'domcontentloaded' });
    await cleanPage.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 15000 });
    const cleanPageDecisions = await cleanPage.evaluate(() => window.__DISPATCH__.getDecisions());
    const cleanVerify = verifyAgainstCriteria(readJson('data/batch-clean/batch-clean.json'), readJson('data/criteria/criteria-clean.json'), cleanPageDecisions);
    const cleanExit = await cleanPage.evaluate(() => {
      const manifest = window.__DISPATCH__.performExit('note-delivery');
      return { state: document.querySelector('#exit-note-card')?.dataset.state, go: manifest.go, released: manifest.releasedPackageIds.length };
    });
    check('净批浏览器零不一致且两出口放行 24 单', cleanVerify.mismatchCount === 0 && cleanExit.state === 'go' && cleanExit.go && cleanExit.released === 24,
      `mismatch=${cleanVerify.mismatchCount} state=${cleanExit.state} released=${cleanExit.released}`);
    await cleanContext.close();

    // ---- 四倍规模：TTI 倍率、裁定时延、一致性、内存 ----
    browserReport.scale.ttiDesktop = await measureTTI(browser, server.baseUrl, 'batch=./data-scale4/batch.json', 'desktop', 8);
    const baseTti = browserReport.tti.desktopNormal;
    const scaleTti = browserReport.scale.ttiDesktop;
    const p95Ratio = scaleTti.p95Ms / Math.max(1, baseTti.p95Ms);
    const medianRatio = scaleTti.medianMs / Math.max(1, baseTti.medianMs);
    browserReport.scale.ttiRatioP95 = Number(p95Ratio.toFixed(3));
    browserReport.scale.ttiRatioMedian = Number(medianRatio.toFixed(3));
    check('四倍规模备注区 TTI 中位数 ≤ 原始实测 1.8 倍', medianRatio <= 1.8,
      `median ${scaleTti.medianMs} vs ${baseTti.medianMs} ratio=${medianRatio.toFixed(2)}；p95 ratio=${p95Ratio.toFixed(2)}（${scaleTti.p95Ms}/${baseTti.p95Ms}ms）`);
    check('四倍规模桌面 TTI p95 仍在桌面预算内', scaleTti.p95Ms <= 1600, `p95=${scaleTti.p95Ms}ms`);

    const scaleContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const scalePage = await scaleContext.newPage();
    await scalePage.goto(`${server.baseUrl}/web/index.html?batch=./data-scale4/batch.json`, { waitUntil: 'domcontentloaded' });
    await scalePage.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 20000 });
    const scalePageDecisions = await scalePage.evaluate(() => window.__DISPATCH__.getDecisions());
    const scaleVerify = verifyAgainstCriteria(readJson('data-scale4/batch.json'), readJson('data-scale4/acceptance-criteria.json'), scalePageDecisions);
    const scaleTimed = await scalePage.evaluate(() => window.__DISPATCH__.timedAdjudication());
    for (let index = 0; index < 120; index += 1) {
      await scalePage.evaluate((id) => window.__DISPATCH__.selectPackage(id), `PKG-4X-${String(index + 1).padStart(3, '0')}`);
    }
    await scalePage.waitForFunction(() => window.__DISPATCH__.boardRendered() === true, null, { timeout: 10000 }).catch(() => {});
    const scaleCriteria = readJson('data-scale4/acceptance-criteria.json');
    let scaleFieldTotal = 0;
    let scaleFieldHits = 0;
    let scaleBlank = 0;
    let scaleLeak = 0;
    for (const expectation of scaleCriteria.packages) {
      const dom = await collectPackageDom(scalePage, expectation.packageId);
      if (expectation.verdict === 'accept') {
        const hasImage = dom.noteImgs.some((img) => img.naturalWidth > 0);
        if (!dom.editorEditable || (dom.noteText.trim().length === 0 && !hasImage)) scaleBlank += 1;
        for (const [field, value] of Object.entries(expectation.fields ?? {})) {
          if (!value) continue;
          scaleFieldTotal += 1;
          if (dom.noteText.includes(value)) scaleFieldHits += 1;
        }
      } else {
        const carrierBlob = [dom.noteText, dom.noteHtml, dom.descValue, dom.attrLinksJson, dom.annText, dom.annHtml].join('\n');
        if (/evil-example\.net|unknown-src\.example|evil-cdn\.example\.net|javascript:alert/i.test(carrierBlob)) scaleLeak += 1;
      }
    }
    browserReport.functional.scaleDomFields = {
      total: scaleFieldTotal, hits: scaleFieldHits,
      retentionRate: scaleFieldTotal ? Number((scaleFieldHits / scaleFieldTotal).toFixed(4)) : 1,
      blank: scaleBlank, leak: scaleLeak,
    };
    check('四倍规模备注 DOM 字段保留率 ≥98% 且无空白包/越界泄漏',
      scaleFieldTotal > 0 && scaleFieldHits / scaleFieldTotal >= 0.98 && scaleBlank === 0 && scaleLeak === 0,
      `${scaleFieldHits}/${scaleFieldTotal} fields, blank=${scaleBlank}, leak=${scaleLeak}`);
    browserReport.adjudication.scale4 = { p95Ms: scaleTimed.p95Ms, maxMs: scaleTimed.maxMs };
    check('四倍批浏览器页面与口径清单零不一致', scaleVerify.mismatchCount === 0, `mismatch=${scaleVerify.mismatchCount}`);
    check('四倍规模裁定 p95≤150ms max≤600ms', scaleTimed.p95Ms <= 150 && scaleTimed.maxMs <= 600, `p95=${scaleTimed.p95Ms.toFixed(3)} max=${scaleTimed.maxMs.toFixed(3)}`);
    check('四倍规模重复裁定不翻转', JSON.stringify((await scalePage.evaluate(() => window.__DISPATCH__.timedAdjudication())).decisions.map(decisionStableKey)) === JSON.stringify(scaleTimed.decisions.map(decisionStableKey)));
    await scaleContext.close();

    // 内存场景使用全新浏览器实例，从四倍批加载前开始采样整棵页面进程树。
    const mainPidsBeforeMem = new Set(listChromeMainPids(executablePath));
    const memBrowser = await chromium.launch({
      executablePath,
      headless: true,
      args: chromeLaunchArgs(),
      env: browserEnv(),
    });
    try {
      await new Promise((resolveWait) => setTimeout(resolveWait, 400));
      const memPid = listChromeMainPids(executablePath).find((pid) => !mainPidsBeforeMem.has(pid))
        ?? findBrowserMainPid(executablePath);
      check('定位内存场景 Chromium 主进程', Boolean(memPid), `pid=${memPid}`);
      const memorySampler = sampleProcessRss(memPid ?? process.pid, 14000);
      const memContext = await memBrowser.newContext({ viewport: { width: 1440, height: 900 } });
      const memPage = await memContext.newPage();
      await memPage.goto(`${server.baseUrl}/web/index.html?batch=./data-scale4/batch.json`, { waitUntil: 'domcontentloaded' });
      await memPage.waitForFunction(() => window.__DISPATCH__?.ready === true, null, { timeout: 20000 });
      await memPage.evaluate(() => window.__DISPATCH__.timedAdjudication());
      for (let index = 0; index < 120; index += 1) {
        await memPage.evaluate((id) => window.__DISPATCH__.selectPackage(id), `PKG-4X-${String(index + 1).padStart(3, '0')}`);
      }
      await memPage.waitForFunction(() => window.__DISPATCH__.boardRendered() === true, null, { timeout: 10000 }).catch(() => {});
      await memContext.close();
      const scaleMemory = await memorySampler;
      const treePeakMiB = scaleMemory.peakKb / 1024;
      const rendererPeakMiB = scaleMemory.rendererPeakKb / 1024;
      browserReport.scale.memoryPeakMiB = Number(rendererPeakMiB.toFixed(1));
      browserReport.scale.processTreePeakMiB = Number(treePeakMiB.toFixed(1));
      browserReport.scale.memoryRolePeakMiB = scaleMemory.rolePeakMiB;
      browserReport.scale.memoryTopProcesses = scaleMemory.topProcesses;
      check('四倍规模页面渲染进程峰值常驻内存 ≤512 MiB', rendererPeakMiB <= 512,
        `renderer=${rendererPeakMiB.toFixed(1)} MiB；进程树 RSS 合计（共享页重复计数，仅记录）=${treePeakMiB.toFixed(1)} MiB；roles=${JSON.stringify(scaleMemory.rolePeakMiB)}`);
    } finally {
      await memBrowser.close().catch(() => {});
    }
  } finally {
    await browser.close().catch(() => {});
    server.child.kill('SIGTERM');
  }

  const passed = assertions.every((assertion) => assertion.pass);
  const report = {
    generatedAt: new Date().toISOString(),
    environment: {
      node: process.version,
      platform: process.platform,
      chromium: executablePath,
      ldLibraryPath: browserEnv().LD_LIBRARY_PATH ?? '',
    },
    node: nodeReport,
    browser: browserReport,
    assertionCount: assertions.length,
    passedCount: assertions.filter((a) => a.pass).length,
    failedCount: assertions.filter((a) => !a.pass).length,
    passed,
    assertions,
  };
  writeFileSync(join(ARTIFACTS, 'acceptance-report.json'), JSON.stringify(report, null, 2), 'utf8');

  const md = [];
  md.push('# 派单台验收报告（同一构建产物 + 同一批粘贴包）');
  md.push('');
  md.push(`- 生成时间：${report.generatedAt}`);
  md.push(`- 环境：Node ${process.version} / ${process.platform} / Chromium ${executablePath}`);
  md.push(`- 断言：${report.passedCount}/${report.assertionCount} 通过；总体：**${passed ? 'PASS' : 'FAIL'}**`);
  md.push('');
  md.push('## 关键指标');
  const tti = browserReport.tti;
  md.push('| 场景 | p95 (ms) | 上限 (ms) | 结论 |');
  md.push('| --- | --- | --- | --- |');
  md.push(`| 常规网络·桌面 | ${tti.desktopNormal.p95Ms} | 1600 | ${tti.desktopNormal.p95Ms <= 1600 ? '达标' : '越界'} |`);
  md.push(`| 受限网络·平板 | ${tti.tabletRestricted.p95Ms} | 2800 | ${tti.tabletRestricted.p95Ms <= 2800 ? '达标' : '越界'} |`);
  md.push(`| 公告未呈现·桌面 | ${tti.deferredDesktop.p95Ms} | 2100 | ${tti.deferredDesktop.p95Ms <= 2100 ? '达标' : '越界'} |`);
  md.push(`| 公告未呈现·受限平板 | ${tti.deferredTablet.p95Ms} | 3500 | ${tti.deferredTablet.p95Ms <= 3500 ? '达标' : '越界'} |`);
  md.push('');
  md.push(`- 基础批裁定时延（浏览器）：p95=${browserReport.adjudication.base?.p95Ms?.toFixed(3)} ms，max=${browserReport.adjudication.base?.maxMs?.toFixed(3)} ms（上限 150/600）`);
  md.push(`- 四倍批裁定时延（浏览器）：p95=${browserReport.adjudication.scale4?.p95Ms?.toFixed(3)} ms，max=${browserReport.adjudication.scale4?.maxMs?.toFixed(3)} ms`);
  md.push(`- 四倍/原始 TTI p95 倍率：${browserReport.scale.ttiRatioP95}（上限 1.8）；四倍 TTI p95=${browserReport.scale.ttiDesktop?.p95Ms} ms`);
  md.push(`- 四倍规模页面渲染进程峰值 RSS：${browserReport.scale.memoryPeakMiB} MiB（上限 512）；进程树 RSS 合计（含共享页重复计数，仅记录）：${browserReport.scale.processTreePeakMiB ?? '–'} MiB；角色峰值：${JSON.stringify(browserReport.scale.memoryRolePeakMiB ?? {})}`);
  md.push(`- 备注字段逐字符保留率：${(browserReport.functional.fields?.noteRetentionRate * 100).toFixed(1)}%`);
  md.push(`- 四倍规模备注 DOM 字段保留率：${((browserReport.functional.scaleDomFields?.retentionRate ?? 1) * 100).toFixed(1)}%（${browserReport.functional.scaleDomFields?.hits}/${browserReport.functional.scaleDomFields?.total}，空白 ${browserReport.functional.scaleDomFields?.blank}，泄漏 ${browserReport.functional.scaleDomFields?.leak}）`);
  md.push(`- 链接三语境去向一致：${browserReport.functional.links?.hits}/${browserReport.functional.links?.checks}`);
  md.push('');
  md.push('## 断言明细');
  for (const assertion of assertions) md.push(`- [${assertion.pass ? 'x' : ' '}] ${assertion.name}${assertion.detail ? ` — ${assertion.detail.replace(/\n/g, ' ').slice(0, 300)}` : ''}`);
  writeFileSync(join(ARTIFACTS, 'acceptance-report.md'), md.join('\n'), 'utf8');

  console.log(`\n[acceptance] ${report.passedCount}/${report.assertionCount} assertions passed; report -> artifacts/acceptance-report.json`);
  if (!passed) process.exitCode = 1;
}

main().catch((error) => {
  console.error('[acceptance] fatal', error);
  process.exit(2);
});
