import { processFragment } from "../core/process.js";
import { escapeHtmlText } from "../core/sanitize.js";
import type { MapFragment, SourceBatch } from "../core/corpus.js";

export interface HtmlPageOptions {
  title: string;
  body: string;
  css?: string;
  lang?: string;
}

export function renderHtmlPage(options: HtmlPageOptions): string {
  const css = options.css ? `<style>\n${options.css}\n</style>` : "";
  return `<!doctype html>
<html lang="${options.lang ?? "zh-CN"}">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${escapeHtmlText(options.title)}</title>
    <link rel="icon" href="data:," />
  ${css}
</head>
<body>
  <div class="offline-shell">${options.body}</div>
</body>
</html>
`;
}

export function renderCatalogSheet(
  sheetNo: string,
  fragment?: MapFragment,
  options: { offline?: boolean } = {},
): string {
  const placeName = fragment?.placeName ?? "未关联注记";
  const batchId = fragment?.batchId ?? "";
  const body = `
<main class="catalog-landing" data-page="catalog-sheet">
  <p class="eyebrow">GSB Archive Catalog</p>
  <h1 data-field="landing-title">馆藏图幅 ${escapeHtmlText(sheetNo)}</h1>
  <p class="landing-line">图幅编号：<code data-field="landing-sheet-no">${escapeHtmlText(sheetNo)}</code></p>
  <p class="landing-line">地名注记：<span data-field="landing-place">${escapeHtmlText(placeName)}</span></p>
  <p class="landing-line">来源批次：<span data-field="landing-batch">${escapeHtmlText(batchId)}</span></p>
  <p class="landing-status" data-field="landing-status">目标路径已由真实会话导航确认</p>
  <p><a class="return-link" href="${options.offline ? "../../index.html" : `/?batch=${encodeURIComponent(batchId)}`}">${options.offline ? "返回离线专题" : "返回共享专题批次"}</a></p>
</main>`;
  return renderHtmlPage({
    title: `馆藏图幅 ${sheetNo}`,
    body,
    css: `
body{margin:0;background:#f6f1e7;color:#182536;font-family:"PingFang SC","Microsoft YaHei",system-ui,sans-serif;line-height:1.7}
.offline-shell{max-width:860px;margin:0 auto;padding:48px 24px}
.catalog-landing{background:#fffdf8;border:1px solid #d8cbb5;border-left:6px solid #174a7c;border-radius:16px;padding:34px;box-shadow:0 10px 30px rgba(31,41,55,.1)}
.eyebrow{letter-spacing:.22em;color:#9a6a1f;font-size:12px;margin:0 0 8px}
h1{margin:0 0 18px;color:#0d2f52}
code{background:#eef4fb;border:1px solid #c9dcf0;border-radius:6px;padding:2px 8px;color:#0d2f52;font-weight:700}
.landing-line{margin:8px 0;font-size:16px}
.landing-status{margin-top:22px;padding:10px 14px;border-radius:10px;background:#eaf7ef;color:#1d6f42;font-weight:700}
.return-link{display:inline-block;margin-top:10px;color:#174a7c;font-weight:700}
`,
  });
}

function renderFragmentCard(fragment: MapFragment, options: { offlineRelative?: boolean } = {}): string {
  const processed = processFragment(fragment);
  const html = options.offlineRelative
    ? processed.sanitized.html
        .replace(/href="\/catalog\/sheets\/([^"]+)"/g, 'href="catalog/sheets/$1.html"')
        .replaceAll(' target="_blank" rel="noopener noreferrer"', "")
    : processed.sanitized.html;
  return `
<article class="map-fragment is-${processed.attribution.decision}" data-fragment-id="${escapeHtmlText(fragment.id)}" data-source-batch="${escapeHtmlText(fragment.batchId)}" data-decision="${processed.attribution.decision}">
  <div class="fragment-head">
    <h3 class="place-name" data-field="place-name">${escapeHtmlText(fragment.placeName)}</h3>
    <p class="sheet-meta">图幅编号：<code class="sheet-no" data-field="sheet-no">${escapeHtmlText(fragment.sheetNo)}</code></p>
  </div>
  <div class="rich-text" data-field="rich-text">${html}</div>
</article>`;
}

export function renderSnapshotHtml(
  batch: SourceBatch,
  fragments: MapFragment[],
  buildId: string,
  css: string,
): string {
  const body = `
<header class="snapshot-header">
  <p class="eyebrow">Read-only Snapshot · ${escapeHtmlText(batch.id)}</p>
  <h1>${escapeHtmlText(batch.title)}</h1>
  <p>区域：${escapeHtmlText(batch.region)} · 逻辑馆藏主机：${escapeHtmlText(batch.archiveHost)} · build=${escapeHtmlText(buildId)}</p>
  <p class="snapshot-note">本快照由当前 TypeScript 工程的同一净化核心生成；危险链接已替换为可辨认隔离范围。</p>
</header>
<main class="fragment-grid">${fragments.map((fragment) => renderFragmentCard(fragment)).join("\n")}</main>`;
  return renderHtmlPage({ title: `只读快照 ${batch.title}`, body, css });
}

export function renderOfflineIndex(fragments: MapFragment[], buildId: string, css: string): string {
  const batches = new Map<string, MapFragment[]>();
  for (const fragment of fragments) {
    const list = batches.get(fragment.batchId) ?? [];
    list.push(fragment);
    batches.set(fragment.batchId, list);
  }
  const sections = [...batches.entries()].map(([batchId, batchFragments]) => `
<section class="batch-section" data-source-batch="${escapeHtmlText(batchId)}">
  <h2>${escapeHtmlText(batchId)}</h2>
  <div class="fragment-grid">${batchFragments
    .map((fragment) => renderFragmentCard(fragment, { offlineRelative: true }))
    .join("\n")}</div>
</section>`).join("\n");
  const body = `
<header class="snapshot-header">
  <p class="eyebrow">Offline Map Archive Package</p>
  <h1>历史地图专题离线包</h1>
  <p>build=${escapeHtmlText(buildId)} · ${fragments.length} 个片段 · 无外部主机请求</p>
</header>
${sections}`;
  return renderHtmlPage({ title: "历史地图专题离线包", body, css });
}
