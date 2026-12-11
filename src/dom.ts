import type {
  MaterialEntry,
  Section,
  TextBlock,
  TextMatch,
  VisibilityCategory,
  VisibilityVerdict,
} from "./model";

export interface TextNodeIndex {
  text: string;
  nodes: Array<{
    node: Text;
    start: number;
    end: number;
  }>;
}

export interface HitRender {
  id: string;
  start: number;
  end: number;
  status: "visible" | "invisible";
  reason: VisibilityCategory | null;
}

const textIndexCache = new WeakMap<Element, TextNodeIndex>();

export function escapeHTML(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderBlockInner(block: TextBlock, hits: HitRender[]): string {
  const relevant = hits
    .filter((hit) => hit.start < block.end && hit.end > block.start)
    .sort((a, b) => a.start - b.start);
  if (relevant.length === 0) return escapeHTML(block.text);

  const parts: string[] = [];
  let cursor = block.start;
  for (const hit of relevant) {
    const segmentStart = Math.max(hit.start, block.start);
    const segmentEnd = Math.min(hit.end, block.end);
    if (segmentStart > cursor) {
      parts.push(escapeHTML(block.text.slice(cursor - block.start, segmentStart - block.start)));
    }
    const reasonAttribute = hit.reason
      ? ` data-hit-reason="${hit.reason}"`
      : "";
    parts.push(
      `<mark class="hit-marker hit-${hit.status}" data-hit-id="${escapeHTML(hit.id)}" data-hit-status="${hit.status}"${reasonAttribute}>${escapeHTML(
        block.text.slice(segmentStart - block.start, segmentEnd - block.start),
      )}</mark>`,
    );
    cursor = Math.max(cursor, segmentEnd);
  }
  if (cursor < block.end) {
    parts.push(escapeHTML(block.text.slice(cursor - block.start)));
  }
  return parts.join("");
}

function renderBlock(block: TextBlock, hits: HitRender[]): string {
  const attrs = [
    `data-block-id="${escapeHTML(block.id)}"`,
    `data-block-role="${block.role}"`,
    `data-block-label="${escapeHTML(block.label)}"`,
    `data-block-start="${block.start}"`,
  ].join(" ");
  const inner = renderBlockInner(block, hits);
  if (block.role === "formula") {
    return `<div class="material-formula-line" ${attrs}><span class="material-formula">${inner}</span></div>`;
  }
  if (block.role === "summary") {
    return `<summary class="material-fold-summary" ${attrs}>${inner}</summary>`;
  }
  return `<p class="material-paragraph" ${attrs}>${inner}</p>`;
}

function renderSection(section: Section, hits: HitRender[]): string {
  switch (section.kind) {
    case "paragraph":
    case "formula":
      return renderBlock(section.block, hits);
    case "fold":
      return `<details class="material-fold" data-section="fold" data-section-label="折叠面板「${escapeHTML(section.title)}」" data-fold-id="${escapeHTML(section.id)}"${section.open ? " open" : ""}>${renderBlock(section.summary, hits)}<div class="material-fold-body">${section.body.map((item) => renderBlock(item, hits)).join("")}</div></details>`;
    case "occluded":
      return `<div class="material-occlusion" data-section="overlay" data-section-label="浮层遮挡区「${escapeHTML(section.title)}」" data-occlusion-id="${escapeHTML(section.id)}"><div class="material-occluded-body">${section.body.map((item) => renderBlock(item, hits)).join("")}</div><div class="material-occluder" data-occluder aria-label="遮挡浮层"></div></div>`;
    case "suppressed":
      return `<div class="material-suppressed material-suppressed-${section.hiddenStyle}" data-section="style" data-section-label="样式隐藏片段「${escapeHTML(section.title)}」" data-hidden-style="${section.hiddenStyle}">${renderBlock(section.block, hits)}</div>`;
  }
}

export function renderEntryMarkup(
  entry: MaterialEntry,
  hits: HitRender[] = [],
  options: { includeHeader?: boolean } = {},
): string {
  const includeHeader = options.includeHeader ?? true;
  const duplicateBadge =
    entry.edgeCase === "duplicate-id"
      ? '<span class="entry-badge entry-badge-warn">重复来源编号</span>'
      : "";
  const edgeBadge =
    entry.edgeCase && entry.edgeCase !== "duplicate-id"
      ? `<span class="entry-badge">边界：${escapeHTML(entry.edgeCase)}</span>`
      : "";
  const header = includeHeader
    ? `<header class="entry-header"><div><div class="entry-kicker">${escapeHTML(entry.sourceId)} · r${entry.revision}</div><h3>${escapeHTML(entry.title)}</h3></div><div class="entry-badges">${edgeBadge}${duplicateBadge}<span class="entry-badge">${entry.text.length} 字符</span></div></header>`
    : "";
  const body =
    entry.sections.length === 0
      ? '<p class="entry-empty" aria-label="空正文"></p>'
      : entry.sections.map((section) => renderSection(section, hits)).join("");
  return `<article class="entry-shell" data-entry-key="${escapeHTML(entry.key)}" data-source-id="${escapeHTML(entry.sourceId)}">${header}<div class="entry-content" data-entry-content>${body}</div></article>`;
}

export function collectTextIndex(root: Element): TextNodeIndex {
  const cached = textIndexCache.get(root);
  if (cached) return cached;

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: TextNodeIndex["nodes"] = [];
  const parts: string[] = [];
  let cursor = 0;
  let current = walker.nextNode();
  while (current) {
    const text = current as Text;
    const value = text.data;
    nodes.push({ node: text, start: cursor, end: cursor + value.length });
    parts.push(value);
    cursor += value.length;
    current = walker.nextNode();
  }
  const index = { text: parts.join(""), nodes };
  textIndexCache.set(root, index);
  return index;
}

function pointAtOffset(
  index: TextNodeIndex,
  offset: number,
  bias: "start" | "end",
): { node: Text; offset: number } | null {
  if (index.nodes.length === 0) return null;
  const bounded = Math.max(0, Math.min(index.text.length, offset));

  for (const item of index.nodes) {
    if (bounded < item.end || (bias === "end" && bounded === item.end)) {
      return { node: item.node, offset: bounded - item.start };
    }
    if (bounded === item.start && bias === "start") {
      return { node: item.node, offset: 0 };
    }
  }
  const last = index.nodes[index.nodes.length - 1];
  if (!last) return null;
  return { node: last.node, offset: last.node.data.length };
}

export function rangeForMatch(
  root: Element,
  match: Pick<TextMatch, "start" | "end">,
  index = collectTextIndex(root),
): Range | null {
  const start = pointAtOffset(index, match.start, "start");
  const end = pointAtOffset(index, match.end, "end");
  if (!start || !end) return null;
  const range = document.createRange();
  range.setStart(start.node, start.offset);
  range.setEnd(end.node, end.offset);
  return range;
}

function closedFoldAncestor(node: Node, stop: Element): HTMLElement | null {
  let current = node.parentElement;
  while (current && current !== stop) {
    if (current instanceof HTMLDetailsElement && !current.open) {
      const summary = current.querySelector(":scope > summary");
      if (!summary?.contains(node)) return current;
    }
    current = current.parentElement;
  }
  return null;
}

function alphaIsZero(color: string): boolean {
  if (color === "transparent") return true;
  const match = color.match(/rgba?\(([^)]+)\)/i);
  if (!match?.[1]) return false;
  const pieces = match[1].split(",").map((piece) => piece.trim());
  if (pieces.length < 4) return false;
  const alpha = Number.parseFloat(pieces[3] as string);
  return Number.isFinite(alpha) && alpha <= 0.01;
}

function styleHidingEvidence(node: Node, stop: Element): string | null {
  let current = node.parentElement;
  while (current && current !== stop) {
    const style = getComputedStyle(current);
    if (current.hidden) return `祖先 <${current.tagName.toLowerCase()}> 设置了 hidden 属性`;
    if (style.display === "none") {
      return `祖先 <${current.tagName.toLowerCase()}> 的 display 为 none`;
    }
    if (style.contentVisibility === "hidden") {
      return `祖先 <${current.tagName.toLowerCase()}> 的 content-visibility 为 hidden`;
    }
    if (style.visibility === "hidden" || style.visibility === "collapse") {
      return `祖先 <${current.tagName.toLowerCase()}> 的 visibility 为 ${style.visibility}`;
    }
    const opacity = Number.parseFloat(style.opacity);
    if (Number.isFinite(opacity) && opacity <= 0.01) {
      return `祖先 <${current.tagName.toLowerCase()}> 的 opacity 为 ${style.opacity}`;
    }
    if (style.clipPath && style.clipPath !== "none") {
      return `祖先 <${current.tagName.toLowerCase()}> 设置了 clip-path: ${style.clipPath}`;
    }
    if (
      style.clip &&
      style.clip !== "auto" &&
      style.clip !== "rect(auto, auto, auto, auto)"
    ) {
      return `祖先 <${current.tagName.toLowerCase()}> 设置了 clip: ${style.clip}`;
    }
    if (
      style.transform &&
      style.transform !== "none" &&
      /scale[XY]?\(\s*0(?:[,\s)]|$)/.test(style.transform)
    ) {
      return `祖先 <${current.tagName.toLowerCase()}> 的 transform 将内容缩放为 0`;
    }
    if (style.fontSize === "0px") {
      return `祖先 <${current.tagName.toLowerCase()}> 的字号为 0`;
    }
    if (alphaIsZero(style.color)) {
      return `祖先 <${current.tagName.toLowerCase()}> 的文字颜色完全透明`;
    }
    current = current.parentElement;
  }
  return null;
}

function elementIsRenderable(element: HTMLElement): boolean {
  const style = getComputedStyle(element);
  return (
    style.display !== "none" &&
    style.visibility !== "hidden" &&
    style.visibility !== "collapse" &&
    Number.parseFloat(style.opacity) > 0.01
  );
}

function findOverlayCoverage(
  root: Element,
  rects: DOMRect[],
): { element: HTMLElement; ratio: number } | null {
  if (rects.length === 0) return null;
  const matchArea = rects.reduce(
    (sum, rect) => sum + Math.max(0, rect.width) * Math.max(0, rect.height),
    0,
  );
  if (matchArea <= 0) return null;

  for (const candidate of root.querySelectorAll<HTMLElement>("[data-occluder]")) {
    if (!elementIsRenderable(candidate)) continue;
    const overlayRect = candidate.getBoundingClientRect();
    if (overlayRect.width <= 0 || overlayRect.height <= 0) continue;
    let intersectionArea = 0;
    for (const rect of rects) {
      const width = Math.max(
        0,
        Math.min(rect.right, overlayRect.right) -
          Math.max(rect.left, overlayRect.left),
      );
      const height = Math.max(
        0,
        Math.min(rect.bottom, overlayRect.bottom) -
          Math.max(rect.top, overlayRect.top),
      );
      intersectionArea += width * height;
    }
    const ratio = intersectionArea / matchArea;
    if (ratio >= 0.35) {
      return { element: candidate, ratio };
    }
  }
  return null;
}

function matchLocation(
  root: Element,
  match: TextMatch,
  index: TextNodeIndex,
  range: Range,
): VisibilityVerdict["location"] {
  const point = pointAtOffset(index, match.start, "start");
  const block = point?.node.parentElement?.closest<HTMLElement>("[data-block-id]");
  const section = block?.closest<HTMLElement>("[data-section-label]");
  const blockId = block?.dataset.blockId ?? "unknown-block";
  const blockOffset = Number(block?.dataset.blockStart ?? 0);
  const rects = Array.from(range.getClientRects());
  const entryRect = root.getBoundingClientRect();
  const fallback = block?.getBoundingClientRect() ?? entryRect;
  const top = rects[0]?.top ?? fallback.top;
  return {
    entryOffsetStart: match.start,
    entryOffsetEnd: match.end,
    blockId,
    blockLabel: block?.dataset.blockLabel ?? "未知正文块",
    section: section?.dataset.sectionLabel ?? "正文",
    offsetInBlock: Math.max(0, match.start - blockOffset),
    relativeTop: Math.round((top - entryRect.top) * 10) / 10,
  };
}

export function adjudicateMatch(
  root: Element,
  match: TextMatch,
  index = collectTextIndex(root),
): VisibilityVerdict {
  const range = rangeForMatch(root, match, index);
  if (!range) {
    return {
      visible: false,
      category: "style-hidden",
      evidence: "命中区间无法映射到实际 DOM 文本节点",
      location: {
        entryOffsetStart: match.start,
        entryOffsetEnd: match.end,
        blockId: "unknown-block",
        blockLabel: "未知正文块",
        section: "正文",
        offsetInBlock: 0,
        relativeTop: 0,
      },
      rectCount: 0,
    };
  }

  const location = matchLocation(root, match, index, range);
  const startPoint = pointAtOffset(index, match.start, "start");
  if (!startPoint) {
    return {
      visible: false,
      category: "style-hidden",
      evidence: "命中起点没有对应的文本节点",
      location,
      rectCount: 0,
    };
  }

  const closedFold = closedFoldAncestor(startPoint.node, root);
  const styleEvidence = styleHidingEvidence(startPoint.node, root);
  const rects = Array.from(range.getClientRects()).filter(
    (rect) => rect.width > 0 && rect.height > 0,
  );

  if (closedFold) {
    const summary = closedFold.querySelector(":scope > summary")?.textContent?.trim();
    return {
      visible: false,
      category: "collapsed-ancestor",
      evidence: `命中位于未展开的折叠面板${summary ? `「${summary}」` : ""}内`,
      location,
      rectCount: rects.length,
    };
  }

  if (styleEvidence) {
    return {
      visible: false,
      category: "style-hidden",
      evidence: styleEvidence,
      location,
      rectCount: rects.length,
    };
  }

  const overlay = findOverlayCoverage(root, rects);
  if (overlay) {
    return {
      visible: false,
      category: "overlay-occluded",
      evidence: `命中文字的约 ${Math.round(overlay.ratio * 100)}% 面积被浮层覆盖`,
      location,
      rectCount: rects.length,
    };
  }

  if (rects.length === 0) {
    return {
      visible: false,
      category: "style-hidden",
      evidence: "浏览器没有为该命中文字生成任何非零布局矩形",
      location,
      rectCount: 0,
    };
  }

  return {
    visible: true,
    category: null,
    evidence: "命中文字已生成非零布局矩形，且未被折叠、样式或浮层阻断",
    location,
    rectCount: rects.length,
  };
}

export function verifyMatchInViewport(
  root: Element,
  match: TextMatch,
  viewport: DOMRect,
): VisibilityVerdict {
  const index = collectTextIndex(root);
  const verdict = adjudicateMatch(root, match, index);
  if (!verdict.visible) return verdict;
  const range = rangeForMatch(root, match, index);
  if (!range) return verdict;
  const rects = Array.from(range.getClientRects()).filter(
    (rect) => rect.width > 0 && rect.height > 0,
  );
  const pointRect = rects.find(
    (rect) =>
      rect.right > viewport.left &&
      rect.left < viewport.right &&
      rect.bottom > viewport.top &&
      rect.top < viewport.bottom,
  );
  if (!pointRect) {
    return {
      ...verdict,
      visible: false,
      category: "style-hidden",
      evidence: "滚动到目标后，命中文字仍不在承载语境视口内",
    };
  }
  return verdict;
}

