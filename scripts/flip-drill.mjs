import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { createStaticServer } from "./server.mjs";
import { createAuditContext, runVisit } from "./browser-visit.mjs";

function svg(version, color, label) {
  return Buffer.from(
    `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120" viewBox="0 0 300 120">
  <rect width="300" height="120" fill="${color}"/>
  <text x="18" y="52" font-family="system-ui, sans-serif" font-size="24" font-weight="700" fill="#ffffff">${label} ${version}</text>
  <text x="18" y="86" font-family="system-ui, sans-serif" font-size="14" fill="#f8fafc">same-url-cache-conflict-drill</text>
</svg>
`,
    "utf8",
  );
}

function sha256(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

async function writeDrillIndex(siteRoot, versions) {
  const entries = {};
  for (const relativePath of ["index.html", "legend/conflict.svg", "legend/revalidated.svg"]) {
    const absolute = path.join(siteRoot, relativePath);
    const buffer = await fs.readFile(absolute);
    const digest = sha256(buffer);
    const isHtml = relativePath.endsWith(".html");
    const isConflict = relativePath.includes("conflict");
    entries[relativePath] = {
      sha256: digest,
      bytes: buffer.length,
      etag: `"${digest}"`,
      cachePolicy: isHtml || !isConflict ? "revalidate" : "immutable",
      resourceId: relativePath,
      businessId: relativePath,
      releaseVersion: versions[relativePath] ?? "drill",
    };
  }
  await fs.writeFile(path.join(siteRoot, "asset-index.json"), JSON.stringify(entries, null, 2) + "\n");
}

async function writeDrillSite(siteRoot, stage) {
  await fs.rm(siteRoot, { recursive: true, force: true });
  await fs.mkdir(path.join(siteRoot, "legend"), { recursive: true });
  const conflict = stage === "v1"
    ? svg("1.0.0", "#991b1b", "CONFLICT")
    : svg("1.1.0", "#1d4ed8", "CONFLICT");
  const revalidated = stage === "v1"
    ? svg("1.0.0", "#166534", "REVALIDATE")
    : svg("1.1.0", "#0f766e", "REVALIDATE");
  await fs.writeFile(path.join(siteRoot, "legend", "conflict.svg"), conflict);
  await fs.writeFile(path.join(siteRoot, "legend", "revalidated.svg"), revalidated);
  const html = `<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Flip drill</title><link rel="icon" href="data:,"></head>
<body style="margin:0;padding:16px;background:#f8fafc;font-family:system-ui,sans-serif">
  <h1>版本标识冲突诊断演练（隔离夹具，不是发布页面）</h1>
  <p>同一访问序列：首次加载 v1，切换同 URL 资源内容，再在同一浏览器上下文访问。</p>
  <img src="/legend/conflict.svg" width="300" height="120" alt="conflict fixture" />
  <img src="/legend/revalidated.svg" width="300" height="120" alt="revalidated fixture" />
</body>
</html>
`;
  await fs.writeFile(path.join(siteRoot, "index.html"), html, "utf8");
  await writeDrillIndex(siteRoot, {
    "index.html": stage,
    "legend/conflict.svg": stage,
    "legend/revalidated.svg": stage,
  });
}

function findRecord(visit, pathSuffix) {
  return visit.records.find((record) => new URL(record.url).pathname.endsWith(pathSuffix)) ?? null;
}

export async function runFlipDrill({ browser, workspaceRoot, artifactDir }) {
  const siteRoot = path.join(workspaceRoot, "work", "flip-drill-site");
  const screenshotDir = path.join(artifactDir, "screenshots");
  await fs.mkdir(screenshotDir, { recursive: true });

  await writeDrillSite(siteRoot, "v1");
  const serverEvents = [];
  const server = await createStaticServer({
    root: siteRoot,
    port: 0,
    onRequest: (event) => serverEvents.push(event),
  });
  const context = await createAuditContext(browser);
  let first;
  let afterSwitch;
  try {
    first = await runVisit(context, {
      baseUrl: server.baseUrl,
      sequenceId: "flip-drill",
      phase: "v1-initial",
      waitForAuditApi: false,
      settleMs: 500,
      screenshotPath: path.join(screenshotDir, "flip-drill-v1.png"),
    });

    await writeDrillSite(siteRoot, "v2");
    afterSwitch = await runVisit(context, {
      baseUrl: server.baseUrl,
      sequenceId: "flip-drill",
      phase: "v2-after-same-url-switch",
      waitForAuditApi: false,
      settleMs: 800,
      screenshotPath: path.join(screenshotDir, "flip-drill-after-switch.png"),
    });
  } finally {
    await context.close().catch(() => undefined);
    await server.close().catch(() => undefined);
  }

  const conflictBefore = findRecord(first, "/legend/conflict.svg");
  const conflictAfter = findRecord(afterSwitch, "/legend/conflict.svg");
  const revalidatedBefore = findRecord(first, "/legend/revalidated.svg");
  const revalidatedAfter = findRecord(afterSwitch, "/legend/revalidated.svg");

  const conflictFlip = Boolean(
    conflictBefore?.behavior === "full_download" && conflictAfter?.behavior === "cache_hit",
  );
  const revalidatedServerEvents = serverEvents.filter((event) => event.path === "/legend/revalidated.svg");
  const controlConditionalChanged = revalidatedServerEvents.some(
    (event) => event.conditional && event.status === 200 && event.outcome === "changed-after-conditional",
  );
  const controlUpdated = Boolean(
    revalidatedBefore?.behavior === "full_download" &&
      revalidatedAfter?.behavior === "full_download" &&
      revalidatedAfter?.actualHttpStatus === 200 &&
      controlConditionalChanged,
  );

  const findings = [
    {
      resource: "/legend/conflict.svg",
      resourceLabel: "同 URL + immutable 的图例夹具",
      accessOrder: "flip-drill: cold-v1 -> overwrite-same-url-v2 -> same-context-revisit",
      beforeBehavior: conflictBefore?.behavior ?? null,
      afterBehavior: conflictAfter?.behavior ?? null,
      afterStatus: conflictAfter?.status ?? null,
      afterOccurredAtMs: conflictAfter?.occurredAtMs ?? null,
      afterAbsoluteOccurredAt: conflictAfter?.absoluteOccurredAt ?? null,
      cachedResponseReleaseHeader: conflictAfter?.responseHeaders?.["x-release-version"] ?? null,
      flipDetected: conflictFlip,
      cause: conflictFlip ? "version_identifier_conflict" : "unexpected-drill-result",
      adjudication: conflictFlip
        ? "稳定 URL 被当作不可变内容缓存，版本切换未产生新标识；浏览器复用旧响应，属于版本标识冲突引发的命中翻转。"
        : "演练未复现预期冲突，需要检查缓存策略或 CDP 分类。",
    },
    {
      resource: "/legend/revalidated.svg",
      resourceLabel: "同 URL + no-cache + ETag 的对照夹具",
      accessOrder: "flip-drill: cold-v1 -> overwrite-same-url-v2 -> same-context-revalidate",
      beforeBehavior: revalidatedBefore?.behavior ?? null,
      afterBehavior: revalidatedAfter?.behavior ?? null,
      validationOutcome: revalidatedAfter?.validationOutcome ?? null,
      afterOccurredAtMs: revalidatedAfter?.occurredAtMs ?? null,
      flipDetected: false,
      cause: null,
      adjudication: controlUpdated
        ? "条件验证检测到 ETag 变化并下载新表示，未发生旧版本命中。"
        : "对照夹具未按预期完成条件更新。",
    },
  ];

  return {
    schemaVersion: 1,
    purpose: "Isolated detector drill; not a release candidate and not used as the observed production page.",
    siteRoot: path.relative(workspaceRoot, siteRoot),
    accessOrder: "cold-v1 -> same-URL content switch -> same browser context revisit",
    findings,
    injectedConflictDetected: conflictFlip,
    correctControlPassed: controlUpdated,
    detectorWorks: conflictFlip && controlUpdated,
    serverEvents,
    visits: [
      { phase: first.phase, durationMs: first.durationMs, records: first.records, clsTotal: first.clsTotal, screenshotPath: first.screenshotPath },
      { phase: afterSwitch.phase, durationMs: afterSwitch.durationMs, records: afterSwitch.records, clsTotal: afterSwitch.clsTotal, screenshotPath: afterSwitch.screenshotPath },
    ],
  };
}
