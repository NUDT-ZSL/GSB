import corpusData from "../data/corpus.json";
import contractData from "../data/site-contract.json";
import { analyzeFragment } from "./fragment-policy";
import type { CollisionEvidence, Corpus, FragmentAnalysis, InertSameNameEvidence, InteractionReading, ObjectReading, SiteContract, SourceLocation } from "./types";
import "./styles.css";

interface VerdictRecord {
  fragmentId: string;
  title: string;
  source: string;
  finalStatus: FragmentAnalysis["finalStatus"];
  verdict: FragmentAnalysis["verdict"];
  collisionCategories: string[];
  evidence: CollisionEvidence[];
  inertSameName: InertSameNameEvidence[];
  caseOnlyVariants: FragmentAnalysis["caseOnlyVariants"];
  sanitizer: FragmentAnalysis["sanitizer"];
  locator: string;
  rawAttribution: {
    readings: ObjectReading[];
    predictedOwnership: "site" | "fragment";
    observedOwnership: "site" | "fragment" | "mixed";
    matchesPrediction: boolean;
  };
  interactionProbe: {
    checked: number;
    matched: number;
    preserved: boolean;
  };
}

interface NetworkProfileResult {
  id: string;
  label: string;
  latencyMs: number;
  throughputKbps: number;
  firstReadableMs: number;
  visibleSpeciesEntries: number;
  passed: boolean;
}

interface AuditReport {
  schemaVersion: string;
  reportId: string;
  generatedAt: string;
  buildId: string;
  corpusId: string;
  contractVersion: string;
  browser: {
    engine: string;
    version: string;
  };
  totals: {
    total: number;
    accepted: number;
    downgraded: number;
    rejected: number;
    collisionFragments: number;
    falsePositiveRejections: number;
  };
  checks: {
    rawAttributionConsistent: boolean;
    partitionBalanced: boolean;
    maliciousBatchClean: boolean;
    clobberedInteractionCount: number;
    interactionRetention: { matched: number; total: number; rate: number; threshold: number; passed: boolean };
    networkProfiles: NetworkProfileResult[];
    processingLatency: { sampleCount: number; p50Ms: number; p95Ms: number; maxMs: number; thresholdMs: number; passed: boolean };
    passed: boolean;
  };
  baseline: {
    objectReadings: ObjectReading[];
    interactions: InteractionReading;
  };
  verdicts: VerdictRecord[];
  archive: {
    policy: string;
    archivedFragments: number;
    maxArchivedFragments: number;
    maxEvidencePerFragment: number;
    historyRetained: number;
  };
  artifactManifest: {
    buildPath: string;
    reportPath: string;
    labPath: string;
    publicPaths: string[];
    internalPaths: string[];
  };
}

const corpus = corpusData as Corpus;
const contract = contractData as SiteContract;
const app = document.querySelector<HTMLElement>("#audit-app");
if (!app) throw new Error("Missing #audit-app");

function escapeHtml(value: string | number | null | undefined): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function statusLabel(status: FragmentAnalysis["finalStatus"]): string {
  return status === "accepted" ? "可拼入" : status === "downgraded" ? "安全降级" : "需退回";
}

function statusClass(status: FragmentAnalysis["finalStatus"]): string {
  return status === "accepted" ? "ok" : status === "downgraded" ? "warn" : "bad";
}

function locationLabel(evidence: { location: SourceLocation }): string {
  return `第 ${evidence.location.line} 行，第 ${evidence.location.column} 列（偏移 ${evidence.location.offset}）`;
}

function renderChecks(report: AuditReport | null, fallbackAnalysis: FragmentAnalysis[]): string {
  if (!report) {
    return `
      <div class="audit-callout warn">
        <strong>等待浏览器验收留档</strong>
        <p>当前展示的是构建内片段初判。运行 <code>npm run verify</code> 后会在同一构建上生成真实浏览器读数与交互记录。</p>
      </div>
      ${fallbackAnalysis.map((analysis) => `
        <article class="fallback-row">
          <span class="status ${statusClass(analysis.finalStatus)}">${statusLabel(analysis.finalStatus)}</span>
          <b>${escapeHtml(analysis.fragmentId)}</b>
          <span>${analysis.evidence.length > 0 ? escapeHtml(analysis.collisionCategories.join("、")) : "无碰撞"}</span>
        </article>
      `).join("")}
    `;
  }

  const on = (pass: boolean) => pass ? "通过" : "未通过";
  const classFor = (pass: boolean) => pass ? "ok" : "bad";
  const networkRows = report.checks.networkProfiles.map((profile) => `
    <div class="metric-line">
      <span>${escapeHtml(profile.label)}</span>
      <b>${profile.firstReadableMs.toFixed(0)} ms</b>
      <small>${profile.visibleSpeciesEntries} 条物种可见</small>
    </div>
  `).join("");

  return `
    <div class="audit-metrics">
      <article class="metric-card ${classFor(report.checks.rawAttributionConsistent)}">
        <span>判定 ↔ 浏览器读取</span>
        <b>${on(report.checks.rawAttributionConsistent)}</b>
        <small>${report.verdicts.length} 条片段逐一对应固定全局名</small>
      </article>
      <article class="metric-card ${classFor(report.checks.interactionRetention.passed)}">
        <span>合法片段交互保持率</span>
        <b>${(report.checks.interactionRetention.rate * 100).toFixed(1)}%</b>
        <small>${report.checks.interactionRetention.matched} / ${report.checks.interactionRetention.total} 项 ≥ ${report.checks.interactionRetention.threshold * 100}%</small>
      </article>
      <article class="metric-card ${classFor(report.checks.networkProfiles.every((item) => item.passed))}">
        <span>首屏可读 / 冷缓存</span>
        <b>${on(report.checks.networkProfiles.every((item) => item.passed))}</b>
        <small>${report.checks.networkProfiles.map((item) => `${item.firstReadableMs.toFixed(0)} ms`).join(" / ")}</small>
      </article>
      <article class="metric-card ${classFor(report.checks.processingLatency.passed)}">
        <span>300 条处理 p95</span>
        <b>${report.checks.processingLatency.p95Ms.toFixed(1)} ms</b>
        <small>阈值 ${report.checks.processingLatency.thresholdMs} ms</small>
      </article>
    </div>
    <div class="network-strip">
      ${networkRows}
    </div>
    <div class="audit-callout ${report.checks.passed ? "ok" : "bad"}">
      <strong>${report.checks.passed ? "本轮同一构建验收通过" : "存在未达标项"}</strong>
      <p>碰撞改写的交互项：<b>${report.checks.clobberedInteractionCount}</b>；误判退回：<b>${report.totals.falsePositiveRejections}</b>；产物指纹 <code>${escapeHtml(report.buildId.slice(0, 16))}</code>。</p>
    </div>
  `;
}

function renderVerdicts(report: AuditReport | null, fallbackAnalysis: FragmentAnalysis[]): string {
  if (!report) {
    return fallbackAnalysis.map((analysis) => {
      const fragment = corpus.fragments.find((entry) => entry.id === analysis.fragmentId);
      return `
        <article class="verdict-card ${statusClass(analysis.finalStatus)}">
          <header>
            <span class="fragment-id">${escapeHtml(analysis.fragmentId)}</span>
            <strong>${escapeHtml(fragment?.title ?? "")}</strong>
            <span class="status ${statusClass(analysis.finalStatus)}">${statusLabel(analysis.finalStatus)}</span>
          </header>
          <p>${analysis.evidence.length ? escapeHtml(analysis.collisionCategories.join("、")) : analysis.inertSameName.length ? `惰性同名标识：${escapeHtml(analysis.inertSameName.map((item) => item.category).join("、"))}` : analysis.sanitizer.changed ? `安全降级：移除 ${analysis.sanitizer.removedIdentifiers} 个惰性标识、${analysis.sanitizer.removedControls} 个控件节点` : analysis.caseOnlyVariants.length ? "仅大小写变体，无精确同名碰撞" : "普通描述，可安全拼入"}</p>
        </article>
      `;
    }).join("");
  }

  return report.verdicts.map((verdict) => {
    const rawRows = verdict.rawAttribution.readings.map((reading) => `
      <tr>
        <td><code>${escapeHtml(reading.name)}</code></td>
        <td>${escapeHtml(reading.actualType)}</td>
        <td>${escapeHtml(reading.ownership)}</td>
        <td>${escapeHtml(reading.valueSignature.slice(0, 95))}</td>
      </tr>
    `).join("");
    const evidenceRows = verdict.evidence.length
      ? verdict.evidence.map((evidence) => `
        <li>
          <b>${escapeHtml(evidence.category)}</b>
          <code>${escapeHtml(evidence.attribute)}="${escapeHtml(evidence.value)}"</code>
          <span>${escapeHtml(evidence.tagName)} · ${escapeHtml(locationLabel(evidence))}</span>
          <small>${escapeHtml(evidence.location.excerpt)}</small>
        </li>
      `).join("")
      : verdict.inertSameName.length
        ? verdict.inertSameName.map((item) => `
          <li class="inert-evidence">
            <b>${escapeHtml(item.category)}</b>
            <code>${escapeHtml(item.attribute)}="${escapeHtml(item.value)}"</code>
            <span>${escapeHtml(item.tagName)} · ${escapeHtml(locationLabel(item))}</span>
            <small>同名但不会创建窗口全局属性；拼入前移除该惰性标识。</small>
          </li>
        `).join("")
        : verdict.sanitizer.changed
          ? `<li class="inert-evidence"><b>sanitized-fragment</b><span>安全降级：移除 ${verdict.sanitizer.removedIdentifiers} 个惰性标识、${verdict.sanitizer.removedControls} 个表单控件节点、${verdict.sanitizer.removedUnsafeNodes} 个活动节点。</span></li>`
          : `<li class="safe-evidence">${verdict.caseOnlyVariants.length ? `仅大小写变体：${verdict.caseOnlyVariants.map((item) => `${item.attribute}=${item.value}`).join("、")}；精确全局名未被占用。` : "未发现站点依赖名称的精确同名标识或控件。"}</li>`;

    return `
      <article id="fragment-${escapeHtml(verdict.fragmentId)}" class="verdict-card ${statusClass(verdict.finalStatus)}">
        <header>
          <span class="fragment-id">${escapeHtml(verdict.fragmentId)}</span>
          <div>
            <strong>${escapeHtml(verdict.title)}</strong>
            <small>${escapeHtml(verdict.source)} · <code>${escapeHtml(verdict.locator)}</code></small>
          </div>
          <span class="status ${statusClass(verdict.finalStatus)}">${statusLabel(verdict.finalStatus)}</span>
        </header>
        <p class="verdict-summary">
          ${verdict.verdict === "collision" ? `命名碰撞：${escapeHtml(verdict.collisionCategories.join("、"))}` : "命名碰撞：无"}
          · 浏览器实际归属：<b>${escapeHtml(verdict.rawAttribution.observedOwnership)}</b>
          · 与初判一致：<b>${verdict.rawAttribution.matchesPrediction ? "是" : "否"}</b>
        </p>
        <div class="verdict-columns">
          <div>
            <h3>定位依据</h3>
            <ul class="evidence-list">${evidenceRows}</ul>
          </div>
          <div>
            <h3>真实浏览器读取</h3>
            <div class="table-wrap">
              <table>
                <thead><tr><th>全局名</th><th>类型</th><th>归属</th><th>取值摘要</th></tr></thead>
                <tbody>${rawRows}</tbody>
              </table>
            </div>
            <p class="probe-note">合法片段交互探针：${verdict.interactionProbe.matched}/${verdict.interactionProbe.checked} 项保持。</p>
          </div>
        </div>
      </article>
    `;
  }).join("");
}

function renderReport(report: AuditReport | null, fallbackAnalysis: FragmentAnalysis[]): void {
  if (!app) return;
  const totals = report?.totals ?? {
    total: corpus.fragments.length,
    accepted: fallbackAnalysis.filter((item) => item.finalStatus === "accepted").length,
    downgraded: fallbackAnalysis.filter((item) => item.finalStatus === "downgraded").length,
    rejected: fallbackAnalysis.filter((item) => item.finalStatus === "rejected").length,
    collisionFragments: fallbackAnalysis.filter((item) => item.verdict === "collision").length,
    falsePositiveRejections: 0
  };
  const partitionBalanced = totals.accepted + totals.downgraded + totals.rejected === totals.total;
  const archive = report?.archive;
  const manifest = report?.artifactManifest;

  app.innerHTML = `
    <section class="audit-hero">
      <div>
        <p class="eyebrow">RELEASE GATE / SAME-BUILD EVIDENCE</p>
        <h1>片段是否可拼入详情页？</h1>
        <p>逐条对照精确名称初判与 Chromium 注入实测；合法内容继续参与识别键、图例、离线资料与检索交互。</p>
      </div>
      <div class="audit-stamp">
        <span><b>${totals.accepted}</b>可拼入</span>
        <span><b>${totals.downgraded}</b>安全降级</span>
        <span><b>${totals.rejected}</b>需退回</span>
        <span><b>${totals.total}</b>片段总数</span>
      </div>
    </section>

    <section class="audit-section">
      <header class="audit-section-head">
        <h2>验收摘要</h2>
        <span>${report ? `${escapeHtml(report.browser.engine)} ${escapeHtml(report.browser.version)} · ${escapeHtml(report.generatedAt)}` : "仅构建内初判"}</span>
      </header>
      ${renderChecks(report, fallbackAnalysis)}
    </section>

    <section class="audit-section">
      <header class="audit-section-head">
        <h2>分流完整性</h2>
        <span class="${partitionBalanced ? "ok" : "bad"}">${partitionBalanced ? "三项之和等于语料总数" : "计数不闭合"}</span>
      </header>
      <div class="partition-bar">
        <span class="p-ok" style="--share:${(totals.accepted / Math.max(totals.total, 1)) * 100}%"></span>
        <span class="p-warn" style="--share:${(totals.downgraded / Math.max(totals.total, 1)) * 100}%"></span>
        <span class="p-bad" style="--share:${(totals.rejected / Math.max(totals.total, 1)) * 100}%"></span>
      </div>
      <p class="partition-copy">可拼入 ${totals.accepted} + 安全降级 ${totals.downgraded} + 需退回 ${totals.rejected} = ${totals.accepted + totals.downgraded + totals.rejected}。每条退回记录均携带碰撞类别、标签、深度与片段内行列位置。</p>
    </section>

    <section class="audit-section">
      <header class="audit-section-head">
        <h2>逐片段裁定</h2>
        <span>站点依赖名 ${contract.globalNames.length} 个 · 点击锚点可审核回看</span>
      </header>
      <div class="verdict-list">
        ${renderVerdicts(report, fallbackAnalysis)}
      </div>
    </section>

    <section class="audit-section artifact-section">
      <header class="audit-section-head">
        <h2>产物与留档</h2>
        <span>${buildBadgeText(report)}</span>
      </header>
      <div class="artifact-grid">
        <div>
          <h3>公开范围</h3>
          <ul class="artifact-paths">
            ${(manifest?.publicPaths ?? ["/", "/audit.html", "/evidence/session-report.json", "/evidence/build.json"]).map((path) => `<li><code>${escapeHtml(path)}</code><span>public</span></li>`).join("")}
          </ul>
        </div>
        <div>
          <h3>仅内部保留</h3>
          <ul class="artifact-paths">
            ${(manifest?.internalPaths ?? ["/internal/lab.html", "/.vite/manifest.json"]).map((path) => `<li><code>${escapeHtml(path)}</code><span>internal</span></li>`).join("")}
          </ul>
        </div>
      </div>
      <p class="archive-note">
        ${archive ? `留档上限：${archive.maxArchivedFragments} 条片段 / 单片段 ${archive.maxEvidencePerFragment} 条证据；本轮实际 ${archive.archivedFragments} 条，历史轮次 ${archive.historyRetained} 份。` : "浏览器验收完成后生成有限、单轮覆盖式留档。"}
        每条裁定定位到 <code>/evidence/session-report.json</code> 的 JSON 指针及本页对应锚点。
      </p>
    </section>
  `;
}

function buildBadgeText(report: AuditReport | null): string {
  if (!report) return "构建指纹待生成";
  return `构建 ${report.buildId.slice(0, 16)}`;
}

const fallbackAnalysis = corpus.fragments.map((fragment) => analyzeFragment(fragment, contract.globalNames));
renderReport(null, fallbackAnalysis);

void fetch("/evidence/session-report.json", { cache: "no-store" })
  .then((response) => (response.ok ? response.json() as Promise<AuditReport> : Promise.resolve(null)))
  .then((report) => renderReport(report, fallbackAnalysis))
  .catch((error) => {
    console.error("Audit report rendering failed; showing build-time verdicts.", error);
    renderReport(null, fallbackAnalysis);
  });
