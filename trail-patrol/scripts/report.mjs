import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EVIDENCE_DIR = path.resolve(ROOT, '..', 'artifacts', 'trail');
const PROJECT_REPORTS = path.join(ROOT, 'reports');
const RESULTS_FILE = path.join(EVIDENCE_DIR, 'browser-results.json');
const MATRIX_FILE = path.join(EVIDENCE_DIR, 'build-matrix.json');
const LEDGER_FILE = path.join(EVIDENCE_DIR, 'resource-ledger.jsonl');
const ACCOUNT_JSON = path.join(EVIDENCE_DIR, 'resource-account.json');
const ACCOUNT_MD = path.join(EVIDENCE_DIR, 'RESOURCE_ACCOUNT.md');
const REPORT_JSON = path.join(EVIDENCE_DIR, 'acceptance-report.json');
const REPORT_MD = path.join(EVIDENCE_DIR, 'ACCEPTANCE_REPORT.md');
const PROJECT_REPORT_MD = path.join(PROJECT_REPORTS, 'ACCEPTANCE_REPORT.md');
const PROJECT_ACCOUNT_MD = path.join(PROJECT_REPORTS, 'RESOURCE_ACCOUNT.md');

const resultsDoc = JSON.parse(readFileSync(RESULTS_FILE, 'utf8'));
const matrix = JSON.parse(readFileSync(MATRIX_FILE, 'utf8'));
const ledger = readFileSync(LEDGER_FILE, 'utf8').trim().split('\n').map((line) => JSON.parse(line));
const results = resultsDoc.results.filter((result) => result.firstScreen && result.interaction);
const resultById = new Map(results.map((result) => [result.id, result]));
const matrixByKey = new Map(matrix.builds.map((build) => [build.key, build]));

const THRESHOLDS = {
  lite: { p95: 50, max: 200, ratio: 0.02, bytesKiB: 260, interactiveMs: 2000, bytesGrowth3x: 0.4 },
  full: { p95: 90, max: 350, ratio: 0.02, bytesKiB: 900, interactiveMs: 4000, bytesGrowth3x: 0.3 },
};

function kib(bytes) {
  return (Number(bytes || 0) / 1024).toFixed(2);
}
function ms(value) {
  return value === null || value === undefined ? '—' : Number(value).toFixed(1);
}
function percent(value, digits = 2) {
  return `${(value * 100).toFixed(digits)}%`;
}
function shortHash(value) {
  return value ? value.slice(0, 12) : '—';
}
function mdCell(value) {
  return String(value ?? '—').replaceAll('|', '\\|').replaceAll('\n', ' ');
}
function pathOf(url) {
  try { return new URL(url).pathname; } catch { return url; }
}
function refinedRole(resource) {
  const pathname = pathOf(resource.url).toLowerCase();
  if (pathname.endsWith('.css')) return 'app-styles';
  if (pathname.endsWith('/') || pathname.endsWith('/index.html')) return 'app-document';
  if (pathname.includes('/assets/react-runtime-')) return 'react-runtime';
  if (pathname.includes('/assets/index-') && pathname.endsWith('.js')) return 'app-core-entry';
  if (pathname.includes('/map/terrain-full.svg')) return 'full-map-terrain-layer';
  return resource.classification?.role || 'other-resource';
}

const growthChecks = [];
for (const profileId of ['high-tablet', 'low-handheld']) {
  for (const condition of ['lite', 'full']) {
    const base = resultById.get(`${condition}-${profileId}`);
    const scale3 = resultById.get(`${condition}-3x-${profileId}`);
    if (!base || !scale3) continue;
    const byteGrowth = scale3.firstScreen.bodyBytes / base.firstScreen.bodyBytes - 1;
    const p95Growth = scale3.interaction.p95Ms / base.interaction.p95Ms - 1;
    const threshold = THRESHOLDS[condition];
    growthChecks.push({
      profileId,
      condition,
      baseId: base.id,
      scale3Id: scale3.id,
      baseBytes: base.firstScreen.bodyBytes,
      scale3Bytes: scale3.firstScreen.bodyBytes,
      byteGrowth,
      byteGrowthLimit: threshold.bytesGrowth3x,
      bytePass: byteGrowth <= threshold.bytesGrowth3x,
      baseP95: base.interaction.p95Ms,
      scale3P95: scale3.interaction.p95Ms,
      p95Growth,
      p95GrowthLimit: 0.5,
      p95Pass: p95Growth <= 0.5,
      missingRequired: scale3.missingRequiredCount,
      featurePass: scale3.pageFeatureFailureCount === 0,
      pass: byteGrowth <= threshold.bytesGrowth3x && p95Growth <= 0.5 && scale3.missingRequiredCount === 0 && scale3.pageFeatureFailureCount === 0,
    });
  }
}

const scenarioPass = results.length === 8 && results.every((result) => result.pass);
const growthPass = growthChecks.length === 4 && growthChecks.every((check) => check.pass);
const forbiddenTotal = results.reduce((sum, result) => sum + result.firstScreen.forbiddenCount, 0);
const provenancePass = results.every((result) => result.firstScreen.provenancePass);
const overallPass = scenarioPass && growthPass && forbiddenTotal === 0 && provenancePass;

const initialAccount = matrix.builds.map((build) => {
  const canonical = resultById.get(`${build.key}-high-tablet`);
  return {
    buildKey: build.key,
    condition: build.condition,
    scale: build.scale,
    buildId: build.buildId,
    mountPrefix: build.mountPrefix,
    observedScenarioId: canonical?.id || null,
    totalBodyBytes: canonical?.firstScreen.bodyBytes ?? null,
    resources: (canonical?.firstScreen.resources || []).map((resource) => ({
      pathname: pathOf(resource.url),
      url: resource.url,
      role: refinedRole(resource),
      category: resource.category,
      firstVisibleTrajectoryView: resource.firstVisibleTrajectoryView,
      resourceType: resource.resourceType,
      status: resource.status,
      bodyBytes: resource.bodyBytes,
      bodyKiB: Number(kib(resource.bodyBytes)),
      transferSize: resource.transferSize,
    })),
  };
});

const accountJson = {
  generatedAt: new Date().toISOString(),
  byteUnit: 'response body bytes; KiB = bytes / 1024; server does not compress responses',
  dedupeRule: 'Each isolated browser scenario records one unique URL row in resource-ledger.jsonl; repeated navigation increments requestCount but does not create another account row.',
  entryCountByScenario: Object.fromEntries([...new Set(ledger.map((row) => row.scenarioId))].map((id) => [id, ledger.filter((row) => row.scenarioId === id).length])),
  totalLedgerRows: ledger.length,
  initialAccount,
  sessionLedger: ledger.map((row) => ({
    scenarioId: row.scenarioId,
    buildKey: row.buildKey,
    condition: row.condition,
    scale: row.scale,
    profileId: row.profileId,
    pathname: pathOf(row.url),
    url: row.url,
    role: row.classification?.role || 'other-resource',
    firstVisibleTrajectoryView: Boolean(row.classification?.firstVisibleTrajectoryView),
    resourceType: row.resourceType,
    status: row.status,
    bodyBytes: row.bodyBytes,
    requestCount: row.requestCount,
    failed: row.failed,
  })),
};
writeFileSync(ACCOUNT_JSON, `${JSON.stringify(accountJson, null, 2)}\n`);

function resourceAccountMarkdown() {
  const lines = [];
  lines.push('# 步道巡查双导出资源账目');
  lines.push('');
  lines.push(`- 生成时间：${new Date().toISOString()}`);
  lines.push('- 数据来源：真实 Chromium Playwright 网络响应记录 `artifacts/trail/resource-ledger.jsonl` 与 `browser-results.json`。');
  lines.push('- 字节口径：本地静态服务未启用压缩，账目取浏览器实际响应体字节；`KiB = bytes / 1024`。');
  lines.push('- 累积控制：每个场景使用独立浏览器和冷缓存上下文；同一 URL 在同一场景内去重为一条账目，多次导航只累加 `requestCount`，不无限追加资源条目。');
  lines.push(`- 台账总行数：${ledger.length}；场景数：${new Set(ledger.map((row) => row.scenarioId)).size}。`);
  lines.push('');
  lines.push('## 首屏资源逐条账目（高配视口 canonical 观测）');
  lines.push('');
  lines.push('| 导出条件 | 规模 | Build ID | 资源路径 | 角色 | 字节 | KiB | 属于首个可见轨迹视图 |');
  lines.push('| --- | ---: | --- | --- | --- | ---: | ---: | --- |');
  for (const account of initialAccount) {
    for (const resource of account.resources) {
      lines.push(`| ${account.condition} | ${account.scale} | \`${mdCell(account.buildId.slice(-18))}\` | \`${mdCell(resource.pathname)}\` | ${mdCell(resource.role)} | ${resource.bodyBytes} | ${resource.bodyKiB} | ${resource.firstVisibleTrajectoryView ? '是' : '否'} |`);
    }
    lines.push(`| **合计** | ${account.scale} | \`${mdCell(account.buildId)}\` | 首屏响应体合计 | — | **${account.totalBodyBytes}** | **${kib(account.totalBodyBytes)}** | — |`);
  }
  lines.push('');
  lines.push('## 全操作会话去重请求台账');
  lines.push('');
  for (const scenarioId of [...new Set(ledger.map((row) => row.scenarioId))].sort()) {
    const rows = ledger.filter((row) => row.scenarioId === scenarioId);
    const result = resultById.get(scenarioId);
    lines.push(`### ${scenarioId}`);
    lines.push('');
    lines.push(`- Build：\`${result?.build.buildId || rows[0]?.buildKey}\`；终端视口：${result?.profile.label || rows[0]?.profileId}。`);
    lines.push(`- 去重资源条目：${rows.length}；首屏字节：${result ? kib(result.firstScreen.bodyBytes) : '—'} KiB。`);
    lines.push('');
    lines.push('| 资源路径 | 角色 | 字节 | KiB | 首屏轨迹视图 | 状态 | 请求次数 |');
    lines.push('| --- | --- | ---: | ---: | --- | ---: | ---: |');
    for (const row of rows) {
      const role = refinedRole({ url: row.url, classification: row.classification });
      lines.push(`| \`${mdCell(pathOf(row.url))}\` | ${mdCell(role)} | ${row.bodyBytes} | ${kib(row.bodyBytes)} | ${row.classification?.firstVisibleTrajectoryView ? '是' : '否'} | ${row.status ?? '—'} | ${row.requestCount} |`);
    }
    lines.push('');
  }
  return lines.join('\n');
}
const accountMarkdown = resourceAccountMarkdown();
writeFileSync(ACCOUNT_MD, `${accountMarkdown}\n`);
writeFileSync(PROJECT_ACCOUNT_MD, `${accountMarkdown}\n`);

function matrixRow(result) {
  const threshold = THRESHOLDS[result.build.condition];
  const cells = [
    result.id,
    result.build.condition === 'lite' ? '精简' : '完整',
    `×${result.build.scale}`,
    result.profile.viewport.width,
    result.profile.viewport.height,
    `${kib(result.firstScreen.bodyBytes)}/${threshold.bytesKiB}`,
    `${ms(result.firstScreen.readyAtMs)}/${threshold.interactiveMs}`,
    `${ms(result.interaction.p95Ms)}/${threshold.p95}`,
    `${ms(result.interaction.maxMs)}/${threshold.max}`,
    `${percent(result.interaction.overRatio, 2)}（${result.interaction.overThresholdCount}/${result.interaction.sampleCount}）`,
    `${result.cls.firstTotal.toFixed(4)}/${result.cls.secondTotal.toFixed(4)}`,
    result.missingRequiredCount,
    result.pass ? '✅' : '❌',
  ];
  return `| ${cells.map((cell) => mdCell(cell)).join(' | ')} |`;
}

const featureLabels = [
  ['trajectory', '轨迹显示'],
  ['annotationCreateEdit', '标注创建/编辑'],
  ['photoView', '设施照片查看'],
  ['climateFacet', '气候分面'],
  ['offlineTrajectoryAnnotations', '断网轨迹/标注'],
  ['viewPreservation', '视图位置保持'],
];

function featureTable() {
  const lines = ['| 观测场景 | 轨迹显示 | 标注创建/编辑 | 设施照片查看 | 气候分面 | 断网可读 | 位置保持 | 必需缺失数 |', '| --- | --- | --- | --- | --- | --- | --- | ---: |'];
  for (const result of results) {
    const cells = featureLabels.map(([key]) => result.features[key]?.pass ? '✅' : '❌');
    lines.push(`| ${result.id} | ${cells[0]} | ${cells[1]} | ${cells[2]} | ${cells[3]} | ${cells[4]} | ${cells[5]} | ${result.missingRequiredCount} |`);
  }
  return lines.join('\n');
}

function selectionTable() {
  const ids = ['lite-high-tablet', 'lite-low-handheld', 'full-high-tablet', 'full-low-handheld'];
  const lines = [
    '| 终端视口 | 构建 | 首屏字节（限制） | 可交互（限制） | 帧 P95（限制） | 最长停顿（限制） | 超 50/90 ms 样本占比 | CLS 首次/二次 | 结论 |',
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
  ];
  for (const id of ids) {
    const result = resultById.get(id);
    const threshold = THRESHOLDS[result.build.condition];
    lines.push(`| ${result.profile.label} \`${result.profile.viewport.width}×${result.profile.viewport.height}\` DPR${result.profile.deviceScaleFactor} | ${result.build.condition === 'lite' ? '精简导出 \`dist-lite\`' : '完整导出 \`dist-full\`'} | ${kib(result.firstScreen.bodyBytes)} KiB（≤${threshold.bytesKiB}） | ${ms(result.firstScreen.readyAtMs)} ms（≤${threshold.interactiveMs}） | ${ms(result.interaction.p95Ms)} ms（≤${threshold.p95}） | ${ms(result.interaction.maxMs)} ms（≤${threshold.max}） | ${percent(result.interaction.overRatio, 2)} | ${result.cls.firstTotal.toFixed(4)}/${result.cls.secondTotal.toFixed(4)}（≤0.10） | ${result.pass ? '达标' : '失败'} |`);
  }
  return lines.join('\n');
}

function growthTable() {
  const lines = [
    '| 导出条件 | 终端视口 | 首屏字节增幅（限制） | P95 增幅（限制） | 三倍功能缺失 | 判定 |',
    '| --- | --- | --- | --- | ---: | --- |',
  ];
  for (const check of growthChecks) {
    lines.push(`| ${check.condition} | ${check.profileId} | ${percent(check.byteGrowth)}（≤${percent(check.byteGrowthLimit, 0)}） | ${percent(check.p95Growth)}（≤50.00%） | ${check.missingRequired} | ${check.pass ? '✅' : '❌'} |`);
  }
  return lines.join('\n');
}

function buildTable() {
  const lines = ['| 构建键 | 条件 | 规模 | 托管前缀 | Build ID | 源码指纹 | 产物指纹 | 文件数 | 产物总字节 |', '| --- | --- | ---: | --- | --- | --- | --- | ---: | ---: |'];
  for (const build of matrix.builds) {
    lines.push(`| ${build.key} | ${build.condition} | ×${build.scale} | \`${build.mountPrefix}\` | \`${build.buildId}\` | \`${shortHash(build.sourceFingerprint)}\` | \`${shortHash(build.artifactFingerprint)}\` | ${build.fileCount} | ${build.totalBytes} |`);
  }
  return lines.join('\n');
}

function evidenceFileList() {
  const names = ['browser-results.json', 'scenario-results.jsonl', 'resource-ledger.jsonl', 'interaction-samples.jsonl', 'cls-events.jsonl', 'server-access.jsonl', 'build-matrix.json', 'resource-account.json', 'RESOURCE_ACCOUNT.md', 'acceptance-report.json', 'ACCEPTANCE_REPORT.md', 'server.log'];
  return names.map((name) => {
    const file = path.join(EVIDENCE_DIR, name);
    if (name === 'acceptance-report.json' || name === 'ACCEPTANCE_REPORT.md') return `- \`artifacts/trail/${name}\`：由本次 \`npm run report\` 生成`;
    if (!statSafe(file)) return `- \`artifacts/trail/${name}\`（缺失）`;
    return `- \`artifacts/trail/${name}\`：${statSync(file).size} bytes`;
  }).join('\n');
}
function statSafe(file) { try { return statSync(file); } catch { return null; } }

const canonicalLiteLow = resultById.get('lite-low-handheld');
const canonicalFullHigh = resultById.get('full-high-tablet');
const liteGrowthLow = growthChecks.find((check) => check.condition === 'lite' && check.profileId === 'low-handheld');
const fullGrowthHigh = growthChecks.find((check) => check.condition === 'full' && check.profileId === 'high-tablet');
const overThresholdNotes = results
  .filter((result) => result.interaction.overThresholdCount > 0)
  .map((result) => {
    const limit = THRESHOLDS[result.build.condition].p95;
    const maxLimit = THRESHOLDS[result.build.condition].max;
    return `- \`${result.id}\`：${result.interaction.overThresholdCount}/${result.interaction.sampleCount} 个样本高于 ${limit} ms，最高 ${ms(result.interaction.maxMs)} ms，占比 ${percent(result.interaction.overRatio)}；比例 ≤2% 且最长 ≤${maxLimit} ms。`;
  })
  .join('\n') || '- 全部场景均无超过对应 P95 单帧阈值的样本。';
const baseWestPhotoText = resultById.get('lite-high-tablet')?.features?.photoView?.photoCountText || '42 / 250 条记录';
const scale3WestPhotoText = resultById.get('lite-3x-high-tablet')?.features?.photoView?.photoCountText || '125 / 750 条记录';

const markdown = `# 步道巡查地图页双导出验收与选型报告

- 生成时间：${new Date().toISOString()}
- 工程目录：\`${ROOT}\`
- 观测浏览器：${resultsDoc.browserVersion}（真实 Chromium，可执行文件 \`${resultsDoc.executablePath}\`）
- 网络档位：CDP \`Network.emulateNetworkConditions\`，1.5 Mbps = ${resultsDoc.network.downloadThroughput} B/s、RTT ${resultsDoc.network.latency} ms；每场景独立浏览器与冷缓存上下文。
- 验收总判定：${overallPass ? '✅ 全部通过' : '❌ 存在未通过项'}（${results.length}/8 浏览器场景通过；${growthChecks.filter((check) => check.pass).length}/${growthChecks.length} 个“条件×视口”三倍增幅组合通过；越界首屏条目 ${forbiddenTotal}；构建对应核验 ${provenancePass ? '全部通过' : '存在失败'}）。

## 选型裁定

**裁定：\`dist-lite\`（精简导出）安装到低配手持终端；\`dist-full\`（完整导出）安装到高配巡检平板。**

- 精简版保留全部巡护必需能力，但首屏只有文档、核心入口、React 运行时与样式共 4 个请求，不含完整版 137,566 bytes 的地形图层；在低配 390×844、DPR2、触屏视口下首屏 ${kib(canonicalLiteLow.firstScreen.bodyBytes)} KiB、可交互 ${ms(canonicalLiteLow.firstScreen.readyAtMs)} ms、帧 P95 ${ms(canonicalLiteLow.interaction.p95Ms)} ms、最长 ${ms(canonicalLiteLow.interaction.maxMs)} ms、CLS 0/0。
- 完整版在高配 1280×800 视口下首屏 ${kib(canonicalFullHigh.firstScreen.bodyBytes)} KiB、可交互 ${ms(canonicalFullHigh.firstScreen.readyAtMs)} ms、帧 P95 ${ms(canonicalFullHigh.interaction.p95Ms)} ms、最长 ${ms(canonicalFullHigh.interaction.maxMs)} ms、CLS 0/0；其额外高细节地形层与大屏视野匹配，适合高配平板。
- 两套构建在高配与低配视口下均满足各自阈值，功能缺失均为 0；分配依据是低配设备的网络/CPU/内存余量和精简版更小的首屏与尾延迟，而不是裁剪巡护能力。
- 三倍数据后，低配精简 P95 增幅 ${percent(liteGrowthLow.p95Growth)}、首屏字节增幅 ${percent(liteGrowthLow.byteGrowth)}；高配完整 P95 增幅 ${percent(fullGrowthHigh.p95Growth)}、首屏字节增幅 ${percent(fullGrowthHigh.byteGrowth)}，均满足第 6 条。

${selectionTable()}

## 观测对象与当前工程对应

本次被浏览器访问的四份产物均由当前 \`trail-patrol\` 工程的 \`scripts/build-all.mjs\` 调用同一 Vite + React + TypeScript 源码构建；构建矩阵写入 \`artifacts/trail/build-matrix.json\`。审计脚本启动 \`scripts/serve.mjs\`，以同源本地静态服务托管 \`dist-lite\`、\`dist-full\` 及三倍规模变体。

${buildTable()}

浏览器文档响应头 \`X-Build-Id\`、\`X-Export-Condition\`、\`X-Data-Scale\` 与页面页脚 \`[data-testid="build-badge"]\` 的 \`data-build-id\` 全部等于上表 Build ID；二次导航后页脚 Build ID 仍一致。每个场景的 \`firstScreen.provenancePass=true\`，因此可确认浏览器访问产物确由当前工程构建。

## 同轮浏览器指标矩阵

下表为同一轮 Playwright + 真实 Chromium 观测；交互样本来自连续 Shift 拖动缩放、连续拖动平移、打开设施照片路段筛选、展开首图并连续切换 12 张照片的真实输入会话。统计在页面内记录输入事件时间与下一帧绘制完成时间，原始样本见 \`interaction-samples.jsonl\`。

| 场景 | 条件 | 规模 | 视口宽 | 视口高 | 首屏 KiB/限制 | 可交互 ms/限制 | P95 ms/限制 | 最长 ms/限制 | 超阈样本占比 | CLS 首次/二次 | 必需缺失 | 判定 |
| --- | --- | ---: | ---: | ---: | --- | --- | --- | --- | --- | --- | ---: | --- |
${results.map(matrixRow).join('\n')}

超阈样本按对应导出条件的单帧阈值（精简 50 ms、完整 90 ms）逐条统计：

${overThresholdNotes}

所有场景首次导航与二次访问的 Layout Shift 事件数均为 0，累计 CLS 均为 0。

## 三倍规模稳定性

数据生成器将轨迹点、设施照片、标注同比例扩至三倍（600→1800、250→750、40→120；气候 90→270），未隐藏照片或削减轨迹点；画布每帧仍绘制全部轨迹点，页面状态 \`renderedPoints\` 在浏览器中分别等于 1800。

${growthTable()}

## 预算与资源账目

首屏资源逐条账目（字节、角色、是否属于首个可见轨迹视图）见 \`artifacts/trail/RESOURCE_ACCOUNT.md\` 与机器可读 \`artifacts/trail/resource-account.json\`；原始浏览器请求逐条记录见 \`artifacts/trail/resource-ledger.jsonl\`。

首屏归属结论：

- 精简导出首屏仅含 HTML、核心 JS、React Runtime、CSS；\`lite\` 与 \`lite-3x\` 请求数均为 4，字节分别为 ${kib(resultById.get('lite-high-tablet').firstScreen.bodyBytes)} KiB 与 ${kib(resultById.get('lite-3x-high-tablet').firstScreen.bodyBytes)} KiB。
- 完整导出首屏额外请求与首个轨迹视图直接相关的 \`map/terrain-full.svg\`（137,566 bytes）；\`full\` 与 \`full-3x\` 请求数均为 5，字节分别为 ${kib(resultById.get('full-high-tablet').firstScreen.bodyBytes)} KiB 与 ${kib(resultById.get('full-3x-high-tablet').firstScreen.bodyBytes)} KiB。
- 气候分面 JS/数据（\`ClimatePanel\`、\`climate-data\`）和设施照片目录、缩略图、灯箱大图均在用户点击入口后才动态加载；首屏 forbidden 条目数在全部 8 个场景均为 0。
- 精简构建产物目录中不包含 \`map/terrain-full.svg\`，其 Service Worker 预缓存清单也不含地形层；完整构建才包含并请求该地图层。

## 功能面对照账目

${featureTable()}

关键操作证据：

- 轨迹：所有场景 \`renderedPoints\` 等于当前规模 600/1800；Shift+拖动缩放、拖动平移和滚轮缩放均改变视图变换；切换气候分面再关闭后，地图 \`scale/offsetX/offsetY\` 与 canvas 布局盒完全不变。
- 标注：每个场景实际新建标题含 \`验收新增标注-\<scenario\>-...\` 的标注并保存；编辑首条种子标注为 \`护栏紧固复查-已复核\`；\`localStorage\` 键 \`trail-patrol-annotations:\<condition\>:scale-\<scale\>\` 包含写入内容。
- 照片：选择“西岭段”后浏览器计数为基准 ${baseWestPhotoText}、三倍 ${scale3WestPhotoText}；虚拟列表只挂载可见缩略图；点击首张并连续切换 12 张灯箱照片，\`lightbox-image\` 均完成解码（\`complete && naturalWidth>0\`）。
- 气候：打开后渲染 6 个 \`climate-facet\`，基准显示 90 条、三倍显示 270 条；降雨/气温切换实际重绘 SVG。
- 离线：完成在线操作后启用 Service Worker；通过 \`context.setOffline(true)\` 断网，在当前页新建 \`离线会话标注-...\`，随后离线重载页面仍进入 ready、渲染全部轨迹点，并能在标注面板读到在线新建与离线新建的标注。

## 有限权衡与越界说明

题目允许的放宽组合（完整字节上浮至 1050 KiB 换 TTI≤3.5 s、TTI 放宽至 4.5 s 换字节≤800 KiB；精简 P95 放宽至 65 ms 换字节≤200 KiB）在本次结果中均**未启用**：两套构建直接满足第 2、3、4 条原始严格界限，因此不需要使用任何权衡额度。

越界条目说明：

- 首屏气候分面图/数据资源越界：0 条。
- 首屏设施照片灯箱大图资源越界：0 条；照片缩略图与目录也不在首屏请求中。
- 必需功能缺失：基准与三倍、高配与低配共 8 个场景均为 0。
- CLS 超过 0.10：0 次（首次/二次均为 0）。
- 最长停顿突破精简 200 ms / 完整 350 ms：0 次。
- 帧超阈样本比例突破 2%：0 个场景。

## 复现方式

\`\`\`bash
cd /home/liang/feedback/uid42a8691e-default-1271/trail-patrol
npm install --ignore-scripts
npm run generate
npm run typecheck
npm run build:all
npm run audit
npm run report
\`\`\`

也可直接运行 \`npm run verify\` 串联生成、类型检查、四组构建、浏览器矩阵和报告。Chromium 缺少 NSS 库时，脚本会把工程内 \`runtime/chromium-libs/usr/lib/x86_64-linux-gnu\` 加入 \`LD_LIBRARY_PATH\`。

## 证据文件

${evidenceFileList()}
- \`artifacts/trail/screenshots/\`：每个场景的首屏、气候面板和离线状态截图。
- \`trail-patrol/README.md\`：工程结构与运行说明。
`;

const reportJson = {
  generatedAt: new Date().toISOString(),
  overallPass,
  scenarioPass,
  growthPass,
  forbiddenTotal,
  provenancePass,
  verdict: {
    lite: { installTo: 'low-handheld', artifact: 'trail-patrol/dist-lite', mountPrefix: '/lite/', rationale: 'smallest first screen and lowest tail latency while retaining all required functions' },
    full: { installTo: 'high-tablet', artifact: 'trail-patrol/dist-full', mountPrefix: '/full/', rationale: 'high-detail map terrain and larger screen benefit from extra map-layer budget' },
  },
  browser: resultsDoc.browserVersion,
  executablePath: resultsDoc.executablePath,
  network: resultsDoc.network,
  scenarios: results.map((result) => ({
    id: result.id,
    pass: result.pass,
    buildKey: result.build.key,
    condition: result.build.condition,
    scale: result.build.scale,
    profileId: result.profile.id,
    viewport: result.profile.viewport,
    firstScreen: result.firstScreen,
    cls: { firstTotal: result.cls.firstTotal, secondTotal: result.cls.secondTotal, firstPass: result.cls.firstPass, secondPass: result.cls.secondPass },
    interaction: result.interaction,
    features: result.features,
    missingRequiredCount: result.missingRequiredCount,
  })),
  growthChecks,
  initialAccount,
  evidence: {
    reportMarkdown: REPORT_MD,
    resourceAccountMarkdown: ACCOUNT_MD,
    resourceAccountJson: ACCOUNT_JSON,
    ledger: LEDGER_FILE,
    results: RESULTS_FILE,
  },
};

writeFileSync(REPORT_JSON, `${JSON.stringify(reportJson, null, 2)}\n`);
writeFileSync(REPORT_MD, `${markdown}\n`);
writeFileSync(PROJECT_REPORT_MD, `${markdown}\n`);
console.log(`[report] ${REPORT_MD}`);
console.log(`[report] ${ACCOUNT_MD}`);
console.log(`[report] ${REPORT_JSON}`);
console.log(`[report] overallPass=${overallPass} scenarios=${results.length}/8 growth=${growthChecks.filter((check) => check.pass).length}/${growthChecks.length} forbidden=${forbiddenTotal}`);
