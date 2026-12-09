import { normalizeSvg } from "./svg.js";
import { sanitizeSvg } from "./sanitize.js";
import type {
  FragmentAnchor,
  PosterFragment,
  TextBlock,
  TextRunBaseline,
} from "./types.js";
import { escapeHtml } from "./util.js";

export interface PageTokens {
  releaseToken: string;
  pagePaths: string[];
  svgAlias: (fragmentId: string, id: string) => string;
  fragmentAliases: Map<string, string>;
  blockAliases: Map<string, string>;
  anchorAliases: Map<string, string>;
  targetAliases: Map<string, string>;
  targetFragments: Map<string, number>;
  fragmentPages: Map<string, number>;
}

interface PageBuildInput {
  fragments: PosterFragment[];
  allFragments: PosterFragment[];
  tokens: PageTokens;
  pageIndex: number;
  pageCount: number;
  editor?: boolean;
}

const PAGE_CSS = `
:root {
  color-scheme: light;
  --ink: #17202a;
  --muted: #52606d;
  --paper: #ffffff;
  --wash: #eef2f5;
  --line: #cbd5df;
  --accent: #0b6e75;
  --accent-soft: #e3f2f1;
  font-family: "Liberation Sans", Arial, Helvetica, sans-serif;
}
* { box-sizing: border-box; }
html { background: var(--wash); }
body {
  margin: 0;
  color: var(--ink);
  background:
    linear-gradient(180deg, #f7f9fb 0, #e9eff3 340px, #eef2f5 100%);
}
.masthead {
  padding: 14px 20px 10px;
  border-bottom: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.94);
}
.masthead-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
}
.masthead h1 {
  margin: 0;
  font-size: clamp(20px, 2.2vw, 30px);
  letter-spacing: -0.02em;
}
.masthead p {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: 13px;
}
.toc {
  display: flex;
  gap: 8px;
  margin-top: 9px;
  padding: 3px 0 1px;
  overflow-x: auto;
  white-space: nowrap;
  scrollbar-width: thin;
}
.toc a {
  flex: 0 0 auto;
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--accent);
  background: var(--paper);
  font-size: 12px;
  text-decoration: none;
}
.poster-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  padding: 14px 20px 24px;
  max-width: 1440px;
  margin: 0 auto;
}
@media (max-width: 1060px) {
  .poster-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 700px) {
  .poster-grid { grid-template-columns: 1fr; padding: 10px; }
}
.fragment {
  min-width: 0;
  padding: 11px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--paper);
  box-shadow: 0 8px 22px rgba(20, 36, 50, 0.07);
  scroll-margin-top: 14px;
}
.fragment h2 {
  min-height: 20px;
  margin: 0 0 7px;
  overflow: hidden;
  color: var(--ink);
  font-size: 14px;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fragment-stage {
  position: relative;
  width: 100%;
  aspect-ratio: 4 / 3;
  overflow: hidden;
  border: 1px solid #dbe3e9;
  border-radius: 8px;
  background:
    linear-gradient(90deg, rgba(11, 110, 117, 0.035) 1px, transparent 1px),
    linear-gradient(rgba(11, 110, 117, 0.035) 1px, transparent 1px),
    #fbfcfd;
  background-size: 20px 20px;
  container-type: inline-size;
}
.fragment-stage > svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  overflow: hidden;
}
.text-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
.text-block {
  position: absolute;
  left: calc(var(--x) * 0.25cqw);
  top: calc(var(--y) * 0.25cqw);
  width: calc(var(--w) * 0.25cqw);
  height: calc(var(--h) * 0.25cqw);
  overflow: hidden;
  transform: scale(var(--block-scale, 1));
  transform-origin: top left;
  color: var(--ink);
  font-size: calc(var(--fs) * 0.25cqw);
  line-height: calc(var(--lh) * 0.25cqw);
  overflow-wrap: anywhere;
}
.text-block.formula {
  font-family: "Liberation Serif", "DejaVu Serif", serif;
  font-weight: 600;
}
.text-block.footnote {
  padding: 0.08em 0.2em;
  border-left: 2px solid var(--accent);
  background: rgba(227, 242, 241, 0.72);
  color: #34444f;
}
.run.super, .run.sub { font-size: 0.72em; line-height: 0; }
.run.super { vertical-align: super; }
.run.sub { vertical-align: sub; }
.fragment-links {
  display: flex;
  gap: 7px;
  align-items: center;
  height: 20px;
  margin-top: 7px;
  overflow: hidden;
  white-space: nowrap;
}
.fragment-links a {
  color: var(--accent);
  font-size: 11px;
  text-decoration: none;
}
.pager {
  display: flex;
  justify-content: center;
  gap: 16px;
  padding: 0 20px 26px;
  color: var(--muted);
  font-size: 12px;
}
.pager a { color: var(--accent); text-decoration: none; }
.noscript-note { display: none; }
`;

function blockStyle(block: TextBlock): string {
  return [
    `--x:${block.x}`,
    `--y:${block.y}`,
    `--w:${block.width}`,
    `--h:${block.height}`,
    `--fs:${block.fontSize}`,
    `--lh:${block.lineHeight}`,
    `--block-scale:${block.scale ?? 1}`,
  ].join(";");
}

function baselineClass(baseline: TextRunBaseline | undefined): string {
  return baseline === "super"
    ? " run super"
    : baseline === "sub"
      ? " run sub"
      : "";
}

function renderBlock(block: TextBlock, id: string, editor: boolean): string {
  const runs = block.runs
    .map(
      (run) =>
        `<span class="run${baselineClass(run.baseline)}">${escapeHtml(run.text)}</span>`,
    )
    .join("");
  return `<div id="${escapeHtml(id)}" class="text-block ${escapeHtml(block.kind)}" style="${blockStyle(block)}"${editor ? "" : ` aria-label="${escapeHtml(block.kind)} text block"`}>${runs}</div>`;
}

function targetAlias(
  tokens: PageTokens,
  target: string,
  editor: boolean,
): string {
  return editor ? target : tokens.targetAliases.get(target) ?? target;
}

function targetHref(
  tokens: PageTokens,
  target: string,
  pageIndex: number,
  editor: boolean,
): string {
  if (editor) {
    return `#${target}`;
  }
  const alias = targetAlias(tokens, target, editor);
  const targetPage = tokens.targetFragments.get(target);
  if (targetPage === undefined || targetPage === pageIndex) {
    return `#${alias}`;
  }
  return `${tokens.pagePaths[targetPage] ?? "/index.html"}#${alias}`;
}

function renderAnchor(
  anchor: FragmentAnchor,
  tokens: PageTokens,
  pageIndex: number,
  editor: boolean,
): string {
  const id = editor
    ? anchor.id
    : tokens.anchorAliases.get(anchor.id) ?? anchor.id;
  return `<a id="${escapeHtml(id)}" href="${escapeHtml(targetHref(tokens, anchor.target, pageIndex, editor))}">${escapeHtml(anchor.label)}</a>`;
}

function pageUrl(tokens: PageTokens, pageIndex: number): string {
  return tokens.pagePaths[pageIndex] ?? "/index.html";
}

function renderFragment(
  fragment: PosterFragment,
  tokens: PageTokens,
  allFragments: PosterFragment[],
  pageIndex: number,
  editor: boolean,
): string {
  const fragmentId = editor
    ? fragment.id
    : tokens.fragmentAliases.get(fragment.id) ?? fragment.id;
  const headingId = editor
    ? `${fragment.id}-title`
    : `${fragmentId}-title`;
  const svg = editor
    ? normalizeSvg(fragment.svg)
    : sanitizeSvg(fragment.svg, (id) => tokens.svgAlias(fragment.id, id));
  const blocks = fragment.blocks
    .map((block, index) => {
      const id = editor
        ? block.id
        : tokens.blockAliases.get(block.id) ?? `b-${index}`;
      return renderBlock(block, id, editor);
    })
    .join("");
  const anchors = fragment.anchors
    .map((anchor) => renderAnchor(anchor, tokens, pageIndex, editor))
    .join("");
  const title = escapeHtml(fragment.title);
  return `<section class="fragment" id="${escapeHtml(fragmentId)}" aria-labelledby="${escapeHtml(headingId)}"><h2 id="${escapeHtml(headingId)}">${title}</h2><div class="fragment-stage">${svg}<div class="text-layer">${blocks}</div></div><nav class="fragment-links" aria-label="fragment links">${anchors}</nav></section>`;
}

function renderToc(
  fragments: PosterFragment[],
  tokens: PageTokens,
  editor: boolean,
): string {
  return fragments
    .map((fragment) => {
      const alias = editor
        ? fragment.id
        : tokens.fragmentAliases.get(fragment.id) ?? fragment.id;
      return `<a href="#${escapeHtml(alias)}">${escapeHtml(fragment.title)}</a>`;
    })
    .join("");
}

export function buildPage(input: PageBuildInput): string {
  const { fragments, allFragments, tokens, pageIndex, pageCount, editor } =
    input;
  const toc = renderToc(fragments, tokens, editor ?? false);
  const cards = fragments
    .map((fragment) =>
      renderFragment(
        fragment,
        tokens,
        allFragments,
        pageIndex,
        editor ?? false,
      ),
    )
    .join("");
  const previousPage = pageIndex > 0 ? pageIndex - 1 : undefined;
  const nextPage = pageIndex + 1 < pageCount ? pageIndex + 1 : undefined;
  const editorMarker = editor ? "内容审校视图" : `共享页 ${pageIndex + 1}/${pageCount}`;
  const pager = editor
    ? ""
    : `<footer class="pager">${previousPage !== undefined ? `<a href="${pageUrl(tokens, previousPage)}">上一页</a>` : ""}<span>${pageIndex + 1} / ${pageCount}</span>${nextPage !== undefined ? `<a href="${pageUrl(tokens, nextPage)}">下一页</a>` : ""}</footer>`;
  const csp = editor
    ? ""
    : `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">`;
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
${csp}
<meta name="release-token" content="${escapeHtml(tokens.releaseToken)}">
<meta name="referrer" content="no-referrer">
<title>研究海报共享片段</title>
<style>${PAGE_CSS}</style>
</head>
<body>
<header class="masthead">
  <div class="masthead-row"><div><h1>研究海报共享片段</h1><p>静态审核视图 · ${escapeHtml(editorMarker)}</p></div><strong>${fragments.length} 个片段</strong></div>
  <nav class="toc" aria-label="本页片段目录">${toc}</nav>
</header>
<main class="poster-grid">${cards}</main>
${pager}
</body>
</html>`;
}
