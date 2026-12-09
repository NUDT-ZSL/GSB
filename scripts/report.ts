import { readFile, writeFile, mkdir, copyFile } from "node:fs/promises";
import path from "node:path";
import { projectRoot, acceptanceDir } from "./audit-utils";

interface ScenarioResultLike {
  scenarioId: string;
  profileId: string;
  tier: number;
  repeatIndex: number;
  pass: boolean;
  failures: string[];
  firstReadableMaxMs: number;
  firstReadableP95Ms: number;
  duplicateRequestRatio: number;
  duplicateByteRatio: number;
  forbiddenFirstScreenCount: number;
  interactionStats: Record<string, { count: number; p95Ms: number; maxMs: number; passP95: boolean; passMax: boolean }>;
  functionalPass: boolean;
  chartReadyTabCount: number;
  tabCount: number;
  tabMetrics: Array<{
    tabId: string;
    role: string;
    firstReadableMs: number | null;
    readinessPass: boolean;
    contentMatches: boolean;
    batchId: string | null;
    itemCount: number;
    dockCount: number;
    firstScreenBytes: number;
    afterFirstScreenBytes: number;
    missing: string[];
    consoleErrors: string[];
    pageErrors: string[];
  }>;
  sharedAttribution: Array<{
    resourceRole: string;
    pathname: string;
    requestCount: number;
    sourceTabs: string[];
    totalBytes: number;
    duplicateRequestRatio: number;
    entries: Array<{ tabId: string; role: string; startTime: number; bytes: number }>;
  }>;
  memory?: {
    peakRssMiB: number;
    peakPass: boolean;
    growthAfterThirdMiB: number;
    lateSlopeMiBPerRound: number;
    convergencePass: boolean;
    rounds: Array<{ round: number; peakRssMiB: number; afterCloseRssMiB: number; samples: number }>;
  };
}

interface ResultsLike {
  generatedAt: string;
  verdict: string;
  overallPass: boolean;
  conclusion: string;
  config: {
    thresholds: Record<string, number>;
    profiles: Array<{ id: string; label: string; bandwidthMbps: number; rttMs: number; deviceScaleFactor: number; viewport: { width: number; height: number } }>;
    concurrencyTiers: number[];
    memoryRounds: number;
    repeatRuns: number;
  };
  buildAttestation: {
    passed: boolean;
    buildId: string;
    sourceFingerprint: string;
    artifactFingerprint: string;
    servedBaseUrl: string;
    servedBuildIdHeader: string;
    generatedBuildId: string;
    artifactFileCount: number;
    verifiedFileCount: number;
    hostingMapping: Record<string, string>;
  };
  browser?: {
    engine: string;
    version: string;
    headless: boolean;
    launchArgs: string[];
    chromiumLibraryPath: string | null;
    cdpBrowserPid: number | null;
    memoryMeasurement: string;
    processModelNote: string;
  };
  matrix: ScenarioResultLike[];
  repeatability: {
    pass: boolean;
    spreads: Record<string, number>;
    tolerances: Record<string, number>;
    runs: Array<{ repeatIndex: number; firstReadableMaxMs: number; duplicateRequestRatio: number; interactionP95Ms: number; interactionMaxMs: number; memoryPeakMiB: number; scenarioPass: boolean; memoryConvergencePass: boolean }>;
  };
}

function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function mib(value: number): string {
  return `${value.toFixed(1)} MiB`;
}

function ms(value: number): string {
  return `${value.toFixed(1)} ms`;
}

function bytes(value: number): string {
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(2)} MB`;
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${value} B`;
}

function profileLabel(results: ResultsLike, profileId: string): string {
  return results.config.profiles.find((profile) => profile.id === profileId)?.label ?? profileId;
}

function renderMarkdown(results: ResultsLike): string {
  const lines: string[] = [];
  lines.push("# 分拨中心多标签前端推送验收报告");
  lines.push("");
  lines.push(`- 生成时间：${results.generatedAt}`);
  lines.push(`- 推送裁定：**${results.verdict}**`);
  lines.push(`- 同轮总判定：${results.overallPass ? "✅ 通过" : "❌ 未通过"}`);
  lines.push(`- 结论：${results.conclusion}`);
  lines.push("");
  lines.push("## 构建与托管对应");
  lines.push("");
  lines.push(`- 构建标识：\`${results.buildAttestation.buildId}\``);
  lines.push(`- 源码指纹：\`${results.buildAttestation.sourceFingerprint}\``);
  lines.push(`- 产物指纹：\`${results.buildAttestation.artifactFingerprint}\``);
  lines.push(`- 构建文件核对：${results.buildAttestation.verifiedFileCount}/${results.buildAttestation.artifactFileCount} 个产物哈希一致`);
  lines.push(`- 实际托管来源：\`${results.buildAttestation.servedBaseUrl}/\`（响应头 \`X-Build-Id: ${results.buildAttestation.servedBuildIdHeader}\`）`);
  lines.push(`- 页面页脚构建标识：\`${results.buildAttestation.generatedBuildId}\``);
  if (results.browser) {
    lines.push(`- 真实浏览器：${results.browser.engine} ${results.browser.version}（headless，CDP browser PID \`${results.browser.cdpBrowserPid}\`）`);
    lines.push(`- 浏览器启动参数：\`${results.browser.launchArgs.join(" ")}\``);
    lines.push(`- 内存口径：${results.browser.memoryMeasurement}`);
    lines.push(`- 进程模型说明：${results.browser.processModelNote}`);
  }
  lines.push("");
  lines.push("## 观测档位");
  lines.push("");
  lines.push("| 档位 | 带宽 | RTT | DPR | 视口 | 并发 |");
  lines.push("| --- | --- | --- | --- | --- | --- |");
  for (const profile of results.config.profiles) {
    lines.push(`| ${profile.label} | ${profile.bandwidthMbps} Mbps | ${profile.rttMs} ms | ${profile.deviceScaleFactor} | ${profile.viewport.width}×${profile.viewport.height} | ${results.config.concurrencyTiers.join("/")} 页 |`);
  }
  lines.push("");
  lines.push("## 同轮指标矩阵");
  lines.push("");
  lines.push("| 档位/并发 | 首屏最大 | 重复请求比 | 重复字节比 | 核心交互 P95/最大 | 功能 | 图表 | 内存峰值 | 裁定 |");
  lines.push("| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |");
  for (const scenario of results.matrix) {
    const core = scenario.interactionStats["core-interaction"];
    const dashboardCount = scenario.tabMetrics.filter((tab) => tab.role === "dashboard").length;
    lines.push(
      `| ${profileLabel(results, scenario.profileId)} / ${scenario.tier}页 | ${ms(scenario.firstReadableMaxMs)} | ${(scenario.duplicateRequestRatio * 100).toFixed(2)}% | ${(scenario.duplicateByteRatio * 100).toFixed(2)}% | ${ms(core.p95Ms)} / ${ms(core.maxMs)} | ${scenario.functionalPass ? "一致" : "失效"} | ${scenario.chartReadyTabCount}/${dashboardCount} | ${scenario.memory ? mib(scenario.memory.peakRssMiB) : "—"} | ${scenario.pass ? "✅" : "❌"} |`
    );
  }
  lines.push("");
  lines.push("阈值：首屏可读 ≤ 2500 ms；共享重复比例 ≤ 5%；切换/轨迹 P95 ≤ 800 ms 且最大 ≤ 2000 ms；浏览器进程峰值 ≤ 900 MiB。");
  lines.push("");
  lines.push("## 多轮复现");
  lines.push("");
  lines.push(`复现稳定性判定：${results.repeatability.pass ? "✅ 一致" : "❌ 波动超限"}`);
  lines.push("");
  lines.push("| 重复轮 | 首屏最大 | 重复比 | 交互 P95 | 交互最大 | 内存峰值 | 场景通过 | 内存收敛 |");
  lines.push("| ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |");
  for (const run of results.repeatability.runs) {
    lines.push(`| ${run.repeatIndex + 1} | ${ms(run.firstReadableMaxMs)} | ${(run.duplicateRequestRatio * 100).toFixed(2)}% | ${ms(run.interactionP95Ms)} | ${ms(run.interactionMaxMs)} | ${mib(run.memoryPeakMiB)} | ${run.scenarioPass ? "✅" : "❌"} | ${run.memoryConvergencePass ? "✅" : "❌"} |`);
  }
  lines.push("");
  lines.push(`波动范围：首屏 ${ms(results.repeatability.spreads.firstReadableMaxMs)}（容许 ${ms(results.repeatability.tolerances.firstReadableMaxMs)}）；交互 P95 ${ms(results.repeatability.spreads.interactionP95Ms)}（容许 ${ms(results.repeatability.tolerances.interactionP95Ms)}）；内存 ${mib(results.repeatability.spreads.memoryPeakMiB)}（容许 ${mib(results.repeatability.tolerances.memoryPeakMiB)}）。`);
  lines.push("");
  lines.push("## 跨标签资源归属");
  lines.push("");
  for (const scenario of results.matrix) {
    lines.push(`### ${scenario.scenarioId}`);
    lines.push("");
    for (const shared of scenario.sharedAttribution) {
      lines.push(`- \`${shared.resourceRole}\` \`${shared.pathname}\`：请求 ${shared.requestCount} 次，来源标签 ${shared.sourceTabs.join(", ")}，下载 ${bytes(shared.totalBytes)}，重复请求比例 ${(shared.duplicateRequestRatio * 100).toFixed(2)}%。`);
      for (const entry of shared.entries) {
        lines.push(`  - ${entry.tabId} / ${entry.role}：start=${entry.startTime.toFixed(1)} ms，bytes=${entry.bytes}`);
      }
    }
    lines.push("");
    lines.push("| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |");
    lines.push("| --- | --- | ---: | --- | ---: | ---: | ---: | --- |");
    for (const tab of scenario.tabMetrics) {
      lines.push(`| ${tab.tabId} | ${tab.role} | ${tab.firstReadableMs?.toFixed(1) ?? "null"} | ${tab.contentMatches ? "✅" : "❌"} | ${tab.itemCount}/${tab.dockCount} | ${bytes(tab.firstScreenBytes)} | ${bytes(tab.afterFirstScreenBytes)} | ${tab.consoleErrors.length + tab.pageErrors.length} |`);
    }
    lines.push("");
    if (scenario.memory) {
      lines.push("内存逐轮峰值：");
      lines.push("");
      lines.push("| 轮次 | 峰值 MiB | 关闭后 MiB | 采样数 |");
      lines.push("| ---: | ---: | ---: | ---: |");
      for (const round of scenario.memory.rounds) {
        lines.push(`| ${round.round} | ${round.peakRssMiB.toFixed(1)} | ${round.afterCloseRssMiB.toFixed(1)} | ${round.samples} |`);
      }
      lines.push("");
      lines.push(`收敛判定：第3→6轮增长 ${scenario.memory.growthAfterThirdMiB.toFixed(1)} MiB，后期斜率 ${scenario.memory.lateSlopeMiBPerRound.toFixed(2)} MiB/轮，${scenario.memory.convergencePass ? "已收敛" : "未收敛"}。`);
      lines.push("");
    }
    if (scenario.failures.length > 0) {
      lines.push("失败/归因：");
      for (const failure of scenario.failures) lines.push(`- ${failure}`);
      lines.push("");
    }
  }
  lines.push("## 证据文件");
  lines.push("");
  lines.push("- `artifacts/acceptance/results.json`：完整机器可读结果");
  lines.push("- `artifacts/acceptance/network-ledger.jsonl`：浏览器网络请求与资源角色记录");
  lines.push("- `artifacts/acceptance/tab-observations.jsonl`：按标签页的可读时刻、Resource Timing 字节与交互样本");
  lines.push("- `artifacts/acceptance/interactions.jsonl`：边缘到可见更新样本");
  lines.push("- `artifacts/acceptance/memory-rounds.jsonl`：六轮开闭环内存峰值");
  lines.push("- `artifacts/acceptance/server-access.jsonl`：实际托管来源访问日志");
  lines.push("- `artifacts/acceptance/build-attestation.json`：构建产物哈希与托管响应头核对");
  lines.push("- `artifacts/acceptance/screenshots/`：真实 Chromium 截图");
  lines.push("");
  return lines.join("\n");
}

function renderHtml(results: ResultsLike, markdown: string): string {
  const rows = results.matrix
    .map((scenario) => {
      const core = scenario.interactionStats["core-interaction"];
      const dashboardCount = scenario.tabMetrics.filter((tab) => tab.role === "dashboard").length;
      const status = scenario.pass ? "pass" : "fail";
      return `<tr>
        <td>${escapeHtml(profileLabel(results, scenario.profileId))}<br><code>${escapeHtml(scenario.scenarioId)}</code></td>
        <td>${scenario.tier}</td>
        <td class="num">${scenario.firstReadableMaxMs.toFixed(1)}</td>
        <td class="num">${(scenario.duplicateRequestRatio * 100).toFixed(2)}%</td>
        <td class="num">${core.p95Ms.toFixed(1)} / ${core.maxMs.toFixed(1)}</td>
        <td>${scenario.functionalPass ? "一致" : "失效"}</td>
        <td>${scenario.chartReadyTabCount}/${dashboardCount}</td>
        <td class="num">${scenario.memory ? scenario.memory.peakRssMiB.toFixed(1) : "—"}</td>
        <td><span class="badge ${status}">${scenario.pass ? "通过" : "未过"}</span></td>
      </tr>`;
    })
    .join("");
  const repeatRows = results.repeatability.runs
    .map(
      (run) => `<tr><td>${run.repeatIndex + 1}</td><td class="num">${run.firstReadableMaxMs.toFixed(1)}</td><td class="num">${(run.duplicateRequestRatio * 100).toFixed(2)}%</td><td class="num">${run.interactionP95Ms.toFixed(1)}</td><td class="num">${run.interactionMaxMs.toFixed(1)}</td><td class="num">${run.memoryPeakMiB.toFixed(1)}</td><td>${run.scenarioPass ? "✅" : "❌"}</td><td>${run.memoryConvergencePass ? "✅" : "❌"}</td></tr>`
    )
    .join("");
  const attributionSections = results.matrix
    .map((scenario) => {
      const shared = scenario.sharedAttribution
        .map(
          (item) => `<div class="resource-card">
            <div><strong>${escapeHtml(item.resourceRole)}</strong> <code>${escapeHtml(item.pathname)}</code></div>
            <div>请求 ${item.requestCount} 次 · 来源标签：${item.sourceTabs.map((tab) => `<code>${escapeHtml(tab)}</code>`).join(" ")}</div>
            <div>字节 ${bytes(item.totalBytes)} · 重复请求比例 ${(item.duplicateRequestRatio * 100).toFixed(2)}%</div>
            <details><summary>请求明细</summary><table class="mini"><thead><tr><th>标签</th><th>角色</th><th>start(ms)</th><th>bytes</th></tr></thead><tbody>${item.entries
              .map((entry) => `<tr><td>${escapeHtml(entry.tabId)}</td><td>${escapeHtml(entry.role)}</td><td>${entry.startTime.toFixed(1)}</td><td>${entry.bytes}</td></tr>`)
              .join("")}</tbody></table></details>
          </div>`
        )
        .join("");
      const tabs = scenario.tabMetrics
        .map(
          (tab) => `<tr><td><code>${escapeHtml(tab.tabId)}</code></td><td>${escapeHtml(tab.role)}</td><td class="num">${tab.firstReadableMs?.toFixed(1) ?? "null"}</td><td>${tab.contentMatches ? "✅" : "❌"}</td><td class="num">${tab.itemCount}/${tab.dockCount}</td><td class="num">${bytes(tab.firstScreenBytes)}</td><td class="num">${bytes(tab.afterFirstScreenBytes)}</td><td>${tab.consoleErrors.length + tab.pageErrors.length}</td></tr>`
        )
        .join("");
      const memory = scenario.memory
        ? `<h4>内存轮次</h4><table class="mini"><thead><tr><th>轮</th><th>峰值 MiB</th><th>关闭后 MiB</th><th>采样</th></tr></thead><tbody>${scenario.memory.rounds
            .map((round) => `<tr><td>${round.round}</td><td>${round.peakRssMiB.toFixed(1)}</td><td>${round.afterCloseRssMiB.toFixed(1)}</td><td>${round.samples}</td></tr>`)
            .join("")}</tbody></table><p>收敛增长 ${scenario.memory.growthAfterThirdMiB.toFixed(1)} MiB，斜率 ${scenario.memory.lateSlopeMiBPerRound.toFixed(2)} MiB/轮。</p>`
        : "";
      const failures = scenario.failures.length ? `<div class="failures"><strong>未通过项</strong><ul>${scenario.failures.map((failure) => `<li>${escapeHtml(failure)}</li>`).join("")}</ul></div>` : "";
      return `<section class="card"><h3>${escapeHtml(profileLabel(results, scenario.profileId))} / ${scenario.tier} 页 <code>${escapeHtml(scenario.scenarioId)}</code></h3>${failures}<div class="table-wrap"><table><thead><tr><th>标签</th><th>角色</th><th>可读 ms</th><th>内容</th><th>条目/月台</th><th>首屏字节</th><th>交互后字节</th><th>错误</th></tr></thead><tbody>${tabs}</tbody></table></div><h4>共享资源归属</h4>${shared}${memory}</section>`;
    })
    .join("");
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>分拨中心多标签推送验收工作台</title><style>
  :root{color-scheme:light;--ink:#10233f;--muted:#52617a;--line:#d8e0ec;--blue:#1d4ed8;--bg:#f3f6fb;--pass:#15803d;--fail:#b91c1c}*{box-sizing:border-box}body{margin:0;font-family:"Noto Sans CJK SC","Microsoft YaHei",system-ui,sans-serif;background:var(--bg);color:var(--ink)}header{background:#0f2747;color:#fff;padding:24px 28px}header h1{margin:0 0 8px;font-size:26px}header p{margin:4px 0;color:#cdd9ee}.wrap{max-width:1500px;margin:0 auto;padding:22px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}.metric{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px}.metric .v{font-size:22px;font-weight:900}.metric .l{color:var(--muted);font-size:12px;font-weight:800}.badge{padding:3px 9px;border-radius:999px;font-size:12px;font-weight:900}.badge.pass{background:#dcfce7;color:var(--pass)}.badge.fail{background:#fee2e2;color:var(--fail)}section.card{background:#fff;border:1px solid var(--line);border-radius:16px;padding:18px;margin:16px 0;box-shadow:0 6px 22px rgba(16,35,63,.06)}h2{margin-top:0}h3{margin:0 0 12px}h4{margin:18px 0 8px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px}th,td{border-bottom:1px solid #e7edf6;padding:8px 9px;text-align:left;vertical-align:top}th{background:#eef3fb;color:#334155;position:sticky;top:0}.num{text-align:right;font-variant-numeric:tabular-nums}code{background:#eef3fb;border-radius:5px;padding:1px 5px;font-size:12px}.resource-card{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:8px 0;background:#fbfdff}.mini{font-size:12px}.failures{background:#fef2f2;border:1px solid #fecaca;border-radius:12px;padding:10px 14px;color:#991b1b;margin-bottom:12px}.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}a{color:var(--blue)}@media(max-width:900px){.cards{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}}
  </style></head><body><header><h1>分拨中心多标签前端推送验收工作台</h1><p>裁定：<strong>${escapeHtml(results.verdict)}</strong> · ${results.overallPass ? "同轮全部达标" : "存在未达标项"}</p><p>构建 <code>${escapeHtml(results.buildAttestation.buildId)}</code> · 托管 ${escapeHtml(results.buildAttestation.servedBaseUrl)} · 生成 ${escapeHtml(results.generatedAt)}</p></header><main class="wrap">
  <div class="cards"><div class="metric"><div class="v">${results.matrix.length}</div><div class="l">矩阵场景（含弱网六页内存轮）</div></div><div class="metric"><div class="v">${results.repeatability.runs.length}</div><div class="l">弱网六页重复轮</div></div><div class="metric"><div class="v">${results.buildAttestation.verifiedFileCount}</div><div class="l">构建产物哈希核对</div></div><div class="metric"><div class="v">${results.overallPass ? "PASS" : "FAIL"}</div><div class="l">总裁定</div></div></div>
  <section class="card"><h2>同轮指标矩阵</h2><div class="table-wrap"><table><thead><tr><th>档位/场景</th><th>并发</th><th>首屏最大 ms</th><th>共享重复请求</th><th>交互 P95/最大 ms</th><th>功能</th><th>图表</th><th>内存峰值</th><th>裁定</th></tr></thead><tbody>${rows}</tbody></table></div></section>
  <section class="card"><h2>复现稳定性</h2><div class="table-wrap"><table><thead><tr><th>重复轮</th><th>首屏最大</th><th>重复比</th><th>交互 P95</th><th>交互最大</th><th>内存峰值</th><th>场景</th><th>收敛</th></tr></thead><tbody>${repeatRows}</tbody></table></div><p>波动：首屏 ${results.repeatability.spreads.firstReadableMaxMs.toFixed(1)} ms / 容许 ${results.repeatability.tolerances.firstReadableMaxMs}；交互 P95 ${results.repeatability.spreads.interactionP95Ms.toFixed(1)} / ${results.repeatability.tolerances.interactionP95Ms}；内存 ${results.repeatability.spreads.memoryPeakMiB.toFixed(1)} MiB / ${results.repeatability.tolerances.memoryPeakMiB}。</p></section>
  ${attributionSections}
  <section class="card"><h2>证据与复现</h2><ul><li><code>artifacts/acceptance/results.json</code> 完整结果</li><li><code>artifacts/acceptance/network-ledger.jsonl</code> 请求归属</li><li><code>artifacts/acceptance/tab-observations.jsonl</code> 标签页字节与可读时刻</li><li><code>artifacts/acceptance/interactions.jsonl</code> 交互延迟</li><li><code>artifacts/acceptance/memory-rounds.jsonl</code> 六轮内存</li><li><code>artifacts/acceptance/server-access.jsonl</code> 托管日志</li><li><code>artifacts/acceptance/screenshots/</code> 截图</li></ul><p>复现命令：<code>npm run verify</code>（生成数据 → 类型检查 → 构建 → 真实 Chromium 验收 → 报告）。</p><details><summary>Markdown 报告</summary><pre>${escapeHtml(markdown)}</pre></details></section>
  </main></body></html>`;
}

async function main(): Promise<void> {
  const resultsPath = path.join(acceptanceDir, "results.json");
  const results = JSON.parse(await readFile(resultsPath, "utf8")) as ResultsLike;
  const markdown = renderMarkdown(results);
  const html = renderHtml(results, markdown);
  await writeFile(path.join(acceptanceDir, "acceptance.md"), markdown, "utf8");
  await writeFile(path.join(acceptanceDir, "workbench-report.html"), html, "utf8");
  await mkdir(path.join(projectRoot, "dist"), { recursive: true });
  await writeFile(path.join(projectRoot, "dist", "workbench-report.html"), html, "utf8");
  await copyFile(path.join(acceptanceDir, "acceptance.md"), path.join(projectRoot, "dist", "acceptance.md")).catch(() => undefined);
  console.log(
    JSON.stringify({
      ok: true,
      verdict: results.verdict,
      overallPass: results.overallPass,
      markdown: path.relative(projectRoot, path.join(acceptanceDir, "acceptance.md")),
      html: path.relative(projectRoot, path.join(acceptanceDir, "workbench-report.html"))
    })
  );
}

main().catch((error: unknown) => {
  console.error(error);
  process.exitCode = 1;
});
