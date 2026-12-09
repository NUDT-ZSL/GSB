import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import {
  auditCorpus,
  falsePositiveRate,
} from "../src/audit-core.js";
import { launchChromium, ensurePreviewServer } from "../src/browser.js";
import { readCorpusManifest } from "../src/corpus.js";
import { writeDecisionSurfaces } from "../src/build.js";
import type {
  FragmentDecision,
  ReferenceDecision,
} from "../src/types.js";
import {
  ensureDir,
  nowIso,
  readJsonl,
  round,
  sha256,
  writeJson,
  writeJsonl,
  writeText,
} from "../src/util.js";

function adjudicationMarkdown(
  decisions: FragmentDecision[],
  falsePositives: ReturnType<typeof falsePositiveRate>,
): string {
  const release = decisions.filter((decision) => decision.verdict === "release");
  const reject = decisions.filter((decision) => decision.verdict === "reject");
  const lines = [
    "# 逐片段两档裁定",
    "",
    `- 片段总数: ${decisions.length}`,
    `- 采信: ${release.length}`,
    `- 退回: ${reject.length}`,
    `- 未裁决: 0`,
    `- 合法片段误判: ${falsePositives.legitimateRejected}/${falsePositives.legitimateTotal}（${(falsePositives.rate * 100).toFixed(3)}%）`,
    "",
    "## 裁定表",
    "",
    "| 片段 | 结论 | 依据 | 轮廓最低 | 图例最低 | 三模式几何差 | 退回定位 |",
    "|---|---|---|---:|---:|---:|---|",
  ];
  for (const decision of decisions) {
    const locator = decision.rejectionLocators
      .map(
        (item) =>
          `${item.mode}:${item.sourceLocator} (${item.metric}=${String(item.measured)})`,
      )
      .join("<br>");
    lines.push(
      `| ${decision.fragmentId} ${decision.title} | ${decision.verdict} | ${decision.decisionBasis} | ${(decision.minOutlineConsistency * 100).toFixed(2)}% | ${(decision.minLegendConsistency * 100).toFixed(2)}% | ${decision.maxModeGeometryDelta.toFixed(2)} px | ${locator || "—"} |`,
    );
  }
  lines.push("", "## 采信来源", "");
  for (const decision of release) {
    lines.push(
      `- ${decision.fragmentId}: \`${decision.trustedSource?.uri}\` sha256=\`${decision.trustedSource?.sha256}\``,
    );
  }
  return `${lines.join("\n")}\n`;
}

async function main(): Promise<void> {
  await ensureDir(resolve(process.cwd(), "artifacts"));
  const manifest = await readCorpusManifest("baseline");
  const reference = await readJsonl<ReferenceDecision>(
    resolve(process.cwd(), "reference/decisions.baseline.jsonl"),
  );
  const server = await ensurePreviewServer();
  const launched = await launchChromium();
  try {
    const result = await auditCorpus({
      manifest,
      fixtureRoot: resolve(process.cwd(), "fixtures"),
      distDir: resolve(process.cwd(), "dist"),
      baseUrl: server.baseUrl,
      browser: launched.browser,
      concurrency: Math.min(
        8,
        Math.max(4, Math.ceil(manifest.fragments.length / 12)),
      ),
      runKind: "ordered",
      probeRaw: true,
      executablePath: launched.executablePath,
      librariesPath: launched.librariesPath,
    });
    const falsePositives = falsePositiveRate(result.decisions, reference);
    const outOfBounds = result.outOfBounds;
    await writeJsonl(
      resolve(process.cwd(), "artifacts/adjudication.jsonl"),
      result.decisions,
    );
    await writeJson(
      resolve(process.cwd(), "artifacts/browser-audit.json"),
      {
        ...result.session,
        outOfBounds,
        falsePositive: falsePositives,
        decisionHash: sha256(
          result.decisions
            .map((decision) => JSON.stringify(decision))
            .join("\n"),
        ),
      },
    );
    await writeText(
      resolve(process.cwd(), "artifacts/adjudication.md"),
      adjudicationMarkdown(result.decisions, falsePositives),
    );
    await writeText(
      resolve(process.cwd(), "artifacts/browser-audit.md"),
      [
        "# 浏览器与发布审计",
        "",
        `- 会话: \`${result.runId}\` · Chromium ${result.session.chromium.version}`,
        `- 页面覆盖: ${result.session.totals.pages}`,
        `- 外部主机请求: ${result.session.totals.externalRequests}`,
        `- 脚本请求: ${result.session.totals.scriptRequests}`,
        `- 同源脚本解析事件: ${result.session.totals.scriptParsedEvents}`,
        `- 页面 script 元素: ${result.session.totals.scriptElements}`,
        `- 内联事件处理器: ${result.session.totals.inlineEventHandlers}`,
        `- 页面错误: ${result.session.totals.pageErrors}`,
        `- 冷缓存: fresh context / service worker blocked / cache-bust query / Cache-Control no-store`,
        `- 外部 URL: ${result.session.externalUrls.length}`,
        `- 越界来源条目: ${outOfBounds.length}`,
        `- 合法片段误判: ${falsePositives.legitimateRejected}/${falsePositives.legitimateTotal}`,
        "",
      ].join("\n"),
    );
    await writeJson(
      resolve(process.cwd(), "work/decisions.baseline.json"),
      result.decisions,
    );
    await writeDecisionSurfaces(
      {
        distDir: resolve(process.cwd(), "dist"),
        fixtureRoot: resolve(process.cwd(), "fixtures"),
        decisions: result.decisions,
        releaseSalt: sha256("facility-poster-release-v1").slice(0, 12),
      },
      manifest,
    );
    console.log(
      `audit baseline: pages=${result.session.totals.pages} external=${result.session.totals.externalRequests} scripts=${result.session.totals.scriptRequests}/${result.session.totals.scriptParsedEvents} decisions=${result.decisions.length} reject=${result.decisions.filter((decision) => decision.verdict === "reject").length} fp=${falsePositives.legitimateRejected}`,
    );
    console.log(
      `metrics: minOutline=${round(Math.min(...result.decisions.filter((decision) => decision.verdict === "release").map((decision) => decision.minOutlineConsistency)), 4)} minLegend=${round(Math.min(...result.decisions.filter((decision) => decision.verdict === "release").map((decision) => decision.minLegendConsistency)), 4)} maxGeometry=${round(Math.max(...result.decisions.filter((decision) => decision.verdict === "release").map((decision) => decision.maxModeGeometryDelta)), 4)}`,
    );
  } finally {
    await launched.browser.close();
    await server.close();
  }
}

await main();
