import type { ContentBlock, ListBlock, ListItem, Manuscript } from "./types.js";
import {
  canonicalWebUrl,
  escapeHtml,
  safeInternalHref,
  svgDataUri,
} from "./security.js";

const CSP = [
  "default-src 'none'",
  "style-src 'self'",
  "img-src data:",
  "script-src 'none'",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ");

export interface RenderContext {
  buildId: string;
  publicationId: string;
  cssHref: string;
}

export function renderManuscriptPage(
  manuscript: Manuscript,
  context: RenderContext,
): string {
  const nav = renderLinks(manuscript);
  const content = manuscript.blocks.map(renderBlock).join("\n");
  return `<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="referrer" content="no-referrer">
    <meta http-equiv="Content-Security-Policy" content="${escapeHtml(CSP)}">
    <meta name="publish-build-id" content="${escapeHtml(context.buildId)}">
    <meta name="publish-page-id" content="${escapeHtml(context.publicationId)}">
    <title>${escapeHtml(manuscript.title)}</title>
    <link rel="stylesheet" href="${escapeHtml(context.cssHref)}">
  </head>
  <body>
    <main>
      <article class="document" aria-labelledby="document-title">
        <h1 id="document-title">${escapeHtml(manuscript.title)}</h1>
        <p class="summary">${escapeHtml(manuscript.summary)}</p>
        ${nav}
        ${content}
      </article>
    </main>
  </body>
</html>
`;
}

function renderBlock(block: ContentBlock): string {
  switch (block.type) {
    case "heading":
      return `<h${block.level} id="${escapeHtml(block.id)}" class="anchor-target">${escapeHtml(block.text)}</h${block.level}>`;
    case "paragraph":
      return `<p id="${escapeHtml(block.id)}">${escapeHtml(block.text)}</p>`;
    case "image":
      return `<figure class="figure" id="${escapeHtml(block.id)}">
  <img src="${escapeHtml(svgDataUri(block.color, block.alt || "图片"))}" alt="${escapeHtml(block.alt)}" width="640" height="360">
  <figcaption>${escapeHtml(block.caption)}</figcaption>
</figure>`;
    case "list":
      return renderList(block, "content-list");
    case "control":
      return `<button class="custom-control" type="button" id="${escapeHtml(block.id)}" aria-label="${escapeHtml(block.label)}" aria-describedby="${escapeHtml(block.id)}-description">
  <span aria-hidden="true">${escapeHtml(block.label.trim() || "控件")}</span>
</button>
<span class="control-description" id="${escapeHtml(block.id)}-description">${escapeHtml(block.description)}</span>`;
  }
}

function renderList(list: ListBlock, className: string): string {
  const tag = list.ordered ? "ol" : "ul";
  return `<${tag} class="${className}" id="${escapeHtml(list.id)}">
${list.items.map((item) => renderListItem(item)).join("\n")}
</${tag}>`;
}

function renderListItem(item: ListItem): string {
  const nested = item.children?.length
    ? `\n<ul class="nested-list">\n${item.children.map(renderListItem).join("\n")}\n</ul>`
    : "";
  return `<li id="${escapeHtml(item.id)}">${escapeHtml(item.text)}${nested}</li>`;
}

function renderLinks(manuscript: Manuscript): string {
  if (manuscript.links.length === 0) {
    return "";
  }
  const links = manuscript.links.map((link) => {
    if (link.kind === "internal") {
      return `<a class="source-link" data-link-id="${escapeHtml(link.id)}" data-link-kind="internal" href="${escapeHtml(safeInternalHref(link.href))}">${escapeHtml(link.label)}</a>`;
    }
    const canonical = canonicalWebUrl(link.href);
    return `<a class="source-link" data-link-id="${escapeHtml(link.id)}" data-link-kind="external" href="${escapeHtml(canonical ?? "#invalid-external")}" rel="noopener noreferrer">${escapeHtml(link.label)}</a>`;
  });
  return `<nav class="links" aria-label="来源与站内导航">
<span class="links-label">来源与站内导航</span>
${links.join("\n")}
</nav>`;
}

export function renderLandingPage(
  buildId: string,
  pages: Array<{ manuscriptId: string; title: string; path: string }>,
  cssHref: string,
): string {
  return `<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="referrer" content="no-referrer">
    <meta http-equiv="Content-Security-Policy" content="${escapeHtml(CSP)}">
    <meta name="publish-build-id" content="${escapeHtml(buildId)}">
    <title>无障碍内容发布台</title>
    <link rel="stylesheet" href="${escapeHtml(cssHref)}">
  </head>
  <body>
    <main>
      <h1>无障碍内容发布台</h1>
      <p>本目录由当前工程构建生成，构建标识为 <code>${escapeHtml(buildId.slice(0, 16))}</code>。</p>
      <ul>
${pages.map((page) => `        <li><a href="${escapeHtml(page.path)}">${escapeHtml(page.title)}</a> <small>${escapeHtml(page.manuscriptId)}</small></li>`).join("\n")}
      </ul>
    </main>
  </body>
</html>
`;
}
