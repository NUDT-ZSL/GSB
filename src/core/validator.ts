import type {
  ElementNode,
  FragmentInput,
  ReviewIssue,
} from './types.js';
import { findElements } from './text-utils.js';

const ALLOWED_TAGS = new Set([
  '#document',
  'table', 'caption', 'colgroup', 'col', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
  'a', 'span', 'b', 'strong', 'i', 'em', 'cite', 'small', 'code', 'u', 'mark',
  'br', 'hr', 'p', 'div', 'ul', 'ol', 'li', 'blockquote',
]);

const BLOCKED_TAGS = new Set([
  'script', 'style', 'iframe', 'frame', 'object', 'embed', 'applet', 'form',
  'input', 'button', 'textarea', 'select', 'option', 'optgroup', 'label',
  'img', 'picture', 'source', 'video', 'audio', 'canvas', 'svg', 'math',
  'template', 'noscript', 'link', 'meta', 'base', 'area', 'map', 'details',
  'dialog', 'webview', 'portal',
]);

const ALLOWED_LINK_HOST_SUFFIXES = [
  'gazette.local',
  'localhost',
  '127.0.0.1',
  'genealogy.example',
  'example.org',
];

const MAX_ELEMENT_DEPTH = 12;

function makeIssue(
  code: ReviewIssue['code'],
  category: ReviewIssue['category'],
  message: string,
  path: string,
  start: number,
  end: number,
  html: string,
  severity: ReviewIssue['severity'] = 'block',
): ReviewIssue {
  const safeStart = Math.max(0, Math.min(start, html.length));
  const safeEnd = Math.max(safeStart, Math.min(end, html.length));
  const byteStart = Buffer.byteLength(html.slice(0, safeStart), 'utf8');
  const byteEnd = Buffer.byteLength(html.slice(0, safeEnd), 'utf8');
  const excerpt = html.slice(safeStart, Math.min(safeEnd, safeStart + 180)).replace(/\s+/g, ' ').trim();
  return {
    code,
    category,
    message,
    path,
    range: { charStart: safeStart, charEnd: safeEnd, byteStart, byteEnd },
    excerpt: excerpt.slice(0, 180),
    severity,
  };
}

function normalizeProtocolValue(value: string): string {
  return value.replace(/[\u0000-\u0020]+/g, '').toLowerCase();
}

function isSafeUrl(rawUrl: string): boolean {
  const url = rawUrl.trim();
  if (!url) return true;
  const protocolMatch = /^([a-z][a-z0-9+.-]*):/i.exec(normalizeProtocolValue(url));
  if (protocolMatch) {
    const protocol = protocolMatch[1].toLowerCase();
    if (['javascript', 'vbscript', 'data', 'file', 'about', 'blob'].includes(protocol)) return false;
    if (protocol === 'http' || protocol === 'https' || protocol === 'mailto') {
      if (protocol === 'mailto') return false;
      try {
        const parsed = new URL(url);
        const host = parsed.hostname.toLowerCase();
        return ALLOWED_LINK_HOST_SUFFIXES.some((suffix) => host === suffix || host.endsWith(`.${suffix}`));
      } catch {
        return false;
      }
    }
    return false;
  }
  return url.startsWith('/') || url.startsWith('#') || url.startsWith('?') || url.startsWith('.') || url.startsWith('../');
}

function depthOf(element: ElementNode): number {
  let depth = 1;
  let current = element.parent;
  while (current) {
    depth += 1;
    current = current.parent;
  }
  return depth;
}

export interface ValidationResult {
  issues: ReviewIssue[];
  categories: string[];
  hasRowspan: boolean;
  hasColspan: boolean;
  hasHeaderGroup: boolean;
  hasFootnote: boolean;
  hasComment: boolean;
  hasColumnOrder: boolean;
  maxDepth: number;
  tableCount: number;
}

export function validateFragment(input: FragmentInput, parse: {
  root: ElementNode;
  tables: ElementNode[];
  comments: Array<{ value: string }>;
  tokenizerIssues: ReviewIssue[];
  parseIssues: ReviewIssue[];
}): ValidationResult {
  const html = input.html;
  const issues: ReviewIssue[] = [
    ...parse.tokenizerIssues.map((issue) => ({ ...issue, severity: 'block' as const })),
    ...parse.parseIssues,
  ];
  const categories = new Set<string>();
  let hasRowspan = false;
  let hasColspan = false;
  let hasHeaderGroup = false;
  let hasFootnote = false;
  let hasComment = parse.comments.length > 0;
  let hasColumnOrder = false;
  let maxDepth = 0;
  const tableCount = parse.tables.length;

  if (!input.id.trim()) {
    issues.push(makeIssue('MISSING_FRAGMENT_ID', 'identity', '片段缺少稳定标识，无法建立归属与退回定位', 'fragment.id', 0, Math.min(html.length, 80), html));
  }
  if (!input.lineageId.trim()) {
    issues.push(makeIssue('MISSING_LINEAGE_ID', 'identity', '片段缺少世系标识，无法合并重复提交', 'fragment.lineageId', 0, Math.min(html.length, 80), html));
  }
  if (!input.ancestorBranch.trim()) {
    issues.push(makeIssue('MISSING_BRANCH', 'identity', '片段缺少祖先分支标注', 'fragment.ancestorBranch', 0, Math.min(html.length, 80), html));
  }

  const elements = findElements(parse.root, () => true);
  for (const element of elements) {
    const tag = element.tag.toLowerCase();
    maxDepth = Math.max(maxDepth, depthOf(element));
    const start = element.range.charStart ?? 0;
    const end = element.range.charEnd ?? start + tag.length + 2;

    if (tag === 'table') {
      const order = element.attrs.get('data-column-order') ?? element.attrs.get('data-col-order');
      if (order) hasColumnOrder = true;
    }
    if (tag === 'th' || element.attrs.get('scope')) hasHeaderGroup = true;
    const rowClass = element.attrs.get('class') ?? '';
    if (tag === 'tr' && /footnote|注释|脚注|separator/.test(rowClass)) hasFootnote = true;
    if (tag === 'td' || tag === 'th') {
      if (positiveAttr(element.attrs.get('rowspan')) > 1) hasRowspan = true;
      if (positiveAttr(element.attrs.get('colspan')) > 1) hasColspan = true;
      const role = element.attrs.get('data-role') ?? '';
      if (role === 'footnote' || /footnote|注释|脚注/.test(role)) hasFootnote = true;
    }

    if (BLOCKED_TAGS.has(tag) || (!ALLOWED_TAGS.has(tag) && tag !== '#document')) {
      issues.push(makeIssue(
        'DISALLOWED_STRUCTURE_TAG',
        'unsafe-structure',
        `公开页只允许志稿表格与安全行内元素；发现不应带入公开页的 <${tag}> 结构`,
        `html/${tag}`,
        start,
        end,
        html,
      ));
      categories.add(`变异·禁用标签 ${tag}`);
    }

    for (const [name, value] of element.attrs) {
      const range = element.attrRanges.get(name) ?? element.range;
      const attrStart = range.charStart ?? start;
      const attrEnd = range.charEnd ?? end;
      const lowerName = name.toLowerCase();
      if (lowerName.startsWith('on')) {
        issues.push(makeIssue(
          'EVENT_HANDLER_ATTRIBUTE',
          'attribute-boundary',
          `属性 ${name} 是事件处理器边界，编辑预览可能执行但公开页不得保留`,
          `html/${tag}/@${name}`,
          attrStart,
          attrEnd,
          html,
        ));
        categories.add('变异·事件属性边界');
      }
      if (lowerName === 'style') {
        issues.push(makeIssue(
          'STYLE_ATTRIBUTE_FORBIDDEN',
          'attribute-boundary',
          '公开表格页不接受片段内 style 属性，避免属性边界与布局注入',
          `html/${tag}/@style`,
          attrStart,
          attrEnd,
          html,
        ));
        categories.add('变异·样式属性边界');
      }
      if ((lowerName === 'href' || lowerName === 'src' || lowerName === 'xlink:href') && !isSafeUrl(value)) {
        issues.push(makeIssue(
          'UNSAFE_LINK_TARGET',
          'dangerous-link',
          `链接目标 ${value.slice(0, 120)} 不在允许的站内 HTTP/相对路径集合内，或使用了脚本协议`,
          `html/${tag}/@${lowerName}`,
          attrStart,
          attrEnd,
          html,
        ));
        categories.add('变异·危险链接目标');
      }
      if (/(?:javascript|vbscript|data:text\/html)\s*:/i.test(value) && lowerName !== 'href') {
        issues.push(makeIssue(
          'OBFUSCATED_PROTOCOL_IN_ATTRIBUTE',
          'attribute-boundary',
          `属性 ${name} 的值包含可执行协议变形`,
          `html/${tag}/@${name}`,
          attrStart,
          attrEnd,
          html,
        ));
        categories.add('变异·属性协议变形');
      }
    }
  }

  if (tableCount > 1) {
    const nested = parse.tables[1];
    issues.push(makeIssue(
      'NESTED_TABLE_STRUCTURE',
      'nested-structure',
      `片段包含 ${tableCount} 个 table，多重嵌套表格会在重排后形成额外公开结构`,
      'html/table[nested]',
      nested.range.charStart ?? 0,
      nested.range.charEnd ?? (nested.range.charStart ?? 0) + 80,
      html,
    ));
    categories.add('变异·多重嵌套表格');
  }

  if (maxDepth > MAX_ELEMENT_DEPTH) {
    issues.push(makeIssue(
      'EXCESSIVE_NESTING_DEPTH',
      'nested-structure',
      `元素嵌套深度达到 ${maxDepth}，超过志稿表格允许的 ${MAX_ELEMENT_DEPTH} 层`,
      'html/root/depth',
      0,
      Math.min(html.length, 240),
      html,
    ));
    categories.add('变异·深层嵌套');
  }

  if (parse.comments.some((comment) => /<table|<tr|<td|<script|onerror|javascript:/i.test(comment.value))) {
    issues.push(makeIssue(
      'COMMENT_CONTAINS_MARKUP_BOUNDARY',
      'attribute-boundary',
      'HTML 注释中夹带表格或可执行标记边界；注释不得作为公开页结构来源',
      'html/comment',
      0,
      Math.min(html.length, 240),
      html,
    ));
    categories.add('变异·注释边界变形');
  }

  if (hasRowspan) categories.add('跨行合并');
  if (hasColspan) categories.add('跨列合并');
  if (hasHeaderGroup) categories.add('表头分组');
  if (hasFootnote) categories.add('脚注分隔');
  if (hasComment) categories.add('注释包裹');
  if (hasColumnOrder) categories.add('列顺序声明');
  if (input.form === 'single-cell') categories.add('单单元格');
  if (input.form === 'empty-row' || input.form === 'mutation') {
    if (input.form === 'empty-row') categories.add('空行');
  }
  if (input.form === 'duplicate') categories.add('重复世系');

  return {
    issues,
    categories: [...new Set(categories)],
    hasRowspan,
    hasColspan,
    hasHeaderGroup,
    hasFootnote,
    hasComment,
    hasColumnOrder,
    maxDepth,
    tableCount,
  };
}

function positiveAttr(value: string | undefined): number {
  const parsed = Number.parseInt(value ?? '1', 10);
  return Number.isFinite(parsed) ? parsed : 1;
}
