import type { CanonNode, LoadedCorpus, SourcePosition } from './types';

// CNML v1 作者模型。token 保留 raw 原文切片，因此 stringify 是无损的，
// 保证“写入-读回-再嵌入”不会改写作者输入。

export type InlineToken =
  | { kind: 'text'; raw: string }
  | { kind: 'escape'; raw: string; char: string }
  | { kind: 'sourceLink'; label: string; url: string; raw: string; loc: SourcePosition }
  | { kind: 'link'; label: string; url: string; raw: string; loc: SourcePosition }
  | { kind: 'ref'; id: string; label: string; raw: string; loc: SourcePosition }
  | { kind: 'edit'; id: string; raw: string; loc: SourcePosition };

export interface Block {
  heading: boolean;
  tokens: InlineToken[];
}

export interface CnDocument {
  blocks: Block[];
}

const REF_ID_RE = /^[A-Za-z0-9-]+$/;

function makeElement(
  tag: string,
  attrs: Record<string, string>,
  children: CanonNode[],
): CanonNode {
  const sorted = Object.entries(attrs).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return { type: 'element', tag, attrs: sorted, children };
}

function text(value: string): CanonNode {
  return { type: 'text', value };
}

function parseInlineLine(line: string, block: number): InlineToken[] {
  const tokens: InlineToken[] = [];
  let i = 0;
  let plainStart = 0;
  const flushPlain = (end: number) => {
    if (end > plainStart) tokens.push({ kind: 'text', raw: line.slice(plainStart, end) });
  };

  while (i < line.length) {
    if (line[i] === '\\' && i + 1 < line.length) {
      flushPlain(i);
      tokens.push({ kind: 'escape', raw: line.slice(i, i + 2), char: line[i + 1] });
      i += 2;
      plainStart = i;
      continue;
    }

    if (line.startsWith('[src:', i)) {
      const close = line.indexOf(']', i + 5);
      const paren = close === -1 ? -1 : close + 1;
      const urlEnd = paren === -1 || line[paren] !== '(' ? -1 : line.indexOf(')', paren + 1);
      if (close > i + 5 && urlEnd > paren + 1) {
        const label = line.slice(i + 5, close);
        const url = line.slice(paren + 1, urlEnd);
        if (url && !/\s/.test(url)) {
          flushPlain(i);
          tokens.push({
            kind: 'sourceLink', label, url,
            raw: line.slice(i, urlEnd + 1),
            loc: { block, start: i, end: urlEnd + 1 },
          });
          i = urlEnd + 1;
          plainStart = i;
          continue;
        }
      }
    }

    if (line[i] === '[') {
      const close = line.indexOf(']', i + 1);
      const paren = close === -1 ? -1 : close + 1;
      const urlEnd = paren === -1 || line[paren] !== '(' ? -1 : line.indexOf(')', paren + 1);
      if (close > i + 1 && urlEnd > paren + 1) {
        const label = line.slice(i + 1, close);
        const url = line.slice(paren + 1, urlEnd);
        if (label && url && !/\s/.test(url)) {
          flushPlain(i);
          tokens.push({
            kind: 'link', label, url,
            raw: line.slice(i, urlEnd + 1),
            loc: { block, start: i, end: urlEnd + 1 },
          });
          i = urlEnd + 1;
          plainStart = i;
          continue;
        }
      }
    }

    if (line.startsWith('{{ref:', i)) {
      const end = line.indexOf('}}', i + 6);
      if (end > -1) {
        const inner = line.slice(i + 6, end);
        const pipe = inner.indexOf('|');
        const id = pipe === -1 ? inner : inner.slice(0, pipe);
        const label = pipe === -1 ? id : inner.slice(pipe + 1);
        if (REF_ID_RE.test(id)) {
          flushPlain(i);
          tokens.push({
            kind: 'ref', id, label: label || id,
            raw: line.slice(i, end + 2),
            loc: { block, start: i, end: end + 2 },
          });
          i = end + 2;
          plainStart = i;
          continue;
        }
      }
    }

    if (line.startsWith('{{edit:', i)) {
      const end = line.indexOf('}}', i + 7);
      if (end > -1) {
        const id = line.slice(i + 7, end);
        if (REF_ID_RE.test(id)) {
          flushPlain(i);
          tokens.push({
            kind: 'edit', id,
            raw: line.slice(i, end + 2),
            loc: { block, start: i, end: end + 2 },
          });
          i = end + 2;
          plainStart = i;
          continue;
        }
      }
    }

    i += 1;
  }
  flushPlain(line.length);
  return tokens;
}

export function parseCnml(body: string): CnDocument {
  const lines = body.split('\n');
  return {
    blocks: lines.map((line, block) => {
      if (line.startsWith('# ')) {
        return { heading: true, tokens: parseInlineLine(line.slice(2), block) };
      }
      return { heading: false, tokens: parseInlineLine(line, block) };
    }),
  };
}

export function stringifyCnml(doc: CnDocument): string {
  return doc.blocks
    .map((block) => `${block.heading ? '# ' : ''}${block.tokens.map((token) => token.raw).join('')}`)
    .join('\n');
}

export function parseAndStringify(body: string): string {
  return stringifyCnml(parseCnml(body));
}

function projectInline(tokens: InlineToken[], corpus: LoadedCorpus | { editsById: Map<string, { text: string }>; fragmentsById: Map<string, unknown> }): CanonNode[] {
  const nodes: CanonNode[] = [];
  for (const token of tokens) {
    switch (token.kind) {
      case 'text':
        nodes.push(text(token.raw));
        break;
      case 'escape':
        nodes.push(text(token.char));
        break;
      case 'sourceLink':
        nodes.push(makeElement('a', {
          class: 'cn-src', href: token.url, target: '_blank', rel: 'noopener noreferrer',
        }, [makeElement('span', { class: 'cn-badge' }, [text('来源')]), text(token.label)]));
        break;
      case 'link':
        nodes.push(makeElement('a', {
          class: 'cn-link', href: token.url, target: '_blank', rel: 'noopener noreferrer',
        }, [text(token.label)]));
        break;
      case 'ref': {
        const missing = !corpus.fragmentsById.has(token.id);
        nodes.push(makeElement('a', {
          class: missing ? 'cn-ref cn-ref-missing' : 'cn-ref',
          href: `#/review/${token.id}`,
          'data-ref-id': token.id,
        }, [text(`↗ ${token.label}`)]));
        break;
      }
      case 'edit': {
        const edit = corpus.editsById.get(token.id);
        if (edit) {
          const editDoc = parseCnml(edit.text);
          const inlineTokens = editDoc.blocks.flatMap((block) => block.tokens);
          nodes.push(makeElement('span', { class: 'cn-edit', 'data-edit-id': token.id }, [
            makeElement('span', { class: 'cn-edit-badge' }, [text('内嵌编辑')]),
            makeElement('span', { class: 'cn-edit-body' }, projectInline(inlineTokens, corpus)),
          ]));
        } else {
          nodes.push(makeElement('span', {
            class: 'cn-edit cn-edit-missing', 'data-edit-id': token.id,
          }, [text(`［缺失编辑片段 ${token.id}］`)]));
        }
        break;
      }
    }
  }
  return nodes;
}

// 片段正文的规范渲染树（根为 div.cn-body），与独立 oracle 的期望树同构。
export function projectFragmentTree(body: string, corpus: LoadedCorpus): CanonNode {
  const doc = parseCnml(body);
  const blocks = doc.blocks.map((block) => {
    if (block.heading) {
      return makeElement('h2', { class: 'cn-heading' }, projectInline(block.tokens, corpus));
    }
    return makeElement('p', { class: 'cn-p' }, projectInline(block.tokens, corpus));
  });
  return makeElement('div', { class: 'cn-body' }, blocks);
}

const BLOCK_TAGS = new Set(['p', 'h2', 'h3', 'div', 'li']);

export function visibleTextFromCanon(root: CanonNode): string {
  let out = '';
  const walk = (node: CanonNode) => {
    if (node.type === 'text') {
      out += node.value;
      return;
    }
    if (node.tag === 'br') {
      out += '\n';
      return;
    }
    for (const child of node.children) walk(child);
    if (BLOCK_TAGS.has(node.tag)) out += '\n';
  };
  walk(root);
  return out.replace(/\n+$/, '');
}

export function byteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

export interface TokenPosition extends SourcePosition {
  id?: string;
  label?: string;
  url?: string;
}

export function collectTokenPositions(body: string): { refs: TokenPosition[]; sourceLinks: TokenPosition[] } {
  const doc = parseCnml(body);
  const refs: TokenPosition[] = [];
  const sourceLinks: TokenPosition[] = [];
  for (const block of doc.blocks) {
    for (const token of block.tokens) {
      if (token.kind === 'ref') refs.push({ ...token.loc, id: token.id });
      if (token.kind === 'sourceLink') sourceLinks.push({ ...token.loc, label: token.label, url: token.url });
    }
  }
  return { refs, sourceLinks };
}

// 旧管线“递归内联 + 逐层加深”的体积复现模型（裁定检测用；生产管线不做内联）。
const REF_TOKEN_RE = /\{\{ref:([A-Za-z0-9-]+)(?:\|([^}]*))?\}\}/g;

export function referenceDepthSeries(
  body: string,
  fragmentsById: Map<string, { body: string }>,
  rounds = 8,
): { series: number[]; growthPct: number; crossedRound: number | null } {
  const expandToDepth = (text: string, depth: number, guard: Set<string>): string =>
    text.replace(REF_TOKEN_RE, (whole, id: string) => {
      const target = fragmentsById.get(id);
      if (depth <= 0 || !target || guard.has(id)) return whole;
      const nextGuard = new Set(guard);
      nextGuard.add(id);
      const inner = expandToDepth(target.body, depth - 1, nextGuard);
      return `〈ref:${id}〉${inner}〈/ref:${id}〉`;
    });
  const series = [byteLength(body)];
  for (let depth = 1; depth <= rounds; depth += 1) {
    series.push(byteLength(expandToDepth(body, depth, new Set())));
  }
  const first = series[0];
  const growthPct = ((series[series.length - 1] - first) / first) * 100;
  let crossedRound: number | null = null;
  for (let r = 1; r < series.length; r += 1) {
    if (((series[r] - first) / first) * 100 > 2) {
      crossedRound = r;
      break;
    }
  }
  return { series, growthPct: Number(growthPct.toFixed(2)), crossedRound };
}

export function stableJson(node: CanonNode): string {
  return JSON.stringify(node);
}
