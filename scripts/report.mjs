import { promises as fs } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ARTIFACT_DIR = path.join(ROOT, "artifacts", "verification");
const RESULTS_PATH = path.join(ARTIFACT_DIR, "audit-results.json");
const RECORDS_PATH = path.join(ARTIFACT_DIR, "resource-records.jsonl");
const VERDICT_PATH = path.join(ARTIFACT_DIR, "release-verdict.json");
const REPORT_PATH = path.join(ARTIFACT_DIR, "release-report.md");
const CSV_PATH = path.join(ARTIFACT_DIR, "resource-records.csv");

function csvCell(value) {
  if (value === null || value === undefined) return "";
  const text = typeof value === "object" ? JSON.stringify(value) : String(value);
  return /[",\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

function mdCell(value, maxLength = 260) {
  if (value === null || value === undefined) return "";
  let text = typeof value === "string" ? value : JSON.stringify(value);
  text = text.replace(/\s+/g, " ").trim();
  if (text.length > maxLength) text = `${text.slice(0, maxLength)}…`;
  return text.replaceAll("|", "\\|");
}

function pct(value) {
  return value === null || value === undefined ? "—" : `${(Number(value) * 100).toFixed(2)}%`;
}

function bytes(value) {
  return value === null || value === undefined ? "—" : `${Number(value)} B`;
}

function checkRow(check) {
  return `| ${check.id} | ${check.requirement} | ${check.passed ? "PASS" : "FAIL"} | ${mdCell(check.actual, 360)} | ${mdCell(check.limit, 160)} |`;
}

function canonicalRecordRows(result) {
  const rows = [];
  for (const [phaseKey, visit] of Object.entries(result.canonical ?? {})) {
    if (!visit) continue;
    for (const record of visit.records) {
      rows.push({ phaseKey, activeRelease: visit.activeRelease, ...record });
    }
  }
  return rows;
}

function markdownTable(headers, rows) {
  return [
    `| ${headers.join(" | ")} |`,
    `| ${headers.map(() => "---").join(" | ")} |`,
    ...rows.map((row) => `| ${row.map((cell) => mdCell(cell, 500)).join(" | ")} |`),
  ].join("\n");
}

async function writeCsv(records) {
  const columns = [
    "recordId", "workflow", "sequenceId", "phase", "visitStartedAtIso", "activeRelease",
    "sessionIndex", "stepIndex", "resourceId", "businessId", "resourceGroup", "resourceVersion",
    "contentVersion", "critical", "url", "behavior", "validationOutcome", "status",
    "downloadedBodyBytes", "cdpEncodedDataLength", "transferSize", "encodedBodySize",
    "occurredAtMs", "responseEndMs", "absoluteOccurredAt", "initiatorType", "resourceType",
  ];
  const lines = [columns.join(",")];
  for (const record of records) {
    lines.push(columns.map((column) => csvCell(record[column])).join(","));
  }
  await fs.writeFile(CSV_PATH, lines.join("\n") + "\n");
}

function buildMarkdown(result, records) {
  const evaluation = result.evaluation;
  const metrics = evaluation.metrics;
  const diff = result.build.versionDiff;
  const correspondence = result.correspondence;
  const decisionLabel = evaluation.decision === "GO" ? "可以发布（GO）" : "不予发布（NO_GO）";
  const lines = [];

  lines.push("# 地质剖面读图页面 · 发布核验报告");
  lines.push("");
  lines.push(`- 裁定：**${decisionLabel}**`);
  lines.push(`- 检查通过：${evaluation.passedChecks}/${evaluation.totalChecks}`);
  lines.push(`- 观测开始：${result.startedAtIso}`);
  lines.push(`- 审计轮次耗时：${(result.durationMs / 1000).toFixed(2)} s（上限 600 s）`);
  lines.push(`- Chromium：${result.environment.browserVersion}，峰值进程树内存 ${result.memory.peakRssMiB} MiB（上限 1024 MiB）`);
  lines.push(`- 网络模拟：1 Mbps 下行、200 ms 时延；视口 1440×900；重复会话 ${result.config.repeatSessions} 组，每组 1 次冷启动 + ${result.config.warmRepeats} 次二次访问`);
  lines.push(`- 逐资源台账：\`artifacts/verification/resource-records.csv\` 与 \`resource-records.jsonl\`（${records.length} 条，归档 ${(result.recordArchiveBytes / 1024).toFixed(1)} KiB，无响应体全文）`);
  lines.push("");

  lines.push("## 关键实测");
  lines.push("");
  lines.push(markdownTable(
    ["指标", "实测", "门槛"],
    [
      ["业务资源清单总量", bytes(metrics.businessInventoryBytes), "剖面瓦片 + 图例 + 标注"],
      ["二次访问条件验证完整下载", `${bytes(metrics.warmConditionalFullBytes)}（${pct(metrics.warmConditionalRatio)}）`, "≤ 20% 清单总量"],
      ["更新首次访问旧资源陈旧命中", String(metrics.staleHitsUpdate), "0"],
      ["更新首次访问旧 URL 请求", String(metrics.oldVersionRequestsUpdate), "0"],
      ["更新关键资源最大可用时刻", `${metrics.criticalReadyMs ?? "—"} ms`, "≤ 1200 ms"],
      ["重复访问直接缓存命中率", pct(metrics.repeatOverallDirectHitRate), "≥ 70%"],
      ["含条件验证的可复用率", pct(metrics.repeatReusableRate), "参考指标"],
      ["会话完整下载字节 max/median", String(metrics.sessionByteRatio ?? "—"), "≤ 1.3"],
      ["冷启动 CLS", String(metrics.clsCold), "≤ 0.05"],
      ["二次访问 CLS", String(metrics.clsWarm), "≤ 0.05"],
      ["浏览器峰值内存", `${metrics.peakMemoryMiB} MiB`, "≤ 1024 MiB"],
    ],
  ));
  lines.push("");

  lines.push("## 门槛检查");
  lines.push("");
  lines.push("| 检查 | 要求 | 结果 | 实测摘要 | 界限 |");
  lines.push("| --- | --- | --- | --- | --- |");
  for (const check of evaluation.checks) lines.push(checkRow(check));
  lines.push("");

  if (evaluation.blockingFailures.length) {
    lines.push("## 阻断项");
    lines.push("");
    for (const failure of evaluation.blockingFailures) {
      lines.push(`- **${failure.id}**：${failure.requirement}`);
    }
    lines.push("");
  }

  lines.push("## 构建与观测对象对应");
  lines.push("");
  lines.push(`- 一一对应结论：**${correspondence.oneToOne ? "通过" : "失败"}**`);
  lines.push(`- 构建来源摘要：\`${result.build.provenance.sourceDigest.slice(0, 24)}\`，Git \`${result.build.provenance.gitSha}\``);
  for (const [version, info] of Object.entries(correspondence.buildManifests)) {
    lines.push(`- ${version}: \`${info.buildId}\`，${info.resourceCount} 个清单资源，清单 \`${info.manifestPath}\``);
  }
  lines.push(`- 磁盘文件哈希核验：${correspondence.diskVerification.checkedCount} 个资源，不匹配 ${correspondence.diskVerification.mismatches.length} 个。`);
  lines.push(`- 响应哈希不匹配：${correspondence.hashMismatches.length}；缺失请求：${JSON.stringify(correspondence.missingByPhase)}；越界请求：${JSON.stringify(correspondence.unmatchedByPhase)}。`);
  lines.push("- 审计服务器直接以 `dist/active` 符号链接为根；规范序列先指向 `releases/1.0.0`，二次访问后原子切换到 `releases/1.1.0`，没有用预置静态文件替代浏览器观测对象。");
  lines.push("");

  lines.push("## 更新前后版本对照");
  lines.push("");
  lines.push(`- ${diff.fromRelease} -> ${diff.toRelease}；变更业务资源 ${diff.changedCount} 个，复用业务资源 ${diff.reusedCount} 个。`);
  const immutableConflictCount =
    diff.versionIdentifierPolicy.immutableSameUrlDifferentContentCount ??
    diff.versionIdentifierPolicy.sameUrlDifferentContentCount ??
    0;
  const stableSameUrl = diff.versionIdentifierPolicy.stableRevalidatedSameUrl ?? [];
  lines.push(
    `- 版本标识策略：${diff.versionIdentifierPolicy.conflictConclusion}；不可变资源同 URL 不同内容数量 ${immutableConflictCount}；稳定重验证同 URL 资源：${stableSameUrl.length ? stableSameUrl.join(", ") : "无"}。`,
  );
  lines.push("");
  const mappingRows = diff.mappings.map((mapping) => [
    mapping.businessId,
    mapping.changed ? "变更" : "复用",
    `${mapping.old.version}/${mapping.old.contentVersion}`,
    mapping.old.url,
    `${mapping.new.version}/${mapping.new.contentVersion}`,
    mapping.new.url,
    (mapping.determinableDifferences ?? []).join("；"),
  ]);
  lines.push(markdownTable(
    ["资源标识", "关系", "旧版本", "旧 URL", "新版本", "新 URL", "可判定差异"],
    mappingRows,
  ));
  lines.push("");

  lines.push("## 规范序列逐资源结论");
  lines.push("");
  lines.push("完整字段见 CSV/JSONL；下表列出规范冷启动、二次访问和更新首次访问的每条请求。");
  lines.push("");
  const canonicalRows = canonicalRecordRows(result).map((row) => [
    row.phaseKey,
    row.activeRelease,
    row.resourceId ?? new URL(row.url).pathname,
    row.resourceVersion ?? row.responseHeaders?.["x-release-version"] ?? "",
    row.behavior,
    row.status ?? "",
    row.downloadedBodyBytes,
    row.occurredAtMs ?? "",
    new URL(row.url).pathname,
  ]);
  lines.push(markdownTable(
    ["序列阶段", "版本", "资源标识", "所在版本", "行为", "状态", "完整下载字节", "发生时刻 ms", "路径"],
    canonicalRows,
  ));
  lines.push("");

  lines.push("## 访问顺序翻转裁定");
  lines.push("");
  lines.push(evaluation.flipAnalysis.adjudication);
  lines.push("");
  lines.push(markdownTable(
    ["顺序", "说明", "请求数", "命中", "条件验证", "完整下载", "旧 URL 请求", "陈旧命中", "关键可用 ms"],
    evaluation.flipAnalysis.orderSummaries.map((item) => [
      item.id,
      item.description ?? "",
      item.recordCount ?? "—",
      item.counts?.cache_hit ?? "—",
      item.counts?.conditional_revalidation ?? "—",
      item.counts?.full_download ?? "—",
      item.oldVersionRequests ?? "—",
      item.staleHits ?? "—",
      item.criticalReadyMs ?? "—",
    ]),
  ));
  lines.push("");
  lines.push(
    `> 注：顺序矩阵用于核验不同访问顺序下的缓存分类与版本引用是否翻转；第 2 条 1.2 s 关键可用闸门以规范 canonical 更新首次访问为准（本归档轮 ${metrics.criticalReadyMs} ms）。顺序矩阵中的关键耗时仅作同序诊断，不替代 canonical 闸门。`,
  );
  lines.push("");
  if (evaluation.flipAnalysis.flipFindings.length) {
    lines.push("### 翻转定位");
    for (const finding of evaluation.flipAnalysis.flipFindings) {
      lines.push(`- ${finding.orderId} / ${finding.resource}: ${finding.cause}；期望 ${finding.expectedBehavior}，实测 ${finding.observedBehavior}。`);
    }
    lines.push("");
  }

  lines.push("## 版本标识冲突演练");
  lines.push("");
  const drill = result.flipDrill ?? {};
  lines.push(`- 演练检测成功：**${drill.detectorWorks ? "是" : "否"}**；注入冲突被识别：${drill.injectedConflictDetected ? "是" : "否"}；条件验证对照通过：${drill.correctControlPassed ? "是" : "否"}。`);
  for (const finding of drill.findings ?? []) {
    lines.push(`- \`${finding.resource}\`：顺序 \`${finding.accessOrder}\`；首次 ${finding.beforeBehavior}，切换后 ${finding.afterBehavior}；翻转=${finding.flipDetected ? "是" : "否"}；原因=${finding.cause ?? "无"}。${finding.adjudication}`);
  }
  lines.push("");

  lines.push("## 复核方式");
  lines.push("");
  lines.push("```bash");
  lines.push("npm run verify");
  lines.push("# 或分步：npm run build && npm run audit && npm run report");
  lines.push("npm run serve -- --root dist/active --port 4173");
  lines.push("```");
  lines.push("");
  lines.push("证据文件：`audit-results.json`、`resource-records.jsonl`、`resource-records.csv`、`memory-samples.json`、`screenshots/`。");
  lines.push("");
  return lines.join("\n");
}

async function main() {
  const result = JSON.parse(await fs.readFile(RESULTS_PATH, "utf8"));
  const records = (await fs.readFile(RECORDS_PATH, "utf8")).trim().split("\n").filter(Boolean).map((line) => JSON.parse(line));
  await writeCsv(records);
  const verdict = {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    decision: result.evaluation.decision,
    passedChecks: result.evaluation.passedChecks,
    totalChecks: result.evaluation.totalChecks,
    blockingFailures: result.evaluation.blockingFailures,
    metrics: result.evaluation.metrics,
    checks: result.evaluation.checks,
    flipAnalysis: result.evaluation.flipAnalysis,
    auditResult: "artifacts/verification/audit-results.json",
    recordCsv: "artifacts/verification/resource-records.csv",
    recordJsonl: "artifacts/verification/resource-records.jsonl",
    report: "artifacts/verification/release-report.md",
  };
  await fs.writeFile(VERDICT_PATH, JSON.stringify(verdict, null, 2) + "\n");
  const markdown = buildMarkdown(result, records);
  await fs.writeFile(REPORT_PATH, markdown);
  console.log(`[report] ${result.evaluation.decision} ${result.evaluation.passedChecks}/${result.evaluation.totalChecks}`);
  console.log(`[report] wrote ${path.relative(ROOT, VERDICT_PATH)}`);
  console.log(`[report] wrote ${path.relative(ROOT, REPORT_PATH)}`);
  console.log(`[report] wrote ${path.relative(ROOT, CSV_PATH)} (${records.length} rows)`);
  if (result.evaluation.decision !== "GO") process.exitCode = 2;
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
