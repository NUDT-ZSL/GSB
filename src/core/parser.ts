import {
  ALLOWED_ATTRIBUTES,
  ALLOWED_TAGS,
  ALLOWED_CLASS_TOKENS,
  ALLOWED_STATUS,
  FRAGMENT_ROOT_CLASS,
  isAllowedTagName,
} from './contract.js';
import type { AdmissionIssue, IssueCategory, IssueCode, SafeElementNode, SafeNode, SourcePosition } from './types.js';

interface MarkupToken {
  start: number;
  end: number;
  raw: string;
  kind: 'tag' | 'comment' | 'doctype';
}

interface ParsedAttribute {
  name: string;
  value: string;
  nameStart: number;
  nameEnd: number;
  valueStart: number;
  valueEnd: number;
  quote?: string;
}

interface StackFrame {
  node: SafeElementNode;
  tag: string;
  start: number;
}

export function makePosition(raw: string, start: number, end: number): SourcePosition {
  const safeStart = Math.max(0, Math.min(start, raw.length));
  const safeEnd = Math.max(safeStart, Math.min(end, raw.length));
  const lineStart = raw.lastIndexOf('\n', safeStart - 1) + 1;
  const lineEndOffset = raw.indexOf('\n', safeEnd);
  const lineEnd = lineEndOffset === -1 ? raw.length : lineEndOffset;
  const line = raw.slice(0, safeStart).split('\n').length;
  const column = safeStart - lineStart + 1;
  const lineText = raw.slice(lineStart, lineEnd).trim().slice(0, 180);
  return {
    start: safeStart,
    end: safeEnd,
    line,
    column,
    approximate: `第 ${line} 行第 ${column} 列附近（偏移 ${safeStart}-${safeEnd}）：${lineText}`,
  };
}

export function createIssue(
  code: IssueCode,
  category: IssueCategory,
  raw: string,
  start: number,
  end: number,
  message: string,
  repairHint: string,
  evidence?: string,
): AdmissionIssue {
  const position = makePosition(raw, start, end);
  const selected = raw.slice(Math.max(0, start), Math.min(raw.length, end));
  return {
    code,
    category,
    message,
    evidence: evidence ?? (selected.slice(0, 220) || position.approximate),
    repairHint,
    position,
  };
}

function decodeEntities(input: string): string {
  const named: Record<string, string> = {
    amp: '&',
    lt: '<',
    gt: '>',
    quot: '"',
    apos: "'",
    nbsp: '\u00a0',
    copy: '©',
    prime: '′',
    Prime: '″',
    deg: '°',
    times: '×',
    minus: '−',
  };
  return input.replace(/&(#x[0-9a-fA-F]+|#\d+|[A-Za-z][A-Za-z0-9]+);/g, (whole, code: string) => {
    if (code.startsWith('#x') || code.startsWith('#X')) {
      const point = Number.parseInt(code.slice(2), 16);
      return Number.isFinite(point) ? String.fromCodePoint(point) : whole;
    }
    if (code.startsWith('#')) {
      const point = Number.parseInt(code.slice(1), 10);
      return Number.isFinite(point) ? String.fromCodePoint(point) : whole;
    }
    return named[code] ?? whole;
  });
}

function scanMarkup(input: string): MarkupToken[] {
  const tokens: MarkupToken[] = [];
  for (let index = 0; index < input.length; index += 1) {
    if (input[index] !== '<') continue;

    if (input.startsWith('<!--', index)) {
      const close = input.indexOf('-->', index + 4);
      const end = close === -1 ? input.length : close + 3;
      tokens.push({ start: index, end, raw: input.slice(index, end), kind: 'comment' });
      index = end - 1;
      continue;
    }

    let nameIndex = index + 1;
    if (input[nameIndex] === '/') nameIndex += 1;

    if (input[nameIndex] === '!') {
      let quote: string | null = null;
      let cursor = nameIndex;
      for (; cursor < input.length; cursor += 1) {
        const char = input[cursor];
        if (quote) {
          if (char === quote) quote = null;
        } else if (char === '"' || char === "'") {
          quote = char;
        } else if (char === '>') {
          cursor += 1;
          break;
        }
      }
      const end = cursor;
      tokens.push({ start: index, end, raw: input.slice(index, end), kind: 'doctype' });
      index = end - 1;
      continue;
    }

    if (!/[A-Za-z]/.test(input[nameIndex] ?? '')) continue;

    let quote: string | null = null;
    let cursor = nameIndex;
    for (; cursor < input.length; cursor += 1) {
      const char = input[cursor];
      if (quote) {
        if (char === quote) quote = null;
      } else if (char === '"' || char === "'") {
        quote = char;
      } else if (char === '>') {
        cursor += 1;
        break;
      }
    }
    const end = cursor;
    tokens.push({ start: index, end, raw: input.slice(index, end), kind: 'tag' });
    index = end - 1;
  }
  return tokens;
}

function parseAttributes(text: string, baseOffset: number): ParsedAttribute[] {
  const attributes: ParsedAttribute[] = [];
  let index = 0;
  while (index < text.length) {
    while (index < text.length && /\s/.test(text[index] ?? '')) index += 1;
    if (index >= text.length) break;
    if (text[index] === '/') {
      index += 1;
      continue;
    }

    const nameStart = index;
    while (index < text.length && !/[\s=/>"']/.test(text[index] ?? '')) index += 1;
    const name = text.slice(nameStart, index);
    const nameEnd = index;

    if (name.length === 0) {
      attributes.push({
        name: '',
        value: '',
        nameStart: baseOffset + nameStart,
        nameEnd: baseOffset + nameEnd + 1,
        valueStart: baseOffset + index,
        valueEnd: baseOffset + index,
      });
      index += 1;
      continue;
    }

    while (index < text.length && /\s/.test(text[index] ?? '')) index += 1;

    let value = '';
    let valueStart = index;
    let valueEnd = index;
    let quote: string | undefined;

    if (text[index] === '=') {
      index += 1;
      while (index < text.length && /\s/.test(text[index] ?? '')) index += 1;
      valueStart = index;
      if (text[index] === '"' || text[index] === "'") {
        quote = text[index];
        index += 1;
        const contentStart = index;
        while (index < text.length && text[index] !== quote) index += 1;
        value = decodeEntities(text.slice(contentStart, index));
        valueEnd = index;
        if (text[index] === quote) index += 1;
      } else {
        while (index < text.length && !/\s/.test(text[index] ?? '') && text[index] !== '/' && text[index] !== '>') {
          index += 1;
        }
        value = text.slice(valueStart, index);
        valueEnd = index;
      }
    }

    attributes.push({
      name,
      value,
      nameStart: baseOffset + nameStart,
      nameEnd: baseOffset + nameEnd,
      valueStart: baseOffset + valueStart,
      valueEnd: baseOffset + valueEnd,
      quote,
    });
  }
  return attributes;
}

export function collectVisibleText(nodes: SafeNode[]): string {
  return nodes
    .map((node) => (node.kind === 'text' ? node.value : collectVisibleText(node.children)))
    .join('');
}

export function buildBoundarySignature(nodes: SafeNode[]): string {
  return nodes
    .map((node) => {
      if (node.kind === 'text') return `text(${node.value.length})`;
      const attrs = Object.entries(node.attributes)
        .sort(([left], [right]) => left.localeCompare(right))
        .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
        .join(',');
      return `<${node.tag}[${attrs}]>${buildBoundarySignature(node.children)}</${node.tag}>`;
    })
    .join('|');
}

export interface StrictParseResult {
  tree: SafeNode[] | undefined;
  issues: AdmissionIssue[];
  visibleText: string;
  boundarySignature: string;
}

export function parseStrictFragment(raw: string): StrictParseResult {
  const issues: AdmissionIssue[] = [];
  const add = (
    code: IssueCode,
    category: IssueCategory,
    start: number,
    end: number,
    message: string,
    repairHint: string,
    evidence?: string,
  ): void => {
    issues.push(createIssue(code, category, raw, start, end, message, repairHint, evidence));
  };

  for (const match of raw.matchAll(/<\s+[A-Za-z!/]/g)) {
    const start = match.index ?? 0;
    add(
      'MALFORMED_TAG',
      'element',
      start,
      start + match[0].length,
      '检测到尖括号后带空白的近似标签写法，浏览器与严格片段文法对它的解释不稳定。',
      '删除尖括号与标签名之间的空白，或改用受控占位符重新生成片段。',
      match[0],
    );
  }

  const tokens = scanMarkup(raw);
  const roots: SafeNode[] = [];
  const stack: StackFrame[] = [];
  let cursor = 0;

  const appendText = (text: string): void => {
    if (text.length === 0) return;
    const node: SafeNode = { kind: 'text', value: decodeEntities(text) };
    const parent = stack[stack.length - 1]?.node;
    if (parent) parent.children.push(node);
    else roots.push(node);
  };

  for (const token of tokens) {
    appendText(raw.slice(cursor, token.start));
    cursor = token.end;

    if (token.kind === 'comment') {
      add(
        'DISALLOWED_ELEMENT',
        'element',
        token.start,
        token.end,
        '片段包含 HTML 注释或条件注释；公开片段只允许受控可见元素。',
        '移除注释，或将需要保留的说明改为受控文本节点。',
        token.raw.slice(0, 220),
      );
      continue;
    }

    if (token.kind === 'doctype') {
      add(
        'DISALLOWED_ELEMENT',
        'element',
        token.start,
        token.end,
        '统一片段中出现文档级声明，超出片段语境允许的元素层级。',
        '片段不得包含 doctype、html、head 或 body 声明。',
        token.raw.slice(0, 220),
      );
      continue;
    }

    const nameMatch = /^<\s*(\/)?\s*([A-Za-z][A-Za-z0-9:-]*)/.exec(token.raw);
    if (!nameMatch || !nameMatch[2]) {
      add('MALFORMED_TAG', 'element', token.start, token.end, '标签起始结构无法按受控片段文法解析。', '检查尖括号、标签名与闭合符是否完整。', token.raw.slice(0, 220));
      continue;
    }

    const isClosing = Boolean(nameMatch[1]);
    const tagName = nameMatch[2].toLowerCase();
    const nameOffsetInMatch = nameMatch[0].indexOf(nameMatch[2]);
    const nameStart = token.start + nameOffsetInMatch;
    const nameEnd = nameStart + tagName.length;
    const attributeText = token.raw.slice(nameMatch[0].length, token.raw.endsWith('>') ? token.raw.length - 1 : token.raw.length);
    const attributes = parseAttributes(attributeText, token.start + nameMatch[0].length);
    const selfClosing = /\/\s*$/.test(token.raw.slice(0, token.raw.endsWith('>') ? -1 : undefined));

    if (isClosing) {
      const top = stack[stack.length - 1];
      if (!top || top.tag !== tagName) {
        const matchingIndex = stack.map((frame) => frame.tag).lastIndexOf(tagName);
        if (matchingIndex >= 0) {
          const expected = stack.slice(matchingIndex + 1).map((frame) => `</${frame.tag}>`).join(' 然后 ');
          add(
            'HIERARCHY_MISMATCH',
            'element',
            nameStart,
            nameEnd,
            `闭合标签 </${tagName}> 与当前元素层级不匹配；它会提前关闭 ${top ? `</${top.tag}>` : '片段根'}，并可能把后续说明带到图表容器外。`,
            `按嵌套顺序先补齐 ${expected || `</${tagName}>`}，再提交片段；不要使用近似关闭串跨容器闭合。`,
            token.raw.slice(0, 220),
          );
        } else {
          add(
            'UNEXPECTED_CLOSING_TAG',
            'element',
            nameStart,
            nameEnd,
            `出现没有对应开标签的闭合元素 </${tagName}>，属于越出片段声明层级的关闭上下文。`,
            '删除跨容器的闭合标签，或将内容改写成不含结构标签的纯文本说明。',
            token.raw.slice(0, 220),
          );
        }
      } else {
        stack.pop();
      }
      continue;
    }

    if (!isAllowedTagName(tagName)) {
      add(
        'DISALLOWED_ELEMENT',
        'element',
        nameStart,
        nameEnd,
        `发现未授权元素 <${tagName}>；三处语境只允许 ${[...ALLOWED_TAGS].join('、')} 等受控行内元素。`,
        '删除外来元素及其属性，把其中文字作为普通文本或受控 strong/sup 标记提交。',
        token.raw.slice(0, 220),
      );
    }

    const renderedAttributes: Record<string, string> = {};
    const seenAttributeNames = new Set<string>();
    for (const attribute of attributes) {
      const lowerName = attribute.name.toLowerCase();
      if (seenAttributeNames.has(lowerName)) {
        add(
          'DISALLOWED_ATTRIBUTE',
          'attribute',
          attribute.nameStart,
          attribute.nameEnd,
          `属性 ${attribute.name} 重复出现，后一个值可能改变浏览器解析结果。`,
          '每个受控属性只保留一次，并使用模板声明的字段名。',
          attribute.name,
        );
      }
      seenAttributeNames.add(lowerName);

      if (!/^[a-zA-Z_][a-zA-Z0-9_:.-]*$/.test(attribute.name)) {
        add(
          'MALFORMED_ATTRIBUTE',
          'attribute',
          attribute.nameStart,
          attribute.nameEnd,
          `属性名 ${JSON.stringify(attribute.name)} 不符合 XML/HTML 属性名文法。`,
          '移除空格、引号或混淆字符，使用白名单属性名。',
          attribute.name,
        );
      }

      if (/^on[a-z0-9]+$/i.test(lowerName) && lowerName.length > 2) {
        add(
          'EXECUTABLE_ATTRIBUTE',
          'attribute',
          attribute.nameStart,
          attribute.nameEnd,
          `发现可执行事件属性 ${attribute.name}=...；公开发布片段禁止任何事件上下文。`,
          '删除 on* 事件属性；交互由平台外层受信代码统一绑定，不接受片段自带脚本。',
          token.raw.slice(Math.max(0, attribute.nameStart - token.start - 20), attribute.nameEnd - token.start + 80),
        );
      }

      const allowed = ALLOWED_ATTRIBUTES[tagName];
      if (allowed && !allowed.has(lowerName)) {
        add(
          'DISALLOWED_ATTRIBUTE',
          'attribute',
          attribute.nameStart,
          attribute.nameEnd,
          `元素 <${tagName}> 不允许属性 ${attribute.name}；该属性可能扩展为可执行或调试映射上下文。`,
          '仅使用 class、data-fragment-id、data-target-id、data-status、data-field、aria-* 等声明属性。',
          `${attribute.name}=${attribute.value.slice(0, 120)}`,
        );
      }

      if (/javascript:/i.test(attribute.value) || /^\s*data:text\/html/i.test(attribute.value)) {
        add(
          'EXECUTABLE_ATTRIBUTE',
          'attribute',
          attribute.valueStart,
          attribute.valueEnd,
          `属性 ${attribute.name} 的值包含脚本协议或 HTML 数据通道。`,
          '删除脚本协议或 data:text/html 内容，坐标和名称只作为文本数据。',
          attribute.value.slice(0, 180),
        );
      }

      if (lowerName === 'class') {
        const classTokens = attribute.value.split(/\s+/).filter(Boolean);
        for (const classToken of classTokens) {
          if (!ALLOWED_CLASS_TOKENS.has(classToken)) {
            const tokenOffset = attribute.value.indexOf(classToken);
            add(
              'UNKNOWN_CLASS_TOKEN',
              'attribute',
              attribute.valueStart + Math.max(0, tokenOffset),
              attribute.valueStart + Math.max(0, tokenOffset) + classToken.length,
              `class 令牌 ${classToken} 不在片段样式契约内，可能被用于改变层级或借用调试样式。`,
              '使用 obs-*、instrument-marker、station-note 等已登记样式令牌。',
              classToken,
            );
          }
        }
      }

      if (lowerName === 'data-status' && !ALLOWED_STATUS.has(attribute.value)) {
        add(
          'MALFORMED_ATTRIBUTE',
          'attribute',
          attribute.valueStart,
          attribute.valueEnd,
          `仪器状态 ${attribute.value} 不在受控枚举内。`,
          '使用 online、degraded、maintenance、offline 或 unknown。',
          attribute.value,
        );
      }

      if (lowerName === 'data-target-id' && !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(attribute.value)) {
        add(
          'MALFORMED_ATTRIBUTE',
          'attribute',
          attribute.valueStart,
          attribute.valueEnd,
          '目标目录 ID 只能包含字母、数字、点、下划线和连字符，且长度不超过 64。',
          '使用目录中的公开目标编号，不要把名称、引号或路径写入 data-target-id。',
          attribute.value,
        );
      }

      if (lowerName === 'aria-hidden' && !['true', 'false'].includes(attribute.value)) {
        add(
          'MALFORMED_ATTRIBUTE',
          'attribute',
          attribute.valueStart,
          attribute.valueEnd,
          'aria-hidden 只允许 true 或 false。',
          '改为受控布尔值。',
          attribute.value,
        );
      }

      renderedAttributes[lowerName] = attribute.value;
    }

    const node: SafeElementNode = { kind: 'element', tag: tagName, attributes: renderedAttributes, children: [] };
    const parent = stack[stack.length - 1]?.node;
    if (parent) parent.children.push(node);
    else roots.push(node);

    if (!selfClosing) {
      stack.push({ node, tag: tagName, start: nameStart });
      if (stack.length > 6) {
        add(
          'HIERARCHY_MISMATCH',
          'element',
          nameStart,
          nameEnd,
          `片段嵌套深度达到 ${stack.length} 层，超过三处语境共同声明的 6 层上限。`,
          '压缩仪器标记与说明的嵌套，保留受控行内标记即可。',
          tagName,
        );
      }
    }
  }

  appendText(raw.slice(cursor));

  for (const frame of stack) {
    add(
      'UNCLOSED_ELEMENT',
      'element',
      frame.start,
      frame.start + frame.tag.length + 1,
      `<${frame.tag}> 没有在片段内闭合；替换数据中的近似关闭串可能已破坏层级配对。`,
      '补齐对应闭合标签，或移除多余开标签。',
      `<${frame.tag}>`,
    );
  }

  const meaningfulRoots = roots.filter((node) => node.kind === 'element' || node.value.trim().length > 0);
  if (issues.length === 0) {
    const root = meaningfulRoots[0];
    const rootClass = root?.kind === 'element' ? root.attributes.class?.split(/\s+/).includes(FRAGMENT_ROOT_CLASS) : false;
    if (meaningfulRoots.length !== 1 || root?.kind !== 'element' || root.tag !== 'span' || !rootClass) {
      add(
        'HIERARCHY_MISMATCH',
        'element',
        0,
        Math.min(raw.length, 80),
        '统一片段必须只有一个 class 含 obs-fragment 的 span 根节点，以保证三处插入边界一致。',
        '将模板收敛为单个受控 span 根，所有字段作为其子节点或文本。',
        raw.slice(0, 180),
      );
    }
  }

  const tree = issues.length === 0 ? roots : undefined;
  const visibleText = collectVisibleText(roots);
  return { tree, issues, visibleText, boundarySignature: buildBoundarySignature(roots) };
}
