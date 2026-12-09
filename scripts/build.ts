import { spawnSync } from "node:child_process";
import { copyFileSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  ensureDir,
  listFilesRecursive,
  pathFromRoot,
  readJson,
  ROOT,
  sha256,
  sha256File,
  writeJson,
  writeText,
} from "../src/util.js";
import { expandQuantity, type CorpusFile } from "../src/core/corpus.js";
import { processFragment } from "../src/core/process.js";
import { escapeHtmlText } from "../src/core/sanitize.js";
import {
  renderCatalogSheet,
  renderOfflineIndex,
  renderSnapshotHtml,
} from "../src/server/render-pages.js";

const corpus = readJson<CorpusFile>(pathFromRoot("data/corpus.json"));
const css = readFileSync(pathFromRoot("src/web/styles.css"), "utf8");

const sourceFiles = listFilesRecursive(pathFromRoot("src")).filter(
  (file) => !file.endsWith("build-info.ts"),
);
const sourceHash = sha256(sourceFiles.map((file) => `${file}:${sha256File(file)}`).join("\n"));
const buildId = `gsb-map-${sourceHash.slice(0, 16)}`;
const builtAt = new Date().toISOString();

writeText(
  pathFromRoot("src/web/build-info.ts"),
  `export const BUILD_ID = ${JSON.stringify(buildId)};\nexport const BUILD_SOURCE_HASH = ${JSON.stringify(sourceHash)};\nexport const BUILT_AT = ${JSON.stringify(builtAt)};\n`,
);

const viteBinary = resolve(ROOT, "node_modules/.bin/vite");
const viteResult = spawnSync(viteBinary, ["build"], {
  cwd: ROOT,
  stdio: "inherit",
  env: { ...process.env, NODE_ENV: "production" },
});
if (viteResult.status !== 0) {
  process.exit(viteResult.status ?? 1);
}

const distDir = pathFromRoot("dist/app");
ensureDir(resolve(distDir, "data"));
ensureDir(resolve(distDir, "snapshots"));
const tripleFragments = expandQuantity(corpus.fragments, "triple");
writeJson(resolve(distDir, "data/render-view.json"), {
  schemaVersion: 1,
  buildId,
  sourceHash,
  builtAt,
  base: corpus.fragments,
  triple: tripleFragments,
});

const indexHtml = readFileSync(resolve(distDir, "index.html"), "utf8");
const scriptSrcs = [...indexHtml.matchAll(/<script\b[^>]*\bsrc="([^"]+)"/g)].map((match) => match[1] ?? "");
const linkHrefs = [...indexHtml.matchAll(/<link\b[^>]*\bhref="([^"]+)"/g)].map((match) => match[1] ?? "");
const entryScript = scriptSrcs.find((path) => path.includes("/assets/index-") && path.endsWith(".js")) ?? "";
const entryCss = linkHrefs.find((path) => path.includes("/assets/index-") && path.endsWith(".css")) ?? "";
const assetFiles = listFilesRecursive(resolve(distDir, "assets")).map((file) => ({
  path: `/${file.slice(distDir.length + 1).replaceAll("\\", "/")}`,
  sha256: sha256File(file),
  size: Number(readFileSync(file).length),
}));

const buildManifest = {
  schemaVersion: 1,
  buildId,
  sourceHash,
  builtAt,
  project: "historical-map-link-release-audit",
  toolchain: {
    node: process.version,
    vite: readJson<{ version: string }>(pathFromRoot("node_modules/vite/package.json")).version,
    typescript: readJson<{ version: string }>(pathFromRoot("node_modules/typescript/package.json")).version,
    playwright: readJson<{ version: string }>(pathFromRoot("node_modules/playwright/package.json")).version,
    express: readJson<{ version: string }>(pathFromRoot("node_modules/express/package.json")).version,
  },
  indexHtmlSha256: sha256(indexHtml),
  entryScript,
  entryCss,
  assets: assetFiles,
  data: {
    renderView: "/data/render-view.json",
    baseFragmentCount: corpus.fragments.length,
    tripleFragmentCount: tripleFragments.length,
  },
};
writeJson(resolve(distDir, "BUILD_MANIFEST.json"), buildManifest);
writeJson(pathFromRoot("artifacts/build-manifest.json"), buildManifest);

for (const batch of corpus.batches) {
  const fragments = corpus.fragments.filter((fragment) => fragment.batchId === batch.id);
  const html = renderSnapshotHtml(batch, fragments, buildId, css);
  writeText(resolve(distDir, "snapshots", `${batch.id}.html`), html);
}
writeJson(resolve(distDir, "snapshots/manifest.json"), {
  buildId,
  snapshots: corpus.batches.map((batch) => `/snapshots/${batch.id}.html`),
});

const comparisonRows = corpus.fragments.map((fragment) => {
  const processed = processFragment(fragment);
  return { fragment, processed };
});
const comparisonCards = comparisonRows
  .map(({ fragment, processed }) => {
    return `<section class="compare-card" data-fragment-id="${escapeHtmlText(fragment.id)}" data-batch="${escapeHtmlText(fragment.batchId)}">
  <header><strong>${escapeHtmlText(fragment.id)}</strong><span>${escapeHtmlText(fragment.batchId)} · ${escapeHtmlText(fragment.sheetNo)}</span><span class="verdict verdict-${processed.attribution.decision}">${processed.attribution.decision}</span></header>
  <div class="compare-grid">
    <div><h4>净化前原始片段（源码转义）</h4><pre>${escapeHtmlText(fragment.richHtml)}</pre><p class="href-raw">raw href: <code>${escapeHtmlText(fragment.rawHref)}</code></p></div>
    <div><h4>净化后实际安全渲染</h4><div class="rendered">${processed.sanitized.html}</div><p class="href-final">final href: <code>${escapeHtmlText(processed.attribution.canonicalHref ?? "—")}</code> · layer=${processed.attribution.landingStepOrder ?? 0} · scope=${processed.attribution.scope}</p></div>
  </div>
</section>`;
  })
  .join("\n");
const comparisonHtml = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>净化前后对照</title><style>
body{margin:0;background:#f6f1e7;color:#182536;font-family:system-ui,"Microsoft YaHei",sans-serif;line-height:1.6}
header{position:sticky;top:0;background:#0d2f52;color:#fff;padding:14px 24px}
main{padding:20px;max-width:1500px;margin:auto}
.compare-card{background:#fffdf8;border:1px solid #d8cbb5;border-radius:14px;margin:16px 0;padding:16px;box-shadow:0 6px 20px rgba(0,0,0,.08)}
.compare-card header{display:flex;gap:12px;align-items:center;border-radius:8px;padding:8px 12px;position:static;margin:-4px -4px 12px}
.verdict{margin-left:auto;padding:2px 10px;border-radius:999px;font-weight:700}
.verdict-release{background:#eaf7ef;color:#1d6f42}.verdict-quarantine{background:#fff4e5;color:#9a5a12}
.compare-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
pre{white-space:pre-wrap;word-break:break-all;background:#f1eadc;border:1px solid #d8cbb5;border-radius:10px;padding:12px;max-height:360px;overflow:auto;font-size:12px}
.rendered{border:1px solid #d8cbb5;border-radius:10px;padding:12px;background:#fff;min-height:120px}
.href-raw,.href-final{font-size:12px;overflow-wrap:anywhere}.link-quarantine{display:inline-block;padding:4px 8px;border:1px dashed #c77724;border-radius:8px;background:#fff4e5;color:#7a3d08;font-weight:700}
@media(max-width:900px){.compare-grid{grid-template-columns:1fr}}
</style></head><body><header><h1>历史地图片段净化前后对照（${corpus.fragments.length} 条）</h1><div>build=${buildId}</div></header><main>${comparisonCards}</main></body></html>`;
writeText(resolve(distDir, "sanitization-comparison.html"), comparisonHtml);
writeText(pathFromRoot("artifacts/sanitization-comparison.html"), comparisonHtml);

const offlineRoot = pathFromRoot("dist/offline-package/map-topic-offline");
ensureDir(resolve(offlineRoot, "catalog/sheets"));
writeText(resolve(offlineRoot, "index.html"), renderOfflineIndex(corpus.fragments, buildId, css));
for (const fragment of corpus.fragments) {
  writeText(
    resolve(offlineRoot, "catalog/sheets", `${fragment.sheetNo}.html`),
    renderCatalogSheet(fragment.sheetNo, fragment, { offline: true }),
  );
}
const offlineManifest = {
  schemaVersion: 1,
  buildId,
  generatedAt: builtAt,
  package: "map-topic-offline",
  entry: "index.html",
  fragmentCount: corpus.fragments.length,
  catalogPageCount: corpus.fragments.length,
  files: listFilesRecursive(offlineRoot).map((file) => ({
    path: file.slice(offlineRoot.length + 1).replaceAll("\\", "/"),
    sha256: sha256File(file),
    size: Number(readFileSync(file).length),
  })),
};
writeJson(resolve(offlineRoot, "manifest.json"), offlineManifest);
const tarResult = spawnSync("tar", ["-C", pathFromRoot("dist/offline-package"), "-czf", pathFromRoot("artifacts/map-topic-offline-package.tar.gz"), "map-topic-offline"], {
  stdio: "inherit",
});
if (tarResult.status !== 0) {
  process.exit(tarResult.status ?? 1);
}
copyFileSync(pathFromRoot("artifacts/map-topic-offline-package.tar.gz"), resolve(distDir, "map-topic-offline-package.tar.gz"));

console.log(`build complete: ${buildId}`);
console.log(`vite entry: ${entryScript}`);
console.log(`dist: ${distDir}`);
console.log(`snapshots: ${corpus.batches.length}; offline tar: artifacts/map-topic-offline-package.tar.gz`);
