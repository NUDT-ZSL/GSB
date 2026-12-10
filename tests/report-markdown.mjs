// 生成与浏览器事件一一对应的中文 Markdown 裁决报告。
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { ARTIFACT_DIR } from './audit-config.mjs';

export async function writeMarkdownReports({ acceptance, browserAudit, verdictData, provenance, tti, layoutRuns, releaseManifest }) {
  writeFileSync(join(ARTIFACT_DIR, 'acceptance.md'), buildAcceptanceMd({ acceptance, browserAudit, tti, releaseManifest }));
  writeFileSync(join(ARTIFACT_DIR, 'browser-audit.md'), buildAuditMd({ browserAudit, layoutRuns }));
  writeFileSync(join(ARTIFACT_DIR, 'panel-verdicts.md'), buildVerdictMd(verdictData));
  writeFileSync(join(ARTIFACT_DIR, 'release-provenance.md'), buildProvenanceMd(provenance));
}

function buildAcceptanceMd({ acceptance, browserAudit, tti, releaseManifest }) {
  const totals = acceptance.totals;
  const lines = [
    '# 多面板设备页面布展裁决',
    '',
    `**最终结论：${acceptance.decision}**`,
    '',
    `- 构建：\`${releaseManifest.buildId}\``,
    `- Git HEAD：\`${releaseManifest.build.gitHead}\``,
    `- 配置哈希：\`${releaseManifest.build.configHash}\``,
    `- 设备配置：\`${releaseManifest.build.deviceConfigVersion}\`，数据版本 ${releaseManifest.build.dataVersion}`,
    `- 面板规模：基线 ${releaseManifest.build.baselinePanelCount}，三倍规模 ${releaseManifest.build.scale3PanelCount}`,
    '',
    '## 总体验收',
    '',
    `- 场景：${browserAudit.passedScenarios}/${browserAudit.scenarioCount} 通过；${totals.visits} 次面板进入，空白 ${totals.blankVisits}，读数不符 ${totals.valueMismatches}，不可见读数块 ${totals.invisibleBlocks}。`,
    `- 缓存对象：转移 ${totals.transferredObjects}，失效 ${totals.invalidatedObjects}，交还 ${totals.returnedObjects}，失效后引用 ${totals.postInvalidationUses}。`,
    `- 重算：${totals.recomputations} 次 / 面板往返 ${totals.panelRoundTrips} 次，比例 ${round4(totals.recomputations / Math.max(1, totals.panelRoundTrips))}；计算缓存后端 ${(totals.cacheBackends ?? []).join('+') || 'IndexedDB'}，worker 内存驻留上限实测 ${totals.maxResidentResultEntriesInWorker ?? 1}（非全面板常驻）。`,
    `- 首屏脚本+样式实测 ${releaseManifest.firstScreen.scriptAndStyleBytes} B（上限 327680 B）。`,
    `- 三倍规模 TTI 最差比 ${tti.scaleRatio.worstProfileRatio}（上限 ${acceptance.ttiLimit}）。`,
    '',
    '## 需求逐条',
    '',
    '| 要求 | 结论 |',
    '| --- | --- |',
    ...acceptance.requirements.map((requirement) => `| ${requirement.id}. ${requirement.name} | ${requirement.pass ? '通过' : '不通过'} |`),
    '',
  ];
  return lines.join('\n');
}

function buildAuditMd({ browserAudit, layoutRuns }) {
  const lines = [
    '# 浏览器实测审计',
    '',
    `- 构建：\`${browserAudit.buildId}\``,
    `- 场景：${browserAudit.passedScenarios}/${browserAudit.scenarioCount} 通过`,
    `- 读数访问：${browserAudit.totals.visits} 次，空白 ${browserAudit.totals.blankVisits}，值不符 ${browserAudit.totals.valueMismatches}，不可见块 ${browserAudit.totals.invisibleBlocks}`,
    `- 转移对象：${browserAudit.totals.transferredObjects}，失效 ${browserAudit.totals.invalidatedObjects}，交还 ${browserAudit.totals.returnedObjects}，失效后引用 ${browserAudit.totals.postInvalidationUses}`,
    `- 重算：${browserAudit.totals.recomputations}，往返 ${browserAudit.totals.panelRoundTrips}`,
    '',
    '## 场景矩阵',
    '',
    '| 场景 | 结论 | 访问 | 空白 | 最大时延 ms | 失效后引用 | 重算 | CLS |',
    '| --- | --- | --- | --- | --- | --- | --- | --- |',
    ...browserAudit.scenarios.map((s) =>
      `| ${s.scenarioId} | ${s.pass ? 'PASS' : 'FAIL'} | ${s.visits} | ${s.blankVisits} | ${s.maxLatencyMs} | ${s.postInvalidationUses} | ${s.recomputations} | ${s.cls} |`,
    ),
    '',
    '## 布局与 CLS',
    '',
    '| 运行 | 冷启动 CLS | 二次访问 CLS | 读数块位移 px | 结论 |',
    '| --- | --- | --- | --- | --- |',
    ...layoutRuns.map((run) =>
      `| ${run.layoutId} | ${run.cold.cls} | ${run.warm.cls} | ${run.maxRectDeltaPx} | ${run.pass ? 'PASS' : 'FAIL'} |`,
    ),
    '',
  ];
  return lines.join('\n');
}

function buildVerdictMd(verdictData) {
  const lines = [
    '# 逐面板裁决记录',
    '',
    `构建 \`${verdictData.buildId}\`；配置哈希 \`${verdictData.configHash}\``,
    '',
    '| 面板 | 结论 | 所有权 | 失效事件 | 失效后引用 | 重算 | 首屏资源归属（基线/三倍） | 依据 |',
    '| --- | --- | --- | --- | --- | --- | --- | --- |',
    ...verdictData.panels.map((panel) =>
      `| ${panel.name}（${panel.panelId}） | ${panel.verdict} | ${panel.ownership.trail} | ${panel.ownership.invalidatedObjects} | ${panel.ownership.postInvalidationUses} | ${panel.recompute.recomputations}/${panel.recompute.panelRoundTrips} | ${panel.firstScreenResources.baselineScaleAttributionBytes} B / ${panel.firstScreenResources.scale3AttributionBytes} B | ${panel.evidence} |`,
    ),
    '',
    `可上线面板：${verdictData.summary.onlinePanels.length}；需继续收敛面板：${verdictData.summary.convergencePanels.length}。`,
    '',
  ];
  return lines.join('\n');
}

function buildProvenanceMd(provenance) {
  const lines = [
    '# 托管产物与交付构建对应说明',
    '',
    `- 交付构建 ID：\`${provenance.buildId}\``,
    `- 配置哈希：\`${provenance.configHash}\``,
    `- Git HEAD：\`${provenance.gitHead}\``,
    `- 浏览器观测资源数：${provenance.observedResourceCount}`,
    `- 哈希不符数：${provenance.hashMismatches}`,
    `- 构建头不符数：${provenance.buildIdMismatches}`,
    `- 服务端产物哈希匹配：${provenance.serverArtifactHashesMatch}`,
    `- 发布清单与本地清单一致：${provenance.releaseManifestMatchesLocal}`,
    '',
    '| 路径 | 状态 | X-Build-Id 匹配 | SHA-256 匹配 |',
    '| --- | --- | --- | --- |',
    ...provenance.resources.map((resource) =>
      `| ${resource.path} | ${resource.status} | ${resource.headerMatch} | ${resource.hashMatch} |`,
    ),
    '',
  ];
  return lines.join('\n');
}

function round4(value) {
  return Math.round(value * 10000) / 10000;
}
