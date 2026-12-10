import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { buildViewArtifacts } from '../core/view-model.js';
import { startStaticServer } from '../core/static-server.js';
import {
  compareBrowserRecords,
  launchAuditBrowser,
  runLabAudit,
} from '../core/browser-audit.js';
import { buildFailureDigest, FAILURE_SUMMARY_LIMIT_BYTES } from '../core/failure-summary.js';
import type { ReferenceFile } from '../core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const artifactDir = resolve(root, 'artifacts');
const screenshotDir = resolve(artifactDir, 'screenshots');
mkdirSync(screenshotDir, { recursive: true });

const gates: Record<string, { pass: boolean; summary: string; details?: unknown }> = {};
const failures: string[] = [];
function gate(id: string, pass: boolean, summary: string, details?: unknown): void {
  gates[id] = { pass, summary, details };
  if (!pass) failures.push(id);
  console.log(`[${pass ? 'PASS' : 'FAIL'}] ${id} :: ${summary}`);
}
function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(path, 'utf8')) as T;
}
function writeJson(path: string, value: unknown): void {
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
}

const startedAt = new Date().toISOString();
const startedMs = Date.now();

interface PublicExtract {
  cards: Array<{ id: string; textNodes: string[]; html: string }>;
  ledgerIds: string[];
  dangerous: boolean;
  ready: boolean;
}

const views = buildViewArtifacts(root);
gate('core-reference-400', views.baseReport.mismatchCount === 0, `400 条核心归属错位 ${views.baseReport.mismatchCount}，合法片段 ${views.baseReport.checkedLegalFragments}，误拒 ${views.baseReport.falseRejects.length}`, views.baseReport);
gate('core-reference-1200', views.scaleReport.mismatchCount === 0, `1200 条核心归属错位 ${views.scaleReport.mismatchCount}，合法片段 ${views.scaleReport.checkedLegalFragments}，误拒 ${views.scaleReport.falseRejects.length}`, views.scaleReport);
gate('mutation-zero-pass-400', views.baseReport.missedMutations.length === 0 && views.baseReport.falseRejects.length <= 2, `400 条变异漏放 ${views.baseReport.missedMutations.length}，合法误拒 ${views.baseReport.falseRejects.length}（上限 2）`, {
  missedMutations: views.baseReport.missedMutations,
  falseRejects: views.baseReport.falseRejects,
});
gate('mutation-zero-pass-1200', views.scaleReport.missedMutations.length === 0 && views.scaleReport.falseRejects.length <= 2, `1200 条变异漏放 ${views.scaleReport.missedMutations.length}，合法误拒 ${views.scaleReport.falseRejects.length}（上限 2）`, {
  missedMutations: views.scaleReport.missedMutations,
  falseRejects: views.scaleReport.falseRejects,
});
gate('verdict-partition-400', views.baseResult.acceptedCount + views.baseResult.rejectedCount === views.baseResult.total, `可放行 ${views.baseResult.acceptedCount} + 退回 ${views.baseResult.rejectedCount} = ${views.baseResult.total}`);
gate('verdict-partition-1200', views.scaleResult.acceptedCount + views.scaleResult.rejectedCount === views.scaleResult.total, `可放行 ${views.scaleResult.acceptedCount} + 退回 ${views.scaleResult.rejectedCount} = ${views.scaleResult.total}`);

const evidenceMissing = views.baseResult.rejected.flatMap((analysis) =>
  analysis.issues.filter((issue) => !issue.category || !issue.path || issue.range.byteStart < 0 || issue.range.byteEnd <= issue.range.byteStart).map((issue) => `${analysis.input.id}:${issue.code}`),
);
gate('return-evidence-locatable', evidenceMissing.length === 0, `32 条退回片段均有类别、路径和字节区间；缺失依据 ${evidenceMissing.length}`, evidenceMissing.slice(0, 20));

const perf400Path = resolve(artifactDir, 'perf-400.json');
const perf1200Path = resolve(artifactDir, 'perf-1200.json');
const perf400 = existsSync(perf400Path) ? readJson<Record<string, number | boolean>>(perf400Path) : null;
const perf1200 = existsSync(perf1200Path) ? readJson<Record<string, number | boolean>>(perf1200Path) : null;
const performanceSummaryPath = resolve(artifactDir, 'performance-summary.json');
const performanceSummary = existsSync(performanceSummaryPath)
  ? readJson<{
      ratios: { p95: number; maxRss: number };
      pass: { baseP95: boolean; baseRss: boolean; scaleTimeRatio: boolean; scaleRssRatio: boolean };
      base400: { p95Ms: number; maxRssMiB: number };
      scale1200: { p95Ms: number; maxRssMiB: number };
    }>(performanceSummaryPath)
  : null;
if (perf400 && perf1200) {
  const p95Ratio = Number(perf1200.p95Ms) / Number(perf400.p95Ms);
  const rssRatio = Number(perf1200.peakRssMiB) / Number(perf400.peakRssMiB);
  gate('performance-400', Boolean(perf400.p95Pass && perf400.rssPass), `400 条 p95=${perf400.p95Ms}ms（≤2500），峰值 RSS=${perf400.peakRssMiB}MiB（≤384）`, perf400);
  if (performanceSummary) {
    const pass = performanceSummary.pass.scaleTimeRatio && performanceSummary.pass.scaleRssRatio;
    gate('scale-multipliers', pass, `独立进程采样：1200/400 p95 比值=${performanceSummary.ratios.p95}（≤2.5），峰值 RSS 比值=${performanceSummary.ratios.maxRss}（≤1.5）；400 p95=${performanceSummary.base400.p95Ms}ms/RSS=${performanceSummary.base400.maxRssMiB}MiB，1200 p95=${performanceSummary.scale1200.p95Ms}ms/RSS=${performanceSummary.scale1200.maxRssMiB}MiB`, performanceSummary);
  } else {
    gate('scale-multipliers', p95Ratio <= 2.5 && rssRatio <= 1.5, `重复基准：1200/400 p95 比值=${p95Ratio.toFixed(3)}（≤2.5），RSS 比值=${rssRatio.toFixed(3)}（≤1.5）`, { p95Ratio, rssRatio, perf1200 });
  }
} else {
  gate('performance-400', false, '缺少 artifacts/perf-400.json 或 artifacts/perf-1200.json；请先运行 scripts/run-acceptance.sh 中的基准命令');
  gate('scale-multipliers', false, '缺少基准报告');
}
if (!perf400) gate('performance-400', false, '缺少 artifacts/perf-400.json');

const stressEntries = Array.from({ length: 500 }, (_, index) => ({
  fragmentId: `BATCH-FAIL-${String(index + 1).padStart(4, '0')}`,
  lineageId: `LIN-UNRESOLVED-${index % 40}`,
  byteStart: index * 173,
  byteEnd: index * 173 + 96,
  category: 'unadjudicable' as const,
  path: `html/table/tbody/tr[${index % 9 + 1}]/td[${index % 4 + 1}]/attribute-boundary`,
  reason: '结构无法裁定：嵌套与属性边界同时变形，需要志愿者按给出的片段标识和字节区间重提该片段。'.repeat(2),
}));
const failureDigest = buildFailureDigest(stressEntries, 'batch-unadjudicable-example');
writeJson(resolve(artifactDir, 'failure-summary-example.json'), failureDigest);
gate('failure-digest-bounded', failureDigest.summaryBytes <= FAILURE_SUMMARY_LIMIT_BYTES, `失败定位摘要 ${failureDigest.summaryBytes} bytes ≤ ${FAILURE_SUMMARY_LIMIT_BYTES}，条目 ${failureDigest.entries.length}/${failureDigest.totalEntries}，truncated=${failureDigest.truncated}`, failureDigest);

const server = await startStaticServer(resolve(root, 'web'), 0);
const baseUrl = `http://127.0.0.1:${server.port}`;
const browser = await launchAuditBrowser();
const browserSummary: Record<string, unknown> = { baseUrl };

try {
  const ref400 = readJson<ReferenceFile>(resolve(root, 'corpus/genealogy-reference-400.json'));
  const ref1200 = readJson<ReferenceFile>(resolve(root, 'corpus/genealogy-reference-1200.json'));
  const lab400 = await runLabAudit(browser, baseUrl, 400);
  const browser400 = compareBrowserRecords(ref400.fragments.filter((fragment) => fragment.expectedVerdict === 'accept'), lab400.records);
  browserSummary.lab400 = { checked: browser400.checked, mismatchCount: browser400.mismatchCount, consoleErrors: lab400.consoleErrors.length, pageErrors: lab400.pageErrors.length };
  gate('browser-attribution-400', browser400.mismatchCount === 0 && lab400.pageErrors.length === 0, `真实 Chromium 400 条归属错位 ${browser400.mismatchCount}，核对 ${browser400.checked} 个合法片段，页面错误 ${lab400.pageErrors.length}`, { comparison: browser400, pageErrors: lab400.pageErrors.slice(0, 10), consoleErrors: lab400.consoleErrors.slice(0, 10) });

  const lab1200 = await runLabAudit(browser, baseUrl, 1200);
  const browser1200 = compareBrowserRecords(ref1200.fragments.filter((fragment) => fragment.expectedVerdict === 'accept'), lab1200.records);
  browserSummary.lab1200 = { checked: browser1200.checked, mismatchCount: browser1200.mismatchCount, consoleErrors: lab1200.consoleErrors.length, pageErrors: lab1200.pageErrors.length };
  gate('browser-attribution-1200', browser1200.mismatchCount === 0 && lab1200.pageErrors.length === 0, `真实 Chromium 1200 条归属错位 ${browser1200.mismatchCount}，核对 ${browser1200.checked} 个合法片段，页面错误 ${lab1200.pageErrors.length}`, { comparison: browser1200, pageErrors: lab1200.pageErrors.slice(0, 10) });

  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
  const pageErrors: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(String(error)));
  await page.goto(`${baseUrl}/index.html`, { waitUntil: 'load', timeout: 30000 });
  await page.waitForFunction(() => (window as unknown as { __publicReady?: boolean }).__publicReady === true, { timeout: 30000 });
  await page.waitForSelector('#merged-board .lineage-card', { timeout: 10000 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: resolve(screenshotDir, 'public-merged.png') });

  const publicExtract = await page.evaluate('window.__extractPublicAudit()') as PublicExtract;

  const cardById = new Map(publicExtract.cards.map((card) => [card.id, card]));
  const mergedTextMismatches: Array<Record<string, unknown>> = [];
  for (const lineage of views.baseResult.mergedLineages) {
    const card = cardById.get(lineage.lineageId);
    if (!card) {
      mergedTextMismatches.push({ lineageId: lineage.lineageId, message: 'public merged card missing' });
      continue;
    }
    const representativeId = lineage.sourceFragmentIds[0];
    const representative = views.baseResult.accepted.find((analysis) => analysis.input.id === representativeId);
    const expectedTexts = representative?.attribution.items.filter((item) => item.kind === 'text').map((item) => item.text) ?? [];
    if (card.textNodes.length !== expectedTexts.length || card.textNodes.some((text, index) => text !== expectedTexts[index])) {
      mergedTextMismatches.push({ lineageId: lineage.lineageId, expectedCount: expectedTexts.length, actualCount: card.textNodes.length, firstDifference: expectedTexts.find((text, index) => text !== card.textNodes[index]) ?? card.textNodes.find((text, index) => text !== expectedTexts[index]) });
    }
  }
  const expectedLedgerIds = views.baseResult.analyses.map((analysis) => analysis.input.id).sort();
  const actualLedgerIds = [...publicExtract.ledgerIds].sort();
  const ledgerComplete = JSON.stringify(expectedLedgerIds) === JSON.stringify(actualLedgerIds);
  gate('public-annotation-and-merge', publicExtract.ready && !publicExtract.dangerous && ledgerComplete && mergedTextMismatches.length === 0, `公开页世系卡 ${publicExtract.cards.length}，台账片段 ${publicExtract.ledgerIds.length}/${expectedLedgerIds.length}，合并表文字错位 ${mergedTextMismatches.length}，危险结构 ${publicExtract.dangerous}`, { mergedTextMismatches: mergedTextMismatches.slice(0, 30), ledgerComplete });

  await page.click('.tab-button[data-tab="ledger"]');
  await page.waitForSelector('#ledger-body .ledger-row', { timeout: 10000 });
  const ledgerVisible = await page.locator('#ledger-body .ledger-row').first().isVisible();
  const pathVisible = await page.locator('.path-cell .mono').first().textContent();
  await page.screenshot({ path: resolve(screenshotDir, 'fragment-ledger.png') });
  gate('volunteer-visible-paths', ledgerVisible && Boolean(pathVisible?.includes('table>')), `台账路径标注可见：${pathVisible?.slice(0, 120) ?? ''}`, { ledgerVisible, pathVisible });

  await page.click('.ledger-row[data-fragment-id="X-001"]');
  await page.waitForSelector('#drawer:not([hidden]) .issue-card', { timeout: 10000 });
  const drawerText = await page.locator('#drawer').innerText();
  await page.screenshot({ path: resolve(screenshotDir, 'return-evidence-drawer.png') });
  gate('return-drawer-evidence', drawerText.includes('字节区间') && drawerText.includes('X-001'), '退回抽屉展示类别、路径与 UTF-8 字节区间');
  await page.close();
  browserSummary.public = { cards: publicExtract.cards.length, ledgerRows: publicExtract.ledgerIds.length, pageErrors };
} finally {
  await browser.close();
  await server.close();
}

const report = {
  schema: 'genealogy-acceptance-report-v1',
  passed: failures.length === 0,
  startedAt,
  finishedAt: new Date().toISOString(),
  elapsedMs: Date.now() - startedMs,
  counts: {
    batch400: views.baseResult.total,
    accepted400: views.baseResult.acceptedCount,
    rejected400: views.baseResult.rejectedCount,
    duplicateGroups400: views.baseResult.duplicateGroups.length,
    batch1200: views.scaleResult.total,
    accepted1200: views.scaleResult.acceptedCount,
    rejected1200: views.scaleResult.rejectedCount,
    duplicateGroups1200: views.scaleResult.duplicateGroups.length,
  },
  gates,
  failures,
  browser: browserSummary,
  performance: { base: perf400, scale: perf1200 },
  failureDigest: { summaryBytes: failureDigest.summaryBytes, limitBytes: FAILURE_SUMMARY_LIMIT_BYTES, entries: failureDigest.entries.length, truncated: failureDigest.truncated },
};
writeJson(resolve(artifactDir, 'acceptance-report.json'), report);
console.log(`\nACCEPTANCE ${report.passed ? 'PASS' : 'FAIL'} in ${(report.elapsedMs / 1000).toFixed(1)}s; report=artifacts/acceptance-report.json`);
if (!report.passed) {
  console.error('Failed gates:', failures.join(', '));
  process.exit(1);
}
