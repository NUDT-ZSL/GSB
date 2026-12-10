// 审计总入口：24 个功能场景 + 8 个冷/热布局运行 + TTI 中位数测量，产出全部裁决产物。
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import {
  ARTIFACT_DIR,
  NETWORKS,
  ORDER_IDS,
  SCALES,
  VIEWPORTS,
  MATERIALS,
  scenarioId,
} from './audit-config.mjs';
import { runScenario } from './scenario-runner.mjs';
import { summarizeScenario, buildObjectLifecycles } from './analyze.mjs';
import { buildPanelVerdicts } from './panel-verdicts.mjs';
import { buildProvenance } from './provenance.mjs';
import { measureTti } from './tti-runner.mjs';
import { writeMarkdownReports } from './report-markdown.mjs';

mkdirSync(join(ARTIFACT_DIR, 'browser-events'), { recursive: true });
mkdirSync(join(ARTIFACT_DIR, 'screenshots'), { recursive: true });

const networkIds = Object.keys(NETWORKS);
const viewportIds = Object.keys(VIEWPORTS);

const results = [];
const summaries = [];

for (const scale of SCALES) {
  for (const networkId of networkIds) {
    for (const viewportId of viewportIds) {
      for (const orderId of ORDER_IDS) {
        const id = scenarioId(scale, networkId, viewportId, orderId);
        console.log(`running ${id}`);
        const result = await runScenario({ scale, networkId, viewportId, orderId });
        writeFileSync(
          join(ARTIFACT_DIR, 'browser-events', `${id}.json`),
          `${JSON.stringify({ scenarioId: id, pageUrl: result.pageUrl, buildId: result.buildId, events: result.events }, null, 2)}\n`,
        );
        const summary = summarizeScenario(result);
        results.push(result);
        summaries.push(summary);
        console.log(
          `  -> ${summary.pass ? 'PASS' : 'FAIL'} visits=${summary.visits} blank=${summary.blankVisits} ` +
            `postInvalidation=${summary.postInvalidationUses} recompute=${summary.recomputations} ` +
            `maxLatency=${summary.maxLatencyMs}ms cls=${summary.cls}`,
        );
      }
    }
  }
}

// 布局专项：8 个运行（2 规模 × 2 网络 × 2 视口），冷启动 + 二次访问，含截图。
console.log('running layout + CLS probes');
const layoutRuns = [];
for (const scale of SCALES) {
  for (const networkId of networkIds) {
    for (const viewportId of viewportIds) {
      const id = `layout__${scale}__${networkId}__${viewportId}`;
      const { measureLayout } = await import('./layout-runner.mjs');
      const run = await measureLayout({ scale, networkId, viewportId });
      layoutRuns.push(run);
      console.log(`  -> ${id} coldCls=${run.cold.cls} warmCls=${run.warm.cls} rectDelta=${run.maxRectDeltaPx}`);
    }
  }
}

// TTI 中位数：4 个 profile × 2 规模，各重复多次取中位数与三倍比。
console.log('measuring TTI medians');
const tti = await measureTti();

// 浏览器审计汇总
const totals = aggregate(summaries);
const releaseManifest = JSON.parse(readFileSync(join(ARTIFACT_DIR, '..', 'dist', 'release-manifest.json'), 'utf8'));
const browserAudit = {
  generatedAt: new Date().toISOString(),
  buildId: releaseManifest.buildId,
  configHash: releaseManifest.build.configHash,
  scenarioCount: summaries.length,
  passedScenarios: summaries.filter((summary) => summary.pass).length,
  totals,
  scenarios: summaries,
  layout: layoutRuns,
  tti,
  firstScreenBytes: releaseManifest.firstScreen,
};
writeFileSync(join(ARTIFACT_DIR, 'browser-audit.json'), `${JSON.stringify(browserAudit, null, 2)}\n`);

// 逐面板裁决
const verdictData = buildPanelVerdicts({ results, summaries, releaseManifest, materials: MATERIALS });
writeFileSync(join(ARTIFACT_DIR, 'panel-verdicts.json'), `${JSON.stringify(verdictData, null, 2)}\n`);

// 溯源：浏览器实际访问资源 vs dist 哈希
const provenance = await buildProvenance({ results, releaseManifest });
writeFileSync(join(ARTIFACT_DIR, 'provenance.json'), `${JSON.stringify(provenance, null, 2)}\n`);
writeFileSync(join(ARTIFACT_DIR, 'release-provenance.json'), `${JSON.stringify(provenance, null, 2)}\n`);

// 总验收
const acceptance = buildAcceptance({ summaries, totals, layoutRuns, tti, verdictData, provenance, releaseManifest });
writeFileSync(join(ARTIFACT_DIR, 'acceptance.json'), `${JSON.stringify(acceptance, null, 2)}\n`);
writeFileSync(join(ARTIFACT_DIR, 'tti.json'), `${JSON.stringify(tti, null, 2)}\n`);
writeFileSync(join(ARTIFACT_DIR, 'layout-shift.json'), `${JSON.stringify({ runs: layoutRuns }, null, 2)}\n`);
writeFileSync(
  join(ARTIFACT_DIR, 'build-manifest.json'),
  `${JSON.stringify(releaseManifestWithMaterials(releaseManifest), null, 2)}\n`,
);

await writeMarkdownReports({ acceptance, browserAudit, verdictData, provenance, tti, layoutRuns, releaseManifest });

const failed = summaries.filter((summary) => !summary.pass);
console.log(`\nscenarios ${summaries.length - failed.length}/${summaries.length} passed`);
if (failed.length) {
  console.error('FAILING SCENARIOS:', failed.map((summary) => summary.scenarioId).join(', '));
  process.exitCode = 1;
}

function aggregate(items) {
  const sum = (field) => items.reduce((acc, item) => acc + item[field], 0);
  return {
    visits: sum('visits'),
    blankVisits: sum('blankVisits'),
    valueMismatches: sum('valueMismatches'),
    invisibleBlocks: sum('invisibleBlocks'),
    overDeadline: sum('overDeadline'),
    transferredObjects: sum('transferredObjects'),
    acquiredObjects: sum('acquiredObjects'),
    invalidatedObjects: sum('invalidatedObjects'),
    returnedObjects: sum('returnedObjects'),
    postInvalidationUses: sum('postInvalidationUses'),
    missingInvalidation: sum('missingInvalidation'),
    missingReturn: sum('missingReturn'),
    recomputations: sum('recomputations'),
    cacheHits: sum('cacheHits'),
    maxResidentResultEntriesInWorker: Math.max(...items.map((item) => item.maxResidentResultEntriesInWorker ?? 0)),
    cacheBackends: [...new Set(items.map((item) => item.cacheBackend).filter(Boolean))],
    panelRoundTrips: sum('panelRoundTrips'),
    consoleErrors: sum('consoleErrors'),
    maxLatencyMs: Math.max(...items.map((item) => item.maxLatencyMs)),
  };
}

function buildAcceptance({ summaries, totals, layoutRuns, tti, verdictData, provenance, releaseManifest }) {
  const firstScreenBytes = releaseManifest.firstScreen.scriptAndStyleBytes;
  const byteLimit = 327680;
  const maxByteLimit = 409600;
  const extraSteps = Math.ceil(Math.max(0, firstScreenBytes - byteLimit) / 20480);
  const ttiLimit = Math.min(2.0, 1.6 - 0.1 * extraSteps);
  const requirements = [
    { id: 1, name: '读数可见与 1.5s 时延', pass: totals.blankVisits === 0 && totals.valueMismatches === 0 && totals.invisibleBlocks === 0 && totals.overDeadline === 0 },
    { id: 2, name: '失效后零引用', pass: totals.postInvalidationUses === 0 && totals.missingInvalidation === 0 && totals.missingReturn === 0 },
    { id: 3, name: '重算比 ≤ 0.05', pass: totals.recomputations / Math.max(1, totals.panelRoundTrips) <= 0.05 },
    { id: 4, name: '首屏 JS+CSS ≤ 320KB 且首屏可读', pass: firstScreenBytes <= byteLimit },
    { id: 5, name: '三倍规模 TTI 与字节互换', pass: tti.scaleRatio.worstProfileRatio <= ttiLimit && firstScreenBytes <= maxByteLimit },
    { id: 6, name: 'CLS ≤ 0.05 且读数块零位移', pass: layoutRuns.every((run) => run.cold.cls <= 0.05 && run.warm.cls <= 0.05 && run.maxRectDeltaPx === 0) },
    { id: 7, name: '逐面板裁决齐全', pass: verdictData.panels.length === MATERIALS.panelList.scale3PanelCount },
    { id: 8, name: '托管产物与交付构建对应', pass: provenance.pass },
  ];
  const decision = requirements.every((requirement) => requirement.pass) ? '可上线' : '需继续收敛';
  return {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    decision,
    build: releaseManifest.build,
    totals,
    ttiLimit,
    firstScreenBytes,
    requirements,
    scenarioPass: summaries.every((summary) => summary.pass),
  };
}

function releaseManifestWithMaterials(manifest) {
  return {
    ...manifest,
    materials: MATERIALS.panelList,
  };
}
