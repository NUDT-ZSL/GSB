import type { CategoryCode, Reason } from './types';

const MAX_EVIDENCE = 80;

function clipEvidence(value: string): string {
  const normalized = value.replace(/[\x00-\x1f\x7f-\x9f]/g, (ch) => {
    const code = ch.charCodeAt(0).toString(16).padStart(2, '0').toUpperCase();
    return `⟨U+${code}⟩`;
  });
  return normalized.length > MAX_EVIDENCE ? `${normalized.slice(0, MAX_EVIDENCE)}…` : normalized;
}

function makeReason(
  category: CategoryCode,
  field: string,
  message: string,
  evidence: string,
): Reason {
  return { category, field, message, evidence: clipEvidence(evidence) };
}

const DANGEROUS_TAG_NAMES = new Set([
  'script', 'iframe', 'object', 'embed', 'img', 'video', 'audio', 'source', 'svg', 'math',
  'form', 'input', 'button', 'textarea', 'select', 'details', 'dialog', 'template', 'link',
  'meta', 'style', 'canvas', 'noscript', 'portal', 'frame', 'frameset', 'base', 'title',
  'animate', 'animatetransform', 'set', 'foreignobject',
]);

const KNOWN_TAG_NAMES = new Set([
  'a', 'abbr', 'address', 'area', 'article', 'aside', 'b', 'base', 'bdi', 'bdo', 'blockquote',
  'body', 'br', 'button', 'canvas', 'caption', 'cite', 'code', 'col', 'colgroup', 'data',
  'datalist', 'dd', 'del', 'dfn', 'dialog', 'div', 'dl', 'dt', 'em', 'embed', 'fieldset',
  'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'head',
  'header', 'hgroup', 'hr', 'html', 'i', 'iframe', 'img', 'input', 'ins', 'kbd', 'label',
  'legend', 'li', 'link', 'main', 'map', 'mark', 'menu', 'meta', 'meter', 'nav', 'noscript',
  'object', 'ol', 'optgroup', 'option', 'output', 'p', 'param', 'picture', 'pre', 'progress',
  'q', 'rp', 'rt', 'ruby', 's', 'samp', 'script', 'search', 'section', 'select', 'slot',
  'small', 'source', 'span', 'strong', 'style', 'sub', 'summary', 'sup', 'table', 'tbody',
  'td', 'template', 'textarea', 'tfoot', 'th', 'thead', 'time', 'title', 'tr', 'track', 'u',
  'ul', 'var', 'video', 'wbr', 'svg', 'math', 'path', 'g', 'defs', 'use', 'symbol', 'circle',
  'rect', 'line', 'polyline', 'polygon', 'ellipse', 'stop', 'text', 'tspan', 'image', 'clippath',
  'mask', 'pattern', 'lineargradient', 'radialgradient', 'filter', 'foreignobject',
]);

const HANDLER_NAMES = [
  'error', 'load', 'click', 'dblclick', 'mouseover', 'mouseout', 'mousedown', 'mouseup',
  'mousemove', 'mouseenter', 'mouseleave', 'focus', 'blur', 'change', 'submit', 'reset',
  'keydown', 'keyup', 'keypress', 'touchstart', 'touchend', 'touchmove', 'toggle',
  'animationstart', 'animationend', 'transitionend', 'pointerdown', 'pointerup', 'pointerover',
  'pointerout', 'play', 'pause', 'ended', 'abort', 'canplay', 'contextmenu', 'dragstart',
  'dragover', 'drop', 'input', 'invalid', 'loadstart', 'progress', 'scroll', 'select', 'wheel',
  'ontoggle', 'beforeunload', 'hashchange', 'message', 'storage', 'popstate', 'focusin', 'focusout',
];

const HANDLER_GLOBAL = new RegExp(`\\bon(?:${HANDLER_NAMES.join('|')})\\s*=`, 'i');
const HANDLER_IN_TAG = /\bon[a-z]{2,20}\s*=/i;

interface TagSpan {
  text: string;
  dangerous: boolean;
}

function collectTagSpans(value: string): TagSpan[] {
  const spans: TagSpan[] = [];
  const closedTag = /<\/?([a-zA-Z][a-zA-Z0-9-]*)([^<>]*?)\/?>/g;
  let match: RegExpExecArray | null;
  while ((match = closedTag.exec(value)) !== null) {
    const name = match[1].toLowerCase();
    const whole = match[0];
    const dangerous =
      DANGEROUS_TAG_NAMES.has(name) ||
      /\bon[a-z]{2,20}\s*=/i.test(whole) ||
      /(?:javascript|vbscript)\s*:/i.test(whole);
    spans.push({ text: whole, dangerous });
  }
  const unclosedTag = /<\/?([a-zA-Z][a-zA-Z0-9-]*)(?![^<>]*>)/g;
  while ((match = unclosedTag.exec(value)) !== null) {
    const name = match[1].toLowerCase();
    if (KNOWN_TAG_NAMES.has(name) || DANGEROUS_TAG_NAMES.has(name)) {
      spans.push({ text: match[0], dangerous: DANGEROUS_TAG_NAMES.has(name) });
    }
  }
  return spans;
}

function detectControlCharacters(field: string, value: string): Reason | null {
  const codes = new Set<number>();
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    const isAllowedWhitespaceControl = code === 0x09 || code === 0x0a || code === 0x0d;
    const isC0 = code <= 0x1f;
    const isDelOrC1 = code === 0x7f || (code >= 0x80 && code <= 0x9f);
    if ((isC0 && !isAllowedWhitespaceControl) || isDelOrC1) codes.add(code);
  }
  if (codes.size === 0) return null;
  const codeList = [...codes]
    .map((code) => `U+${code.toString(16).padStart(4, '0').toUpperCase()}`)
    .join('、');
  const evidence = value.match(/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]/)?.[0] ?? '';
  return makeReason(
    'control-character',
    field,
    `字段含规范未允许的控制字符（${codeList}），需对该字段返工重录。`,
    evidence ? `控制字符 ${codeList} 出现在：${value.slice(Math.max(0, value.indexOf(evidence) - 12), value.indexOf(evidence) + 12)}` : codeList,
  );
}

function detectMarkup(field: string, value: string): { reason: Reason | null; handlerHit: boolean } {
  const commentHit = /<!--|<!\[CDATA\[|<!DOCTYPE/i.test(value);
  const spans = collectTagSpans(value);
  const structuralSpan = spans.find((span) => span.text.startsWith('<!--'));
  const tagHit = spans.length > 0;
  if (!commentHit && !tagHit) return { reason: null, handlerHit: false };

  const handlerInTag = spans.some((span) => HANDLER_IN_TAG.test(span.text));
  const evidence =
    structuralSpan?.text ??
    spans.find((span) => span.dangerous)?.text ??
    spans[0]?.text ??
    (commentHit ? value.match(/<!--[\s\S]{0,60}/)?.[0] ?? '<!--' : '');
  const reason = makeReason(
    'markup-structure',
    field,
    '字段含标签、注释或 CDATA 等标记结构；预览台只以纯文本呈现，该字段需按格式说明重录。',
    evidence,
  );
  return { reason, handlerHit: handlerInTag };
}

function detectEventHandler(field: string, value: string, handlerInTag: boolean): Reason | null {
  const globalMatch = value.match(HANDLER_GLOBAL);
  if (!globalMatch && !handlerInTag) return null;
  const evidence = globalMatch?.[0] ?? value.match(HANDLER_IN_TAG)?.[0] ?? 'on*=';
  return makeReason(
    'event-handler',
    field,
    '字段含 on* 事件属性写法，会在 HTML 渲染时形成事件绑定，需隔离该字段。',
    evidence,
  );
}

function detectScriptProtocol(field: string, value: string): Reason | null {
  const protocol = value.match(/\b(?:javascript|vbscript)\s*:/i);
  const dataHtml = value.match(/data\s*:\s*text\/html/i);
  const hit = protocol ?? dataHtml;
  if (!hit) return null;
  return makeReason(
    'script-protocol',
    field,
    '字段含脚本协议（javascript:、vbscript: 或 text/html data:），属于危险标记字符串。',
    hit[0],
  );
}

function detectTemplateMarker(field: string, value: string): Reason | null {
  const patterns: { re: RegExp; label: string }[] = [
    { re: /\{\{[\s\S]{0,200}?\}\}/, label: '{{ }} 模板插值' },
    { re: /\$\{[\s\S]{0,200}?\}/, label: '${ } 模板插值' },
    { re: /<%[\s\S]{0,200}?%>/, label: '<% %> 脚本模板' },
    { re: /\[\[[\s\S]{0,200}?\]\]/, label: '[[ ]] 占位标记' },
  ];
  for (const pattern of patterns) {
    const hit = value.match(pattern.re);
    if (hit) {
      return makeReason(
        'template-marker',
        field,
        `字段含${pattern.label}标记，不属于字段格式说明允许的描述书写形式。`,
        hit[0],
      );
    }
  }
  return null;
}

// 字段级判定：只识别明确的危险/越界形态，合法结构式、Unicode 上下标、希腊字母与单位符号一律放行。
export function detectFieldReasons(field: string, value: string): Reason[] {
  const reasons: Reason[] = [];
  const control = detectControlCharacters(field, value);
  if (control) reasons.push(control);

  const markup = detectMarkup(field, value);
  if (markup.reason) reasons.push(markup.reason);

  const handler = detectEventHandler(field, value, markup.handlerHit);
  if (handler) reasons.push(handler);

  const protocol = detectScriptProtocol(field, value);
  if (protocol) reasons.push(protocol);

  const template = detectTemplateMarker(field, value);
  if (template) reasons.push(template);

  const order: CategoryCode[] = [
    'control-character',
    'markup-structure',
    'event-handler',
    'script-protocol',
    'template-marker',
  ];
  return reasons.sort((a, b) => order.indexOf(a.category) - order.indexOf(b.category));
}
