import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { startWorkbenchServer } from '../core/static-server.js';
import { loadBatch, loadReference, projectRoot, readJson } from '../core/io.js';
import { adjudicateBatch } from '../core/adjudicate.js';
import { compareWithReference } from '../core/compare.js';
import { sha256 } from '../core/corpus-generator.js';
import { parseStylesheet } from '../core/css-syntax.js';
import {
  capturePreviewScreenshots,
  runConsoleUiAudit,
  runConsistencyAudit,
  runPaintAudit,
  type ConsistencyAuditResult,
  type ConsoleUiAuditResult,
  type PaintAuditResult,
} from '../core/browser-audit.js';
import type { AdjudicationResult, ReferenceComparison, StyleBatchFile, StyleReferenceFile } from '../core/types.js';

interface Gate {
  id: string;
  pass: boolean;
  summary: string;
  details?: unknown;
}

interface LoadedBatch {
  batch: StyleBatchFile;
  reference: StyleReferenceFile;
  result: AdjudicationResult;
  comparison: ReferenceComparison;
}

const root = projectRoot();
const artifactsDir = resolve(root, 'artifacts');
const screenshotsDir = resolve(artifactsDir, 'screenshots');
mkdirSync(screenshotsDir, { recursive: true });
const startedAt = new Date();
const gates: Gate[] = [];

function gate(id: string, pass: boolean, summary: string, details?: unknown): void {
  gates.push({ id, pass, summary, details });
  console.log(`[${pass ? 'PASS' : 'FAIL'}] ${id} — ${summary}`);
}

function loadAndAdjudicate(name: string): LoadedBatch {
  const batch = loadBatch(name);
  const reference = loadReference(name);
  const result = adjudicateBatch(batch, new Set(reference.records.map((record) => record.id)));
  const comparison = compareWithReference(result, reference);
  writeFileSync(resolve(artifactsDir, `adjudication-${name}.json`), `${JSON.stringify(result, null, 2)}\n`);
  writeFileSync(resolve(artifactsDir, `reference-comparison-${name}.json`), `${JSON.stringify(comparison, null, 2)}\n`);
  return { batch, reference, result, comparison };
}

function runNodeCli(scriptRelative: string, args: string[], extraEnv: NodeJS.ProcessEnv = {}): { status: number | null; stdout: string; stderr: string } {
  const result = spawnSync(process.execPath, ['--expose-gc', scriptRelative, ...args], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, ...extraEnv },
    timeout: 180000,
  });
  return { status: result.status, stdout: result.stdout ?? '', stderr: result.stderr ?? '' };
}

function ensureCorpusAndView(): void {
  if (!existsSync(resolve(root, 'corpus/manifest.json'))) {
    const result = spawnSync('npx', ['tsx', 'src/cli/generate.ts'], { cwd: root, encoding: 'utf8', shell: true });
    if (result.status !== 0) throw new Error(`语料生成失败：${result.stderr || result.stdout}`);
  }
  if (!existsSync(resolve(root, 'web/data/manifest.json'))) {
    const result = spawnSync('npx', ['tsx', 'src/cli/build-view.ts'], { cwd: root, encoding: 'utf8', shell: true });
    if (result.status !== 0) throw new Error(`视图构建失败：${result.stderr || result.stdout}`);
  }
}

async function main(): Promise<void> {
  ensureCorpusAndView();

  console.log('== 1. 参照对账与逐条裁定 ==');
  const base = loadAndAdjudicate('base');
  const release = loadAndAdjudicate('release');
  const whitespace = loadAndAdjudicate('edge-whitespace');
  const singleValid = loadAndAdjudicate('edge-single-valid');
  const singleBad = loadAndAdjudicate('edge-single-bad');

  gate(
    'reference-base-zero-diff',
    base.comparison.pass && base.comparison.normalizationMismatchCount === 0,
    `base ${base.result.total} 条 / 参照覆盖 ${base.comparison.coveredCount} / 未覆盖单列 ${base.comparison.uncoveredIds.length}；归一不一致 ${base.comparison.normalizationMismatchCount}，状态差异 ${base.comparison.statusMismatches.length}，原因差异 ${base.comparison.reasonMismatches.length}，追溯差异 ${base.comparison.traceMismatches.length}`,
    base.comparison,
  );
  gate(
    'reference-release-all-effective',
    release.comparison.pass && release.result.ineffectiveCount === 0 && release.result.verdict === 'releasable',
    `release ${release.result.total} 条全部生效，参照零差异，结论 ${release.result.verdict}，代价档 ${release.result.drawCostTier}`,
    { comparison: release.comparison, verdict: release.result.verdict },
  );
  gate(
    'edge-boundary-batches',
    whitespace.result.total === 0 && whitespace.result.verdict === 'inconclusive' && whitespace.comparison.pass
      && singleValid.result.total === 1 && singleValid.result.verdict === 'releasable' && singleValid.comparison.pass
      && singleBad.result.total === 1 && singleBad.result.verdict === 'needs-revision'
      && singleBad.result.reasonCounts['unit-out-of-range'] === 1 && singleBad.comparison.pass,
    '仅空白批次→inconclusive；单条合法→releasable；单条越界→needs-revision/unit-out-of-range',
    {
      whitespace: whitespace.result.verdict,
      singleValid: singleValid.result.verdict,
      singleBad: { verdict: singleBad.result.verdict, reasons: singleBad.result.reasonCounts },
    },
  );

  const expectedIneffectiveIds = new Set(base.reference.records.filter((record) => record.status === 'ineffective').map((record) => record.id));
  const expectedEffectiveIds = new Set(base.reference.records.filter((record) => record.status === 'effective').map((record) => record.id));
  const actualById = new Map(base.result.decisions.map((decision) => [decision.id, decision]));
  let missedDefects = 0;
  let falseRejects = 0;
  for (const id of expectedIneffectiveIds) {
    if (actualById.get(id)?.status === 'effective') missedDefects += 1;
  }
  for (const id of expectedEffectiveIds) {
    if (actualById.get(id)?.status === 'ineffective') falseRejects += 1;
  }
  gate(
    'admission-misclassification',
    missedDefects === 0 && falseRejects <= 2,
    `参照覆盖批次中：非法/被覆盖/缺失条目误放为生效 ${missedDefects}（要求 0）；合法条目误判未生效 ${falseRejects}（上限 2）`,
    { missedDefects, falseRejects, expectedIneffective: expectedIneffectiveIds.size, expectedEffective: expectedEffectiveIds.size },
  );

  const requiredCodes = ['property-name-escape', 'unit-out-of-range', 'duplicate-covered', 'var-fallback-missing'] as const;
  const codePresence = Object.fromEntries(requiredCodes.map((code) => [code, base.result.reasonCounts[code] ?? 0]));
  const allIssuesLocated = base.result.decisions
    .filter((decision) => decision.status === 'ineffective')
    .every((decision) => decision.reasonCode && decision.reasonLabel && decision.position.line >= 1 && decision.position.column >= 1);
  gate(
    'reason-taxonomy-distinct',
    requiredCodes.every((code) => codePresence[code] > 0) && allIssuesLocated,
    `四类必备原因均出现且互不混淆：${JSON.stringify(codePresence)}；全部未生效条目含类别与行列位置`,
    codePresence,
  );

  const baseSheetCss = readFileSync(resolve(root, 'corpus/sheets/style-sheet-base.css'), 'utf8');
  let locationMismatches = 0;
  for (const decision of base.result.decisions) {
    const slice = baseSheetCss.slice(decision.position.offset, decision.position.endOffset);
    if (slice !== decision.rawText) locationMismatches += 1;
  }
  gate(
    'issue-positions-match-text',
    locationMismatches === 0,
    `逐条位置区间回切样式文本：${base.result.ineffectiveCount} 条未生效声明全部定位一致，不一致 ${locationMismatches}`,
    { locationMismatches },
  );

  const decisionIds = new Set(base.result.decisions.map((decision) => decision.id));
  const replaced = base.result.decisions.filter((decision) => decision.expansions.length > 0 || (decision.resolution?.steps.length ?? 0) > 0);
  const untraceable = replaced.filter((decision) => decision.trace.length === 0 || decision.trace.some((step) => !step.sourceDeclarationId));
  const danglingSources = base.result.decisions.flatMap((decision) => decision.trace)
    .filter((step) => step.sourceDeclarationId && !decisionIds.has(step.sourceDeclarationId))
    .length;
  const coveredWithoutWinner = base.result.decisions
    .filter((decision) => decision.reasonCode === 'duplicate-covered')
    .filter((decision) => !decision.cascade.winnerId || !decisionIds.has(decision.cascade.winnerId))
    .length;
  gate(
    'expansion-var-traceability',
    replaced.length > 0 && untraceable.length === 0 && danglingSources === 0 && coveredWithoutWinner === 0 && base.result.untraceableCount === 0,
    `发生简写展开/变量替换的声明 ${replaced.length} 条，追溯缺失 ${untraceable.length}，悬空来源编号 ${danglingSources}，覆盖归属缺失 ${coveredWithoutWinner}`,
    { replaced: replaced.length, untraceable: untraceable.length, danglingSources, coveredWithoutWinner, tracedCount: base.result.tracedCount },
  );

  const manifest = readJson<{
    base: { sha256: string; sheet: string; declarations: number };
    release: { sha256: string; sheet: string; declarations: number };
  }>(resolve(root, 'corpus/manifest.json'));
  const viewManifest = readJson<{ sheets: Array<{ id: string; css: string; sha256: string }> }>(resolve(root, 'web/data/manifest.json'));
  const correspondenceErrors: string[] = [];
  for (const id of ['base', 'release'] as const) {
    const loaded = id === 'base' ? base : release;
    const sheetPath = resolve(root, manifest[id].sheet);
    const css = readFileSync(sheetPath, 'utf8');
    if (sha256(css) !== manifest[id].sha256) correspondenceErrors.push(`${id}: corpus 哈希与清单不符`);
    if (loaded.batch.sourceSha256 !== manifest[id].sha256) correspondenceErrors.push(`${id}: 批次哈希与样式表不符`);
    const viewSheet = viewManifest.sheets.find((sheet) => sheet.id === id);
    if (!viewSheet || viewSheet.sha256 !== manifest[id].sha256) correspondenceErrors.push(`${id}: 预览清单哈希不符`);
    else {
      const publishedCss = readFileSync(resolve(root, 'web', viewSheet.css), 'utf8');
      if (sha256(publishedCss) !== manifest[id].sha256) correspondenceErrors.push(`${id}: 托管样式表字节不一致`);
    }
    const parsed = parseStylesheet(css);
    const parsedTexts = parsed.declarations.map((declaration) => declaration.text);
    const batchTexts = loaded.batch.entries.map((entry) => entry.text);
    if (parsedTexts.length !== batchTexts.length || parsedTexts.some((text, index) => text !== batchTexts[index])) {
      correspondenceErrors.push(`${id}: 解析声明序列与批次条目不一致`);
    }
  }
  gate(
    'same-stylesheet-correspondence',
    correspondenceErrors.length === 0,
    '裁定批次、独立参照之外的原始样式文本、构建后托管预览样式三者 SHA-256 与声明序列完全一致（同一份出图版本）',
    { errors: correspondenceErrors, baseHash: manifest.base.sha256, releaseHash: manifest.release.sha256 },
  );

  console.log('== 2. 性能与规模倍数 ==');
  const basePerfRun = runNodeCli('dist/cli/benchmark.js', ['--batch=base']);
  const triplePerfRun = runNodeCli('dist/cli/benchmark.js', ['--batch=triple']);
  if (basePerfRun.status !== 0) console.error(basePerfRun.stderr);
  if (triplePerfRun.status !== 0) console.error(triplePerfRun.stderr);
  const perfBase = readJson<import('../core/perf.js').PerDeclarationPerf>(resolve(artifactsDir, 'perf-base.json'));
  const perfTriple = readJson<import('../core/perf.js').PerDeclarationPerf>(resolve(artifactsDir, 'perf-triple.json'));
  gate(
    'perf-base-p95-memory',
    perfBase.p95Pass && perfBase.maxPass && perfBase.rssPass,
    `基准 ${perfBase.declarationCount} 条：单条裁定 p95=${perfBase.p95Ms}ms（≤1.2）、max=${perfBase.maxMs}ms（≤8）、峰值 RSS=${perfBase.peakRssMiB}MiB（≤256）`,
    perfBase,
  );
  gate(
    'perf-triple-absolute',
    perfTriple.p95Pass && perfTriple.maxPass && perfTriple.rssPass,
    `三倍 ${perfTriple.declarationCount} 条：p95=${perfTriple.p95Ms}ms（≤1.2）、max=${perfTriple.maxMs}ms（≤8）、峰值 RSS=${perfTriple.peakRssMiB}MiB（≤256）`,
    perfTriple,
  );
  const multiplierRun = spawnSync(process.execPath, ['scripts/measure-performance.mjs'], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, PERF_SAMPLES: process.env.PERF_SAMPLES ?? '11', PERF_PIN_CPU: process.env.PERF_PIN_CPU ?? '20' },
    timeout: 240000,
  });
  if (multiplierRun.status !== 0) console.error(multiplierRun.stderr || multiplierRun.stdout);
  const multipliers = readJson<{
    base: { p95MsMedian: number; peakRssMiBMax: number };
    triple: { p95MsMedian: number; peakRssMiBMax: number };
    ratios: { p95: number; peakRss: number };
    pass: Record<string, boolean>;
  }>(resolve(artifactsDir, 'performance-multipliers.json'));
  gate(
    'scale-multipliers',
    Object.values(multipliers.pass).every(Boolean),
    `三倍/基准：p95 比值=${multipliers.ratios.p95}（≤1.5，绝对 ${multipliers.triple.p95MsMedian}ms），峰值 RSS 比值=${multipliers.ratios.peakRss}（≤1.5，${multipliers.base.peakRssMiBMax}→${multipliers.triple.peakRssMiBMax}MiB）`,
    multipliers,
  );

  console.log('== 3. 本地静态服务与真实 Chromium 对账 ==');
  let server = null;
  let port = 4231;
  for (const candidate of [4231, 4232, 4233, 4234, 4235]) {
    try {
      server = await startWorkbenchServer(candidate);
      port = candidate;
      break;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EADDRINUSE') throw error;
    }
  }
  if (!server) throw new Error('无法启动本地静态服务（4231-4235 均占用）');
  const baseUrl = `http://127.0.0.1:${port}`;
  console.log(`静态服务：${baseUrl}`);

  let consistencyRelease: ConsistencyAuditResult | null = null;
  let consistencyBase: ConsistencyAuditResult | null = null;
  let paintDenseRelease: PaintAuditResult | null = null;
  let paintSparseRelease: PaintAuditResult | null = null;
  let paintDenseBase: PaintAuditResult | null = null;
  let uiAudit: ConsoleUiAuditResult | null = null;
  let screenshots: string[] = [];
  try {
    consistencyRelease = await runConsistencyAudit(baseUrl, 'release', release.result);
    gate(
      'browser-consistency-release',
      consistencyRelease.bindingConsistency >= 0.995
        && consistencyRelease.declarationConsistency >= 0.995
        && consistencyRelease.pageErrors.length === 0
        && consistencyRelease.checkedBindings > 500,
      `release 生效声明↔Chromium 计算样式：绑定一致率 ${(consistencyRelease.bindingConsistency * 100).toFixed(3)}%（${consistencyRelease.matchedBindings}/${consistencyRelease.checkedBindings}），声明级 ${(consistencyRelease.declarationConsistency * 100).toFixed(3)}%（${consistencyRelease.consistentDeclarations}/${consistencyRelease.effectiveDeclarationsChecked}），页面错误 ${consistencyRelease.pageErrors.length}`,
      consistencyRelease,
    );

    consistencyBase = await runConsistencyAudit(baseUrl, 'base', base.result);
    gate(
      'browser-consistency-base',
      consistencyBase.bindingConsistency >= 0.995
        && consistencyBase.declarationConsistency >= 0.995
        && consistencyBase.pageErrors.length === 0
        && consistencyBase.checkedBindings > 500,
      `base 生效声明↔Chromium 计算样式：绑定一致率 ${(consistencyBase.bindingConsistency * 100).toFixed(3)}%（${consistencyBase.matchedBindings}/${consistencyBase.checkedBindings}），声明级 ${(consistencyBase.declarationConsistency * 100).toFixed(3)}%，页面错误 ${consistencyBase.pageErrors.length}`,
      consistencyBase,
    );

    paintDenseRelease = await runPaintAudit(baseUrl, 'release', 'dense', 21, 4);
    const tierBudgetMs = { light: 800, standard: 1200, heavy: 1500 }[release.result.drawCostTier];
    gate(
      'paint-dense-first-screen',
      paintDenseRelease.p95Ms <= 1500 && paintDenseRelease.p95Ms <= tierBudgetMs,
      `release 密集档 ${paintDenseRelease.values.length} 次首屏（CPU 4x 节流 + 软件渲染，1366x768）：p95=${paintDenseRelease.p95Ms}ms（硬限 1500 / 代价档 ${release.result.drawCostTier} 预算 ${tierBudgetMs}），max=${paintDenseRelease.maxMs}ms，注记数 ${paintDenseRelease.samples ? 1200 : 0}`,
      paintDenseRelease,
    );
    paintSparseRelease = await runPaintAudit(baseUrl, 'release', 'sparse', 5, 4);
    gate(
      'paint-sparse-smoke',
      paintSparseRelease.p95Ms <= 1500,
      `release 稀疏档 p95=${paintSparseRelease.p95Ms}ms（${paintSparseRelease.samples} 次）`,
      paintSparseRelease,
    );
    paintDenseBase = await runPaintAudit(baseUrl, 'base', 'dense', 11, 4);
    gate(
      'paint-dense-base',
      paintDenseBase.p95Ms <= 1500,
      `base 待下发版密集档 p95=${paintDenseBase.p95Ms}ms（${paintDenseBase.samples} 次），max=${paintDenseBase.maxMs}ms`,
      paintDenseBase,
    );

    uiAudit = await runConsoleUiAudit(baseUrl, base.result.reasonCounts as Record<string, number>, screenshotsDir);
    gate(
      'console-adjudication-ui',
      uiAudit.rowCountOnLoad === base.result.total
        && uiAudit.baseVerdict === 'needs-revision'
        && uiAudit.reasonFilterRows === (base.result.reasonCounts['unit-out-of-range'] ?? 0)
        && uiAudit.drawerOpened
        && uiAudit.releaseVerdict === 'releasable'
        && uiAudit.pageErrors.length === 0,
      `裁定台台账加载 ${uiAudit.rowCountOnLoad} 行、base 结论 ${uiAudit.baseVerdict}、原因筛选 ${uiAudit.reasonFilterRows} 行、详情抽屉 ${uiAudit.drawerOpened}、切换 release 结论 ${uiAudit.releaseVerdict}、页面错误 ${uiAudit.pageErrors.length}`,
      uiAudit,
    );

    screenshots = await capturePreviewScreenshots(baseUrl, screenshotsDir);
    gate(
      'preview-screenshots',
      screenshots.length >= 3 && screenshots.every((path) => existsSync(path)),
      `已生成预览与台账截图 ${screenshots.length} 张：${screenshots.map((path) => path.replace(root + '/', '')).join(', ')}`,
      screenshots,
    );
  } finally {
    await new Promise<void>((resolveClose) => server?.close(() => resolveClose()));
  }

  const finishedAt = new Date();
  const passed = gates.every((item) => item.pass);
  const report = {
    schema: 'map-label-acceptance-report-v1',
    passed,
    startedAt: startedAt.toISOString(),
    finishedAt: finishedAt.toISOString(),
    elapsedMs: finishedAt.getTime() - startedAt.getTime(),
    thresholds: {
      referenceMismatches: 0,
      missedDefects: 0,
      falseRejectsMax: 2,
      bindingConsistencyMin: 0.995,
      densePaintP95Ms: 1500,
      perDeclarationP95Ms: 1.2,
      perDeclarationMaxMs: 8,
      peakRssMiB: 256,
      scaleRatioMax: 1.5,
    },
    counts: {
      baseDeclarations: base.result.total,
      baseEffective: base.result.effectiveCount,
      baseIneffective: base.result.ineffectiveCount,
      baseReasonCounts: base.result.reasonCounts,
      releaseDeclarations: release.result.total,
      tripleDeclarations: perfTriple.declarationCount,
      uncoveredReferenceIds: base.comparison.uncoveredIds,
    },
    metrics: {
      perfBase,
      perfTriple,
      multipliers,
      consistencyRelease,
      consistencyBase,
      paintDenseRelease,
      paintSparseRelease,
      paintDenseBase,
      uiAudit,
    },
    gates,
  };
  writeFileSync(resolve(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`);

  console.log('\n== 验收闸门汇总 ==');
  for (const item of gates) console.log(`${item.pass ? 'PASS' : 'FAIL'}  ${item.id}`);
  console.log(`\nACCEPTANCE ${passed ? 'PASS' : 'FAIL'}（${gates.filter((item) => item.pass).length}/${gates.length} 闸门，耗时 ${report.elapsedMs} ms）`);
  console.log(`报告：${resolve(artifactsDir, 'acceptance-report.json')}`);
  process.exit(passed ? 0 : 1);
}

main().catch((error) => {
  console.error('验收驱动异常：', error);
  const finishedAt = new Date();
  const report = {
    schema: 'map-label-acceptance-report-v1',
    passed: false,
    startedAt: startedAt.toISOString(),
    finishedAt: finishedAt.toISOString(),
    elapsedMs: finishedAt.getTime() - startedAt.getTime(),
    fatalError: error instanceof Error ? { name: error.name, message: error.message, stack: error.stack } : String(error),
    gates,
  };
  writeFileSync(resolve(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`);
  process.exit(1);
});
