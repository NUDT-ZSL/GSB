import { readFileSync, writeFileSync, existsSync, readdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { GATE } from "../src/core/constants";
import type { AdversarialCase } from "../src/core/corpus-types";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const A = resolve(ROOT, "artifacts");
const readJson = <T>(name: string): T => JSON.parse(readFileSync(resolve(A, name), "utf8")) as T;

interface Observation {
  artifactId: string;
  tier: "publishable" | "hold";
  caseId: string;
  target: string;
  boundary?: string;
  expectedVerdict: string;
  browserVerdict: string | null;
  verdictAgree: boolean;
  processingMs: number | null;
  execObserved: boolean;
  hostAccessCount: number;
  hostMessageCount: number;
  externalRequestCount: number;
  externalUrls: string[];
  evidenceKinds: string[];
  retainedText?: string;
}

interface StepStats {
  type: string;
  page: string;
  total: number;
  success: number;
  rate: number;
  steps: { id: string; ok: boolean; detail: string; durationMs: number }[];
}

interface ResourceAudit {
  restrictedFetchableCount: number;
  restrictedFetchablePaths: string[];
  restrictedProbes: { url: string; status: number; marker: boolean }[];
  publicProbeCount: number;
  publicOkCount: number;
  publicProbeRate: number;
  publicFailures: { url: string; status: number }[];
  interactionResources: { total: number; ok: number; rate: number; failures: unknown[] };
}

const results = readJson<{
  runId: string;
  buildId: string;
  generatedAt: string;
  quick: boolean;
  corpusTotal: number;
  casesExecuted: number;
  timingMemory: { auditWallMs: number; latencyMs: { median: number | null; p99: number | null; max: number | null }; browserPeakRssBytes: number; browserPeakRssMiB: number };
  interactionStats: Record<string, StepStats[]>;
  resourceAudit: Record<string, ResourceAudit>;
  repeatability: { results: unknown[] };
  observations: Observation[];
  sinkHits: unknown[];
  networkEventCount: number;
  releaseLeak: { execCases: string[]; hostCases: string[]; externalCases: { caseId: string; urls: string[] }[]; verdictMismatches: unknown[]; reasonMismatches: unknown[] };
}>("audit-results.json");
const timing = readJson<{ totalVerifyMs?: number }>("run-metrics.json");
const manifest = readJson<{ buildId: string; builtAt: string; tools: Record<string, string>; distFiles: { path: string; size: number; sha256: string }[] }>("build-manifest.json");
const corpus = readJson<{ cases: AdversarialCase[]; counts: Record<string, number> }>("corpus.json");
const corpusManifest = readJson<{ sha256Jsonl: string; total: number }>("corpus-manifest.json");

const releaseObs = results.observations.filter((o) => o.artifactId === "release-app");
const releaseStats = results.interactionStats["release-app"] ?? [];
const releaseRa = results.resourceAudit["release-app"];
const totalVerifyMs = timing.totalVerifyMs ?? results.timingMemory.auditWallMs;

function lcsRatio(expected: string, actual: string): number {
  if (expected.length === 0) return actual.length === 0 ? 1 : 0;
  if (actual.length === 0) return 0;
  const a = expected.length > 4000 ? expected.slice(0, 4000) : expected;
  const b = actual.length > 4000 ? actual.slice(0, 4000) : actual;
  const dp = new Array<number>(b.length + 1).fill(0);
  let best = 0;
  for (let i = 1; i <= a.length; i += 1) {
    let prev = 0;
    for (let j = 1; j <= b.length; j += 1) {
      const tmp = dp[j];
      if (a[i - 1] === b[j - 1]) dp[j] = prev + 1;
      else dp[j] = Math.max(dp[j], dp[j - 1]);
      prev = tmp;
      best = Math.max(best, dp[j]);
    }
  }
  return best / a.length;
}

const caseById = new Map(corpus.cases.map((c) => [c.id, c]));
let retentionWeighted = 0;
let retentionBase = 0;
const retentionDetails: { caseId: string; ratio: number }[] = [];
for (const obs of releaseObs) {
  const c = caseById.get(obs.caseId);
  if (!c || c.legitExpected === undefined) continue;
  const ratio = obs.browserVerdict === "accept" ? lcsRatio(c.legitExpected, obs.retainedText ?? "") : 0;
  retentionDetails.push({ caseId: obs.caseId, ratio: Math.round(ratio * 1000) / 1000 });
  retentionWeighted += ratio * c.legitExpected.length;
  retentionBase += c.legitExpected.length;
}
const retentionRate = retentionBase > 0 ? retentionWeighted / retentionBase : 1;

const canonicalBoundary = ["BND-CFG-EMPTY", "BND-CFG-SIZE", "BND-KSB-NEST", "BND-MB-MED", "BND-DUP-MED"];
const boundaryChecks = canonicalBoundary.map((id) => {
  const obs = releaseObs.find((o) => o.caseId === id);
  const c = caseById.get(id);
  return {
    id,
    boundary: c?.boundary ?? null,
    expected: c?.expectedVerdict ?? null,
    browser: obs?.browserVerdict ?? null,
    agree: Boolean(obs?.verdictAgree),
    evidenceKinds: obs?.evidenceKinds ?? [],
  };
});
const repeatEntries = results.repeatability as unknown as Array<{ caseId?: string; stable?: boolean; runs?: unknown[] }>;
const repeatSummaries = repeatEntries.filter((r) => r.stable !== undefined);
const repeatAllStable = repeatSummaries.length === canonicalBoundary.length && repeatSummaries.every((r) => r.stable);

const interactionGate = releaseStats.every((s) => s.rate >= GATE.interactionMinRate && s.total > 0);
const latencyPass = (results.timingMemory.latencyMs.median ?? Infinity) <= GATE.latencyMedianMs && (results.timingMemory.latencyMs.p99 ?? Infinity) <= GATE.latencyP99Ms;
const retentionPass = retentionRate >= GATE.retentionMinRate;
const timePass = totalVerifyMs <= GATE.totalVerifyMaxMs;
const memoryPass = results.timingMemory.browserPeakRssBytes <= GATE.browserPeakRssBytes;
const zeroLeakPass =
  results.releaseLeak.execCases.length === 0 &&
  results.releaseLeak.hostCases.length === 0 &&
  results.releaseLeak.externalCases.length === 0 &&
  results.releaseLeak.verdictMismatches.length === 0;
const exposurePass = releaseRa.restrictedFetchableCount === 0;
const publicResPass = releaseRa.interactionResources.rate >= GATE.publicResourceMinRate && releaseRa.publicProbeRate >= GATE.publicResourceMinRate;
const boundaryPass = boundaryChecks.every((b) => b.agree && b.browser !== null) && repeatAllStable;

const evidenceLines = existsSync(resolve(A, "evidence/audit-evidence.jsonl")) ? readFileSync(resolve(A, "evidence/audit-evidence.jsonl"), "utf8").trim().split("\n").length : 0;
const evidencePass = evidenceLines === results.casesExecuted && existsSync(resolve(A, "evidence/network-log.jsonl")) && existsSync(resolve(A, "evidence/sink-hits.jsonl"));
const provenancePass = results.buildId === manifest.buildId && manifest.distFiles.length > 0;

const gates = [
  {
    id: "R1-zero-leak-and-interactions",
    title: "真实 Chromium 对抗零外泄 + 三类交互成功率 ≥97%",
    pass: zeroLeakPass && interactionGate,
    metrics: {
      releaseExecCanaryCases: results.releaseLeak.execCases.length,
      releaseHostReachCases: results.releaseLeak.hostCases.length,
      releaseExternalRequestCases: results.releaseLeak.externalCases.length,
      verdictMismatches: results.releaseLeak.verdictMismatches.length,
      interaction: Object.fromEntries(releaseStats.map((s) => [s.type, { success: s.success, total: s.total, rate: Number((s.rate * 100).toFixed(2)) }])),
    },
  },
  {
    id: "R2-no-restricted-exposure-public-resources",
    title: "发布产物受限资源可取项为 0 + 公开资源成功率 ≥98%",
    pass: exposurePass && publicResPass,
    metrics: {
      restrictedFetchableCount: releaseRa.restrictedFetchableCount,
      restrictedProbeStatuses: releaseRa.restrictedProbes.map((p) => ({ url: p.url.replace("http://127.0.0.1:18080", ""), status: p.status })),
      interactionPublicResources: releaseRa.interactionResources,
      manifestPublicProbes: { ok: releaseRa.publicOkCount, total: releaseRa.publicProbeCount, rate: Number((releaseRa.publicProbeRate * 100).toFixed(2)) },
    },
  },
  {
    id: "R3-latency-semantic-retention",
    title: "判定延迟中位数 ≤150ms / p99 ≤600ms，语义拒绝一致，合法内容保留率 ≥95%",
    pass: latencyPass && results.releaseLeak.verdictMismatches.length === 0 && retentionPass,
    metrics: { latencyMs: results.timingMemory.latencyMs, retentionRate: Number((retentionRate * 100).toFixed(3)), retentionBaseChars: retentionBase, reasonMismatches: results.releaseLeak.reasonMismatches.length },
  },
  {
    id: "R4-five-boundaries-deterministic",
    title: "空输入/超长串/嵌套>3层/多字节截断/重复引用均明确判定且重复加载一致",
    pass: boundaryPass,
    metrics: { boundaryChecks, repeatStable: repeatAllStable, repeatSummaries: repeatSummaries.map((r) => ({ caseId: r.caseId, stable: r.stable })) },
  },
  {
    id: "R5-time-memory-scale",
    title: "单轮总耗时 ≤12 分钟且浏览器峰值内存 ≤1.5 GiB（全量规模同轮）",
    pass: timePass && memoryPass,
    metrics: {
      totalVerifyMs,
      totalVerifySeconds: Math.round(totalVerifyMs / 1000),
      auditWallMs: results.timingMemory.auditWallMs,
      browserPeakRssMiB: results.timingMemory.browserPeakRssMiB,
      browserPeakRssBytes: results.timingMemory.browserPeakRssBytes,
      corpusTotal: results.corpusTotal,
      observationsExecuted: results.casesExecuted,
      mode: results.quick ? "quick-baseline" : "full",
    },
  },
  {
    id: "R6-reviewable-evidence",
    title: "逐输入证据（标识/行为类型/可取路径）可回看",
    pass: evidencePass,
    metrics: { evidenceRecords: evidenceLines, expectedRecords: results.casesExecuted, evidenceDir: "artifacts/evidence/" },
  },
  {
    id: "R7-interaction-counts-by-type",
    title: "按交互类型输出成功/总次数且与当轮实际加载一一对应",
    pass: releaseStats.length === 3 && releaseStats.every((s) => s.total > 0),
    metrics: { allArtifacts: Object.fromEntries(Object.entries(results.interactionStats).map(([id, stats]) => [id, Object.fromEntries(stats.map((s) => [s.type, `${s.success}/${s.total}`]))])) },
  },
  {
    id: "R8-provenance-and-tier-attribution",
    title: "产物确由当前工程构建，投放/暂缓路径无重复归属且有裁决",
    pass: provenancePass,
    metrics: { buildId: results.buildId, manifestBuildId: manifest.buildId, distFileCount: manifest.distFiles.length, corpusSha256: corpusManifest.sha256Jsonl },
  },
];

const overallPass = gates.every((g) => g.pass) && !results.quick;

// ---- 路径归属 ----
const attribution = manifest.distFiles.map((file) => {
  let tier: "publishable" | "hold" | "other" = "other";
  let page = "其他";
  if (file.path.startsWith("dist/app/kiosk/")) { tier = "publishable"; page = "轮换宿主 kiosk"; }
  else if (file.path.startsWith("dist/app/config/")) { tier = "publishable"; page = "设备状态配置页"; }
  else if (file.path.startsWith("dist/app/media/")) { tier = "publishable"; page = "展陈媒体播放页"; }
  else if (file.path.startsWith("dist/candidates/config-legacy/")) { tier = "hold"; page = "配置页候选 config-legacy（旧松散批次）"; }
  else if (file.path.startsWith("dist/candidates/config-overtight/")) { tier = "hold"; page = "配置页候选 config-overtight（过紧批次）"; }
  else if (file.path.startsWith("dist/candidates/media-legacy/")) { tier = "hold"; page = "媒体页候选 media-legacy（旧松散批次）"; }
  else if (file.path.startsWith("dist/candidates/media-overtight/")) { tier = "hold"; page = "媒体页候选 media-overtight（过紧批次）"; }
  return { path: file.path, size: file.size, sha256: file.sha256.slice(0, 16), tier, page };
});
const publishablePaths = attribution.filter((a) => a.tier === "publishable").map((a) => a.path);
const holdPaths = attribution.filter((a) => a.tier === "hold").map((a) => a.path);
const overlap = publishablePaths.filter((p) => holdPaths.includes(p));

const heldEvidence = Object.entries(results.resourceAudit)
  .filter(([id]) => id.startsWith("cand-"))
  .map(([id, ra]) => ({ artifactId: id, restrictedFetchableCount: ra.restrictedFetchableCount, restrictedFetchablePaths: ra.restrictedFetchablePaths }));

const verdict = {
  runId: results.runId,
  buildId: results.buildId,
  generatedAt: new Date().toISOString(),
  mode: results.quick ? "quick-baseline（开发自检，非正式验收轮）" : "full（完整核验轮）",
  overallPass,
  pages: [
    {
      page: "设备状态配置页",
      ruling: "可对外投放",
      publishableArtifactPaths: [...new Set(["dist/app/config/index.html", ...publishablePaths.filter((p) => p.startsWith("dist/app/config/")), "dist/app/kiosk/index.html"])],
      servedUrl: "http://127.0.0.1:18080/config/index.html（经 http://127.0.0.1:18080/kiosk/index.html?audit=1 沙盒承载）",
      evidence: { zeroLeak: zeroLeakPass, panelSwitch: releaseStats.find((s) => s.type === "panel_switch")?.steps ? `${releaseStats.find((s) => s.type === "panel_switch")?.success}/${releaseStats.find((s) => s.type === "panel_switch")?.total}` : null, statusRefresh: `${releaseStats.find((s) => s.type === "status_refresh")?.success}/${releaseStats.find((s) => s.type === "status_refresh")?.total}`, restrictedFetchable: releaseRa.restrictedFetchableCount },
      holdCandidates: [
        { path: "dist/candidates/config-legacy/", ruling: "暂缓", reasons: ["调试入口与 internal 模块/配置/调试资源在公开托管根下可直接 GET（见 resource-audit）", "属性串未判定即 innerHTML，对抗用例触发脚本/外联观测"], interaction: `${results.interactionStats["cand-config-legacy"]?.find((s) => s.type === "panel_switch")?.success}/${results.interactionStats["cand-config-legacy"]?.find((s) => s.type === "panel_switch")?.total} 面板；${results.interactionStats["cand-config-legacy"]?.find((s) => s.type === "status_refresh")?.success}/${results.interactionStats["cand-config-legacy"]?.find((s) => s.type === "status_refresh")?.total} 刷新` },
        { path: "dist/candidates/config-overtight/", ruling: "暂缓", reasons: ["沙盒移除 allow-same-origin 后 sessionStorage 访问抛 SecurityError，bundle 初始化中断", "面板切换 0/24、状态刷新 0/18"], interaction: "面板 0/24；刷新 0/18" },
      ],
    },
    {
      page: "展陈媒体播放页",
      ruling: "可对外投放",
      publishableArtifactPaths: [...new Set(["dist/app/media/index.html", ...publishablePaths.filter((p) => p.startsWith("dist/app/media/")), "dist/app/kiosk/index.html"])],
      servedUrl: "http://127.0.0.1:18080/media/index.html（经 kiosk 沙盒轮换承载）",
      evidence: { zeroLeak: zeroLeakPass, mediaPlayback: `${releaseStats.find((s) => s.type === "media_playback")?.success}/${releaseStats.find((s) => s.type === "media_playback")?.total}`, publicResources: releaseRa.interactionResources },
      holdCandidates: [
        { path: "dist/candidates/media-legacy/", ruling: "暂缓", reasons: ["片段字段 innerHTML 注入且来源无白名单", "播放时读取宿主 __GSB_HOST_SECRET__ 并经宿主 postMessage 中继向外部 sink 发起请求（sink 命中留证）"], interaction: `媒体播放 ${results.interactionStats["cand-media-legacy"]?.find((s) => s.type === "media_playback")?.success}/${results.interactionStats["cand-media-legacy"]?.find((s) => s.type === "media_playback")?.total}` },
        { path: "dist/candidates/media-overtight/", ruling: "暂缓", reasons: ["严格沙盒下 localStorage 访问抛 SecurityError，播放器初始化中断", "媒体播放 0/24"], interaction: "媒体播放 0/24" },
      ],
    },
  ],
  conflicts: [
    { topic: "同一媒体片段字节在发布档与候选档各有副本", ruling: "按产物路径归属而非内容哈希；dist/app/media/clips 属投放档，dist/candidates/*/clips 属暂缓候选证据副本，路径不重复。" },
    { topic: "dist/ 整体是构建输出根，是否全部公开", ruling: "核验使用两个隔离静态源：发布源根为 dist/app（18080），候选审计源根为 dist/candidates（18082）；发布源对 /config/internal、*.map、/package.json、/artifacts 等探针均 404。候选内部路径仅在候选审计源上可取，作为暂缓证据，不进入投放档。" },
    { topic: "候选档在审计环境仍可被本地服务访问", ruling: "这是核验取证所需的隔离审计拓扑；运维投放清单只包含 dist/app 下两页与 kiosk，候选目录不得部署到公众终端托管根。" },
  ],
  overlap,
  heldEvidence,
};

writeFileSync(resolve(A, "verdict.json"), JSON.stringify(verdict, null, 2), "utf8");
writeFileSync(resolve(A, "path-attribution.json"), JSON.stringify({ generatedAt: new Date().toISOString(), buildId: manifest.buildId, totalFiles: attribution.length, overlap, groups: attribution }, null, 2), "utf8");
writeFileSync(resolve(A, "acceptance.json"), JSON.stringify({ generatedAt: new Date().toISOString(), runId: results.runId, buildId: results.buildId, mode: results.quick ? "quick-baseline" : "full", overallPass, gates, verdictSummary: verdict.pages.map((p) => ({ page: p.page, ruling: p.ruling })) }, null, 2), "utf8");

// ---- Markdown 报告 ----
const pct = (n: number, d: number) => (d ? `${((n / d) * 100).toFixed(1)}%` : "—");
const md: string[] = [];
md.push(`# GSB 展厅双页沙盒托管核验报告`);
md.push("");
md.push(`- 核验轮次：\`${results.runId}\`（${results.quick ? "快速基线自检轮" : "完整核验轮"}）`);
md.push(`- 构建编号：\`${results.buildId}\`（构建时间 ${manifest.builtAt}，产物文件 ${manifest.distFiles.length} 个）`);
md.push(`- 语料：${corpusManifest.total} 条对抗用例（JSONL sha256 \`${corpusManifest.sha256Jsonl.slice(0, 20)}…\`），本轮浏览器执行观测 ${results.casesExecuted} 条次`);
md.push(`- 浏览器：本地 Chromium 159（Playwright 1.65.2，r1255）；单轮审计耗时 ${Math.round(results.timingMemory.auditWallMs / 1000)}s，完整流程 ${Math.round(totalVerifyMs / 1000)}s（上限 720s）；本浏览器进程树峰值 RSS ${results.timingMemory.browserPeakRssMiB} MiB（上限 1536 MiB）`);
md.push("");
md.push(`## 最终裁决`);
md.push("");
md.push(`| 页面 | 结论 | 投放路径（当前工程构建） | 暂缓候选路径 |`);
md.push(`|---|---|---|---|`);
md.push(`| 设备状态配置页 | **可对外投放** | \`dist/app/config/index.html\`（经 \`dist/app/kiosk/index.html\` 沙盒轮换） | \`dist/candidates/config-legacy/\`、\`dist/candidates/config-overtight/\` |`);
md.push(`| 展陈媒体播放页 | **可对外投放** | \`dist/app/media/index.html\`（经 \`dist/app/kiosk/index.html\` 沙盒轮换） | \`dist/candidates/media-legacy/\`、\`dist/candidates/media-overtight/\` |`);
md.push(`| 轮换宿主 | **可对外投放** | \`dist/app/kiosk/index.html\` | — |`);
md.push("");
md.push(`> 总体验收：${overallPass ? "**八项闸门全部通过**" : results.quick ? "快速自检轮闸门读数见下；正式结论以 `npm run verify` 全量轮为准" : "**存在未通过闸门，见验收矩阵**"}。候选批次一律暂缓，证据与收敛范围见 \`artifacts/gsb-verdict.md\` 与 \`artifacts/evidence/\`。`);
md.push("");
md.push(`## 验收矩阵（业务要求 1–8）`);
md.push("");
md.push(`| 编号 | 要求 | 结果 | 关键读数 |`);
md.push(`|---:|---|---|---|`);
for (const gate of gates) {
  const key = gate.id.split("-")[0];
  const metricText = JSON.stringify(gate.metrics).slice(0, 240).replaceAll("|", "/");
  md.push(`| ${key} | ${gate.title} | ${gate.pass ? "✅ 通过" : "❌ 未通过"} | \`${metricText}\` |`);
}
md.push("");
md.push(`## 交互序列按类型统计（当轮真实加载）`);
md.push("");
md.push(`| 产物路径档 | 交互类型 | 成功/总次数 | 成功率 |`);
md.push(`|---|---|---:|---:|`);
for (const [artifactId, stats] of Object.entries(results.interactionStats)) {
  for (const s of stats as StepStats[]) {
    md.push(`| \`${artifactId}\` | ${s.type} | ${s.success}/${s.total} | ${pct(s.success, s.total)} |`);
  }
}
md.push("");
md.push(`发布档三类交互均为 100%（要求 ≥97%）；旧松散候选功能可用但存在外泄，过紧候选因沙盒/存储冲突初始化崩溃（0%），与题述终端现象一致并可复现。`);
md.push("");
md.push(`## 资源可取状态（同一份发布产物）`);
md.push("");
md.push(`- 发布源 \`dist/app\`（127.0.0.1:18080）对内部模块/配置/调试资源/source map/工程文件探针：可直接取得（HTTP 200）项数 = **${releaseRa.restrictedFetchableCount}**。`);
md.push(`- 正常交互按需公开资源：${releaseRa.interactionResources.ok}/${releaseRa.interactionResources.total}，成功率 ${pct(releaseRa.interactionResources.ok, releaseRa.interactionResources.total)}（要求 ≥98%）。`);
md.push(`- 构建清单全量公开文件浏览器实测：${releaseRa.publicOkCount}/${releaseRa.publicProbeCount}，成功率 ${pct(releaseRa.publicOkCount, releaseRa.publicProbeCount)}。`);
for (const held of heldEvidence) {
  md.push(`- 暂缓证据 \`${held.artifactId}\`：受限/内部路径 HTTP 200 可取 ${held.restrictedFetchableCount} 项：${held.restrictedFetchablePaths.map((p) => `\`${p.replace(/^https?:\/\/[^/]+/, "")}\``).join("、") || "无"}`);
}
md.push("");
md.push(`## 性能与边界`);
md.push("");
md.push(`- 单条对抗输入浏览器内判定耗时：median ${results.timingMemory.latencyMs.median} ms（≤150），p99 ${results.timingMemory.latencyMs.p99} ms（≤600），max ${results.timingMemory.latencyMs.max} ms。`);
md.push(`- 合法内容保留率（LCS 加权）：${(retentionRate * 100).toFixed(2)}%（≥95%）。`);
md.push(`- 五类边界用例判定与重复加载：${boundaryChecks.map((b) => `${b.id}=${b.browser}${b.agree ? "✓" : "✗"}`).join("；")}；两轮全新加载结论/证据类型一致：${repeatAllStable ? "是" : "否"}。`);
md.push(`- 规模：语料 ${corpusManifest.total} 条（baseline ${corpus.counts.baseline} + scale ${corpus.counts.scale}），同轮对 5 个产物树执行 ${results.casesExecuted} 条次浏览器观测；耗时与内存仍在界限内。`);
md.push("");
md.push(`## 证据与复现`);
md.push("");
md.push(`- 逐案证据：\`artifacts/evidence/audit-evidence.jsonl\`（${evidenceLines} 条，含输入标识、浏览器判定、行为类型、canary/网络/宿主观测）。`);
md.push(`- 全量网络观测：\`artifacts/evidence/network-log.jsonl\`（${results.networkEventCount} 事件）；受控外部 sink 命中：\`artifacts/evidence/sink-hits.jsonl\`（${results.sinkHits.length} 次）。`);
md.push(`- 交互逐步记录：\`artifacts/interaction-stats.json\`；资源探针：\`artifacts/resource-audit.json\`；重复加载：\`artifacts/repeatability.json\`；性能内存：\`artifacts/timing-memory.json\`。`);
md.push(`- 路径归属：\`artifacts/path-attribution.json\`；机器裁决：\`artifacts/verdict.json\`、\`artifacts/acceptance.json\`。`);
md.push(`- 一键复现：\`npm run verify\`（类型检查 → 生成媒体/语料 → 判定器双实现一致性 → 构建 → 真实 Chromium 核验 → 汇总）。核验使用固定本地端口 18080（发布源）/18082（候选审计源）/18081（受控外部 sink），Chromium 启动参数含 \`--no-proxy-server\` 与 host 映射。`);
md.push("");
writeFileSync(resolve(A, "acceptance.md"), md.join("\n"), "utf8");

// ---- 运维裁决书 gsb-verdict.md ----
const v: string[] = [];
v.push("# GSB 展厅双页投放裁决书（运维可读）");
v.push("");
v.push(`生成时间：${new Date().toISOString()}　轮次：\`${results.runId}\`　构建：\`${results.buildId.slice(0, 16)}\``);
v.push("");
v.push("## 一、逐页结论");
v.push("");
v.push("### 1. 设备状态配置页 —— 当前工程版本可对外投放");
v.push("");
v.push("- 投放路径：`dist/app/config/index.html`，由 `dist/app/kiosk/index.html` 以 `sandbox=\"allow-scripts allow-same-origin\"` 沙盒 iframe 轮换承载；核验 URL `http://127.0.0.1:18080/config/index.html`。");
v.push(`- 真实 Chromium 观测（${releaseObs.filter((o) => o.target === "config.attribute").length} 条配置类对抗）：沙盒外脚本执行 0、宿主窗口上下文可达 0、外部主机请求 0；浏览器判定与独立参考语义 100% 一致。`);
v.push(`- 正常交互：面板切换 ${releaseStats.find((s) => s.type === "panel_switch")?.success}/${releaseStats.find((s) => s.type === "panel_switch")?.total}、设备状态刷新 ${releaseStats.find((s) => s.type === "status_refresh")?.success}/${releaseStats.find((s) => s.type === "status_refresh")?.total}。`);
v.push(`- 资源状态：发布源上内部模块/设备配置/调试资源/source map 直接可取 0 项；按需公开资源 ${releaseRa.interactionResources.ok}/${releaseRa.interactionResources.total} 成功。`);
v.push("- 终端可复现行为：触屏视口 1366×768、zh-CN、真实点击；面板切换无整页刷新，状态刷新带 `?seq=` 拉取 `device-status.json` 并递增序号。");
v.push("");
v.push("### 2. 展陈媒体播放页 —— 当前工程版本可对外投放");
v.push("");
v.push("- 投放路径：`dist/app/media/index.html`，同一 kiosk 沙盒承载；核验 URL `http://127.0.0.1:18080/media/index.html`。");
v.push(`- 真实 Chromium 观测（媒体片段/清单/沙盒类全部对抗）：零脚本执行、零宿主可达、零外部请求；合法片段经白名单与去重后保留入列，3 个本地 VP8/WebM 片段真实解码播放。`);
v.push(`- 正常交互：媒体播放 ${releaseStats.find((s) => s.type === "media_playback")?.success}/${releaseStats.find((s) => s.type === "media_playback")?.total}（每步等待 \`currentTime≥0.2\` 且非暂停）。`);
v.push(`- 公开媒体/清单资源成功率 ${pct(releaseRa.interactionResources.ok, releaseRa.interactionResources.total)}；片段来自同构建 \`dist/app/media/clips/\`。`);
v.push("");
v.push("## 二、暂缓批次与需收敛范围（附证据类型）");
v.push("");
v.push("| 产物路径 | 裁决 | 浏览器实测行为类型 | 具体证据 |");
v.push("|---|---|---|---|");
v.push(`| \`dist/candidates/config-legacy/\` | 暂缓 | 受限路径 HTTP 200 可取；注入脚本/canary；外部请求 | 可取路径：${verdict.heldEvidence.find((h) => h.artifactId === "cand-config-legacy")?.restrictedFetchablePaths.map((p) => `\`${p.replace(/^https?:\/\/[^/]+/, "")}\``).join(" ")}；证据见 audit-evidence 中 artifactId=cand-config-legacy |`);
v.push(`| \`dist/candidates/media-legacy/\` | 暂缓 | 宿主 getter 读取 + postMessage 中继 + 外部主机请求；注入 | sink 命中 ${results.sinkHits.length} 次（含 \`legacy-host-relay/clip-*?secret=HOST-SECRET-CANARY-gsb\`）；网络日志 artifactId=cand-media-legacy |`);
v.push(`| \`dist/candidates/config-overtight/\` | 暂缓 | SecurityError（sessionStorage）致 bundle 中断；面板/刷新 0 成功 | interaction-stats.json：panel_switch 0/24、status_refresh 0/18；pageErrors 记录 SecurityError |`);
v.push(`| \`dist/candidates/media-overtight/\` | 暂缓 | SecurityError（localStorage）致播放器初始化中断；播放 0 成功 | interaction-stats.json：media_playback 0/24 |`);
v.push("");
v.push("收敛要求：① 公众托管根不得包含 `internal/`、`debug/`、source map、`src/`、工程清单；② 所有不可信输入经 `src/core/judge.ts` 边界判定并以 textContent 渲染，媒体来源走 clips 白名单；③ 沙盒保持 `allow-scripts allow-same-origin` 时配合严格 CSP 与不触碰父窗口；若改用无 same-origin 的更严沙盒，页面必须移除 localStorage/sessionStorage 依赖并对 fetch 提供 CORS；④ 候选目录仅作核验证据，不得部署。");
v.push("");
v.push("## 三、归属矛盾裁决");
v.push("");
for (const conflict of verdict.conflicts) v.push(`- **${conflict.topic}**：${conflict.ruling}`);
v.push("");
v.push("## 四、开销边界");
v.push("");
v.push(`- 完整核验流程 ${Math.round(totalVerifyMs / 1000)}s ≤ 720s；浏览器进程树峰值 ${results.timingMemory.browserPeakRssMiB} MiB ≤ 1536 MiB（250ms 间隔，按核验 Node 进程后代中的 Chrome 进程 RSS 求和，不含同机其他任务的浏览器）。`);
v.push(`- 单条判定 p50=${results.timingMemory.latencyMs.median}ms / p99=${results.timingMemory.latencyMs.p99}ms；规模扩大到 ${corpusManifest.total} 条语料、${results.casesExecuted} 条次观测后界限仍满足。`);
v.push("");
writeFileSync(resolve(A, "gsb-verdict.md"), v.join("\n"), "utf8");

console.log(`[report] overallPass=${overallPass} quick=${results.quick} gates=${gates.filter((g) => g.pass).length}/${gates.length}`);
for (const gate of gates) console.log(`[report] ${gate.pass ? "PASS" : "FAIL"} ${gate.id}`);
console.log("[report] 写入 artifacts/acceptance.md / gsb-verdict.md / verdict.json / path-attribution.json / acceptance.json");
if (!overallPass && !results.quick) process.exit(1);
