import { escapeAttr, escapeText } from './entities.js';
import { tokenize, type RawElement, type RawNode } from './tokenizer.js';
import type { SanitizeOptions, SanitizedModel } from './types.js';

const ALLOWED_TAGS = new Set([
  'div',
  'span',
  'p',
  'strong',
  'em',
  'b',
  'i',
  'code',
  'small',
  'mark',
  'abbr',
  'kbd',
  'br',
  'a',
  'button',
  'img',
  'svg',
  'g',
  'path',
  'circle',
  'rect',
  'line',
  'polyline',
  'polygon',
  'title',
  'desc',
]);

const SVG_TAGS = new Set([
  'svg',
  'g',
  'path',
  'circle',
  'rect',
  'line',
  'polyline',
  'polygon',
  'title',
  'desc',
]);

const UNSAFE_VECTOR_TAGS = new Set([
  'foreignobject',
  'use',
  'image',
  'script',
  'animate',
  'animatemotion',
  'animatetransform',
  'set',
  'math',
]);

const GLOBAL_ATTRS = new Set([
  'class',
  'role',
  'aria-label',
  'aria-describedby',
  'aria-hidden',
  'lang',
  'dir',
]);

const DATA_ATTRS = new Set([
  'data-light-id',
  'data-scene-no',
  'data-cue-kind',
]);

const SVG_ATTRS = new Set([
  'viewbox',
  'width',
  'height',
  'x',
  'y',
  'cx',
  'cy',
  'r',
  'rx',
  'ry',
  'x1',
  'x2',
  'y1',
  'y2',
  'd',
  'points',
  'fill',
  'stroke',
  'stroke-width',
  'stroke-linecap',
  'stroke-linejoin',
  'fill-rule',
  'clip-rule',
  'opacity',
  'aria-hidden',
  'focusable',
]);

const SVG_ATTR_CASE: Record<string, string> = {
  viewbox: 'viewBox',
  preserveaspectratio: 'preserveAspectRatio',
  'stroke-width': 'stroke-width',
  'stroke-linecap': 'stroke-linecap',
  'stroke-linejoin': 'stroke-linejoin',
  'fill-rule': 'fill-rule',
  'clip-rule': 'clip-rule',
};

interface CleanElement {
  type: 'element';
  tag: string;
  attrs: Array<[string, string]>;
  children: CleanNode[];
  index: number;
  hidden: boolean;
}

interface CleanText {
  type: 'text';
  text: string;
  index: number;
}

type CleanNode = CleanElement | CleanText;

function attrValue(node: RawElement, name: string): string | null {
  for (let index = node.attrs.length - 1; index >= 0; index -= 1) {
    if (node.attrs[index].name === name) return node.attrs[index].value;
  }
  return null;
}

function hiddenByAttrs(attrs: Array<[string, string]>): boolean {
  for (const [name, value] of attrs) {
    if (name === 'hidden' || name === 'inert') return true;
    if (name === 'aria-hidden' && value.trim().toLowerCase() === 'true') return true;
    if (name === 'class' && /\b(?:hidden|sr-only|invisible)\b/i.test(value)) return true;
  }
  return false;
}

function rawNodeHidden(node: RawElement): boolean {
  return node.attrs.some((attr) => {
    if (attr.name === 'hidden' || attr.name === 'inert') return true;
    if (attr.name === 'aria-hidden' && attr.value.trim().toLowerCase() === 'true') return true;
    if (attr.name === 'class' && /\b(?:hidden|sr-only|invisible)\b/i.test(attr.value)) return true;
    if (attr.name === 'style') {
      const compact = attr.value.toLowerCase().replace(/\s+/g, '');
      return /display:none|visibility:hidden|opacity:0(?:[;\s]|$)|content-visibility:hidden/.test(compact);
    }
    return false;
  });
}

function normalizeLocalHref(value: string, origin?: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith('#')) return trimmed;
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) {
    if (/[\\\u0000-\u001f\s]/.test(trimmed)) return null;
    if (trimmed.split('/').some((part) => part === '..' || part === '.')) return null;
    return trimmed;
  }
  if (origin) {
    try {
      const url = new URL(trimmed, origin);
      if (url.origin !== origin || (url.protocol !== 'http:' && url.protocol !== 'https:')) return null;
      if (/[\\\u0000-\u001f\s]/.test(url.pathname)) return null;
      if (url.pathname.split('/').some((part) => part === '..' || part === '.')) return null;
      return `${url.pathname}${url.search}${url.hash}`;
    } catch {
      return null;
    }
  }
  return null;
}

function safeToken(value: string, fallback: string): string {
  const trimmed = value.trim();
  if (/^[A-Za-z0-9_.:-]{1,96}$/.test(trimmed)) return trimmed;
  return fallback;
}

function deriveFocusToken(node: RawElement, order: number): string {
  const explicit =
    attrValue(node, 'data-cue-focus') ??
    attrValue(node, 'data-reach') ??
    attrValue(node, 'data-reach-id') ??
    attrValue(node, 'data-light-id') ??
    attrValue(node, 'id');
  if (explicit) return safeToken(explicit, `reach-${order}`);
  if (node.tag === 'a') {
    const href = attrValue(node, 'href') ?? '';
    const tail = href.split('/').filter(Boolean).pop();
    if (tail) return safeToken(tail.replace(/\.[a-z0-9]+$/i, ''), `reach-${order}`);
  }
  const kind = attrValue(node, 'data-cue-kind');
  if (kind) return safeToken(kind, `reach-${order}`);
  return `reach-${order}`;
}

function sanitizeAttrs(
  node: RawElement,
  hidden: boolean,
  options: SanitizeOptions,
  order: number,
): Array<[string, string]> {
  const output: Array<[string, string]> = [];
  const focusToken = deriveFocusToken(node, order);
  const reachAttrIndex = node.attrs.findIndex((attr) =>
    ['data-cue-focus', 'data-reach', 'data-reach-id'].includes(attr.name),
  );
  const targetAttrIndex = node.attrs.findIndex((attr) =>
    ['data-cue-target', 'data-hit', 'data-hit-id'].includes(attr.name),
  );
  const tipAttrIndex = node.attrs.findIndex((attr) =>
    ['data-cue-tip', 'data-tip-id'].includes(attr.name),
  );
  const tipTextAttrIndex = node.attrs.findIndex((attr) =>
    ['data-cue-tip-text', 'data-tip-text', 'data-tip'].includes(attr.name),
  );

  const focusCandidate =
    (node.tag === 'a' && normalizeLocalHref(attrValue(node, 'href') ?? '', options.origin) !== null) ||
    node.tag === 'button' ||
    Number.parseInt(attrValue(node, 'tabindex') ?? '-1', 10) >= 0;
  const suppressInteraction = hidden && options.stripHiddenInteractions === true;

  if (focusCandidate && !suppressInteraction) {
    output.push(['data-reach-id', reachAttrIndex >= 0 ? safeToken(node.attrs[reachAttrIndex].value, focusToken) : focusToken]);
    const rawTarget =
      targetAttrIndex >= 0 ? node.attrs[targetAttrIndex].value : attrValue(node, 'data-light-id') ?? focusToken;
    output.push(['data-hit-id', safeToken(rawTarget, focusToken)]);
    output.push(['data-cue-interactive', 'true']);
  }

  if (tipAttrIndex >= 0 && !suppressInteraction && !hidden) {
    const tip = safeToken(node.attrs[tipAttrIndex].value, `tip-${order}`);
    const tipText =
      tipTextAttrIndex >= 0
        ? node.attrs[tipTextAttrIndex].value.trim().slice(0, 280)
        : `提示 ${tip}`;
    if (tipText) {
      output.push(['data-tip-id', tip]);
      output.push(['data-tip-text', tipText]);
    }
  }

  for (const attr of node.attrs) {
    if (output.some(([name]) => name === attr.name)) continue;
    if (GLOBAL_ATTRS.has(attr.name)) {
      if (attr.name === 'class' && !/^[A-Za-z0-9 _.-]{0,180}$/.test(attr.value)) continue;
      output.push([attr.name, attr.value.slice(0, 240)]);
      continue;
    }
    if (DATA_ATTRS.has(attr.name)) {
      output.push([attr.name, attr.value.slice(0, 160)]);
      continue;
    }
    if (attr.name === 'tabindex' && !suppressInteraction && !hidden) {
      const value = Number.parseInt(attr.value, 10);
      if (Number.isFinite(value) && value >= -1 && value <= 32767) output.push(['tabindex', String(value)]);
      continue;
    }
    if (attr.name === 'href' && node.tag === 'a') {
      const href = normalizeLocalHref(attr.value, options.origin);
      if (href) output.push(['href', href]);
      continue;
    }
    if (attr.name === 'src' && node.tag === 'img') {
      const src = normalizeLocalHref(attr.value, options.origin);
      if (src) output.push(['src', src]);
      continue;
    }
    if (node.tag === 'img' && (attr.name === 'alt' || attr.name === 'width' || attr.name === 'height')) {
      const value =
        attr.name === 'alt'
          ? attr.value.slice(0, 240)
          : /^\d{1,5}$/.test(attr.value.trim())
            ? attr.value.trim()
            : '';
      if (value) output.push([attr.name, value]);
      continue;
    }
    if (attr.name === 'type' && node.tag === 'button') {
      output.push(['type', 'button']);
      continue;
    }
    if (node.tag === 'button' && attr.name === 'disabled') {
      output.push(['disabled', '']);
      continue;
    }
    if (SVG_TAGS.has(node.tag) && SVG_ATTRS.has(attr.name)) {
      const mapped = SVG_ATTR_CASE[attr.name] ?? attr.name;
      if (!/[\u0000-\u001f<>]/.test(attr.value)) output.push([mapped, attr.value.slice(0, 360)]);
    }
  }

  if (node.tag === 'button' && !output.some(([name]) => name === 'type')) output.push(['type', 'button']);
  if (hidden) output.push(['hidden', '']);
  return output;
}

function sanitizeNodes(
  nodes: RawNode[],
  ancestorsHidden: boolean,
  options: SanitizeOptions,
  counter: { value: number },
): CleanNode[] {
  const output: CleanNode[] = [];
  for (const node of nodes) {
    if (node.type === 'text') {
      if (node.text) output.push({ type: 'text', text: node.text, index: node.index });
      continue;
    }
    counter.value += 1;
    const order = counter.value;
    const hidden = ancestorsHidden || rawNodeHidden(node);
    if (node.tag === 'script' || node.tag === 'style' || node.tag === 'template') continue;
    if (UNSAFE_VECTOR_TAGS.has(node.tag) && options.stripUnsafeVectors === true) continue;
    if (!ALLOWED_TAGS.has(node.tag)) {
      output.push(...sanitizeNodes(node.children, hidden, options, counter));
      continue;
    }
    const attrs = sanitizeAttrs(node, hidden, options, order);
    const children = sanitizeNodes(node.children, hidden, options, counter);
    output.push({
      type: 'element',
      tag: node.tag,
      attrs,
      children,
      index: node.index,
      hidden: hiddenByAttrs(attrs),
    });
  }
  return output;
}

function serializeNode(node: CleanNode): string {
  if (node.type === 'text') return escapeText(node.text);
  if (node.tag === 'br') return '<br>';
  if (node.tag === 'img') {
    const attrs = node.attrs
      .map(([name, value]) => (value === '' ? ` ${name}` : ` ${name}="${escapeAttr(value)}"`))
      .join('');
    return `<img${attrs}>`;
  }
  const attrs = node.attrs
    .map(([name, value]) => (value === '' ? ` ${name}` : ` ${name}="${escapeAttr(value)}"`))
    .join('');
  return `<${node.tag}${attrs}>${node.children.map(serializeNode).join('')}</${node.tag}>`;
}

function collectModel(nodes: CleanNode[]): {
  focusOrder: string[];
  hitTargets: string[];
  tooltips: string[];
} {
  const focus: Array<{ token: string; tabIndex: number; order: number }> = [];
  const hitTargets: string[] = [];
  const tooltips: string[] = [];
  let order = 0;

  const walk = (list: CleanNode[], hidden: boolean): void => {
    for (const node of list) {
      if (node.type === 'text') continue;
      order += 1;
      const isHidden = hidden || node.hidden;
      if (!isHidden) {
        const reach = node.attrs.find(([name]) => name === 'data-reach-id')?.[1];
        if (reach) {
          const tabIndex = Number.parseInt(node.attrs.find(([name]) => name === 'tabindex')?.[1] ?? '0', 10);
          if (Number.isFinite(tabIndex) && tabIndex >= 0) {
            focus.push({ token: reach, tabIndex, order });
          }
        }
        const hit = node.attrs.find(([name]) => name === 'data-hit-id')?.[1];
        if (hit && !hitTargets.includes(hit)) hitTargets.push(hit);
        const tip = node.attrs.find(([name]) => name === 'data-tip-id')?.[1];
        if (tip && !tooltips.includes(tip)) tooltips.push(tip);
      }
      walk(node.children, isHidden);
    }
  };
  walk(nodes, false);

  focus.sort((left, right) => {
    if (left.tabIndex > 0 && right.tabIndex > 0 && left.tabIndex !== right.tabIndex) return left.tabIndex - right.tabIndex;
    if (left.tabIndex > 0 && right.tabIndex === 0) return -1;
    if (left.tabIndex === 0 && right.tabIndex > 0) return 1;
    return left.order - right.order;
  });

  return {
    focusOrder: focus.map((entry) => entry.token),
    hitTargets,
    tooltips,
  };
}

export function sanitizeSource(source: string, options: SanitizeOptions = {}): SanitizedModel {
  const parsed = tokenize(source);
  const cleaned = sanitizeNodes(parsed.nodes, false, options, { value: 0 });
  const html = cleaned.map(serializeNode).join('');
  const model = collectModel(cleaned);
  return {
    html,
    ...model,
    hasHiddenInteractive:
      /(?:hidden|inert)[^>]*?(?:tabindex|data-reach-id|href=)/i.test(html) ||
      /aria-hidden="true"[^>]*?(?:tabindex|data-reach-id|href=)/i.test(html),
    hasUnsafeVector: /<(?:foreignObject|use|image|math)\b/i.test(source),
  };
}
