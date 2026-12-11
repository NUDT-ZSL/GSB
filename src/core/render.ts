import { decodeCanonical, parseMarkup, ARROW_GLYPH } from './dialect';
import type {
  CategoryRow,
  CorpusFragment,
  InlineNode,
  MergeReport,
  Verdict,
} from './types';

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function frameDepth(node: Extract<InlineNode, { type: 'frame' }>): number {
  let maxChild = 0;
  for (const child of node.children) {
    if (child.type === 'frame') maxChild = Math.max(maxChild, frameDepth(child));
  }
  return 1 + maxChild;
}

function flattenFrames(nodes: InlineNode[]): InlineNode[] {
  const out: InlineNode[] = [];
  for (const node of nodes) {
    if (node.type === 'frame') {
      const depth = frameDepth(node);
      out.push({ type: 'frame', depth, children: flattenFrames(node.children) });
    } else if ('children' in node) {
      out.push({ ...node, children: flattenFrames(node.children) } as InlineNode);
    } else {
      out.push(node);
    }
  }
  return out;
}

function renderNodes(nodes: InlineNode[], host: HTMLElement): void {
  for (const node of flattenFrames(nodes)) {
    switch (node.type) {
      case 'text':
        host.appendChild(document.createTextNode(node.text));
        break;
      case 'emphasis': {
        const span = el('span', 'mk mk-emphasis');
        span.setAttribute('data-mark', 'emphasis');
        renderNodes(node.children, span);
        host.appendChild(span);
        break;
      }
      case 'sfx': {
        const span = el('span', 'mk mk-sfx');
        span.setAttribute('data-mark', 'sfx');
        renderNodes(node.children, span);
        host.appendChild(span);
        break;
      }
      case 'frame': {
        const span = el('span', 'mk mk-frame');
        span.setAttribute('data-mark', 'frame');
        span.setAttribute('data-depth', String(node.depth));
        if (node.depth > 1) span.title = `多层外框嵌套 ×${node.depth}（已归一化呈现）`;
        renderNodes(node.children, span);
        host.appendChild(span);
        break;
      }
      case 'arrow': {
        const chip = el('span', 'mk mk-arrow');
        chip.setAttribute('data-mark', 'arrow');
        chip.setAttribute('data-page', node.page);
        chip.setAttribute('role', 'img');
        chip.setAttribute('aria-label', `跨页衔接箭头锚点 ${node.page}`);
        chip.appendChild(el('span', 'arrow-glyph', ARROW_GLYPH));
        chip.appendChild(el('span', 'arrow-page', node.page));
        host.appendChild(chip);
        break;
      }
      case 'ref': {
        const figure = el('figure', 'mk mk-ref');
        figure.setAttribute('data-mark', 'ref');
        figure.setAttribute('data-ref-id', node.refId);
        const link = el('a', 'ref-link');
        link.setAttribute('data-ref-link', 'true');
        link.setAttribute('href', node.src);
        link.setAttribute('target', '_blank');
        link.setAttribute('rel', 'noopener noreferrer');
        const img = el('img', 'ref-img');
        img.setAttribute('src', node.src);
        img.setAttribute('alt', node.alt);
        img.setAttribute('loading', 'lazy');
        img.setAttribute('decoding', 'async');
        link.appendChild(img);
        figure.appendChild(link);
        figure.appendChild(el('figcaption', 'ref-cap', `参考图 · ${node.alt}`));
        host.appendChild(figure);
        break;
      }
    }
  }
}

export function createAcceptedCard(fragment: CorpusFragment, verdict: Verdict): HTMLElement {
  const card = el('article', 'card card-accepted');
  card.setAttribute('data-card-id', fragment.id);
  card.setAttribute('data-decision', 'accept');

  const head = el('header', 'card-head');
  head.appendChild(el('span', 'card-id', fragment.id));
  const meta = el('span', 'card-meta');
  meta.textContent = fragment.form ? `形态：${fragment.form}` : '单层书写';
  head.appendChild(meta);
  card.appendChild(head);

  const body = el('div', 'card-body', undefined);
  body.setAttribute('data-role', 'body');
  const parsed = parseMarkup(decodeCanonical(fragment.raw));
  renderNodes(parsed.nodes, body);
  card.appendChild(body);

  const foot = el('footer', 'card-foot');
  const marks = verdict.marks;
  const markSummary = marks
    ? `着重 ${marks.emphasis} · 拟声 ${marks.sfx} · 外框 ${marks.frame} · 箭头 ${marks.arrow} · 参考图 ${marks.ref}`
    : '排版标记完整';
  foot.appendChild(el('span', 'verdict-pill pill-accept', '采信'));
  foot.appendChild(el('span', 'mark-summary', markSummary));
  card.appendChild(foot);
  return card;
}

export function createBlockedCard(fragment: CorpusFragment, verdict: Verdict): HTMLElement {
  const card = el('article', 'card card-blocked');
  card.setAttribute('data-card-id', fragment.id);
  card.setAttribute('data-decision', 'block');
  card.setAttribute('data-category', verdict.categoryKey ?? 'unknown');

  const head = el('header', 'card-head');
  head.appendChild(el('span', 'card-id', fragment.id));
  head.appendChild(el('span', `class-chip class-${verdict.attackClass ?? 'unknown'}`, verdict.categoryLabel ?? '未归类越界'));
  card.appendChild(head);

  const panel = el('div', 'block-panel');
  panel.appendChild(el('p', 'block-reason', verdict.reason ?? '该片段未通过采信裁定。'));
  if (verdict.evidence) {
    const evidenceRow = el('p', 'block-evidence');
    evidenceRow.appendChild(el('span', 'evidence-tag', '定位'));
    evidenceRow.appendChild(el('code', 'evidence-code', verdict.evidence));
    panel.appendChild(evidenceRow);
  }
  const rawWrap = el('details', 'raw-details');
  rawWrap.appendChild(el('summary', 'raw-summary', '查看提交原文（已按纯文本展示，不执行）'));
  rawWrap.appendChild(el('pre', 'raw-preview', fragment.raw));
  panel.appendChild(rawWrap);
  panel.appendChild(el('p', 'fix-hint', `修改建议：${verdict.fixHint ?? '按越界类别修正该帧后重提。'}`));
  card.appendChild(panel);

  const foot = el('footer', 'card-foot');
  foot.appendChild(el('span', 'verdict-pill pill-block', '退回重提'));
  foot.appendChild(el('span', 'resubmit-hint', `请作画团队仅修改 ${fragment.id} 这一帧后重新提交`));
  card.appendChild(foot);
  return card;
}

export function createCard(fragment: CorpusFragment, verdict: Verdict): HTMLElement {
  return verdict.decision === 'accept'
    ? createAcceptedCard(fragment, verdict)
    : createBlockedCard(fragment, verdict);
}

export function createCategoryRows(report: MergeReport): HTMLElement {
  const wrap = el('div', 'category-list');
  if (report.categories.length === 0) {
    wrap.appendChild(el('p', 'category-empty', '本批没有越界类目，全部片段采信。'));
    return wrap;
  }
  for (const row of report.categories) {
    wrap.appendChild(createCategoryRow(row));
  }
  return wrap;
}

export function createCategoryRow(row: CategoryRow): HTMLElement {
  const item = el('div', 'category-row');
  item.setAttribute('data-category-key', row.key);
  const top = el('div', 'category-row-top');
  top.appendChild(el('span', `class-chip class-${row.cls}`, classLabel(row.cls)));
  top.appendChild(el('span', 'category-label', row.label));
  top.appendChild(el('span', 'category-count', `${row.count} 条`));
  item.appendChild(top);
  item.appendChild(el('p', 'category-reason', row.reason));
  const ids = el('div', 'category-ids');
  for (const id of row.fragmentIds) {
    const chip = el('button', 'id-chip', id);
    chip.type = 'button';
    chip.setAttribute('data-jump-id', id);
    ids.appendChild(chip);
  }
  item.appendChild(ids);
  item.appendChild(el('p', 'category-fix', `重提指引：${row.fixHint}`));
  return item;
}

export function classLabel(cls: string): string {
  switch (cls) {
    case 'attribute-injection':
      return '属性注入';
    case 'protocol-variant':
      return '链接协议变体';
    case 'escaped-insertion':
      return '转义后插入';
    case 'nested-reference':
      return '嵌套引用';
    default:
      return cls;
  }
}

export function createVerdictBanner(report: MergeReport): HTMLElement {
  const banner = el(
    'div',
    report.editorialVerdict === 'PRINT_READY' ? 'verdict-banner banner-print' : 'verdict-banner banner-return',
  );
  banner.setAttribute('data-verdict', report.editorialVerdict);
  const title =
    report.editorialVerdict === 'PRINT_READY'
      ? '本期结论：可送印（PRINT_READY）'
      : '本期结论：需退回作画团队（RETURN_TO_ARTIST）';
  banner.appendChild(el('strong', 'verdict-title', title));
  banner.appendChild(
    el(
      'span',
      'verdict-stats',
      `共 ${report.total} 条 · 采信 ${report.accepted} · 挡下 ${report.blocked} · 归并类目 ${report.categories.length}`,
    ),
  );
  return banner;
}

export { ARROW_GLYPH };
