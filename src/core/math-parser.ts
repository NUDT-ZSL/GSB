import type { LinkRole, RenderNode } from './types.js';

export interface ParseError {
  start: number;
  end: number;
  message: string;
}

const MATH_SYMBOLS: Record<string, string> = {
  pi: 'π',
  alpha: 'α',
  beta: 'β',
  gamma: 'γ',
  delta: 'δ',
  epsilon: 'ε',
  varepsilon: 'ε',
  theta: 'θ',
  lambda: 'λ',
  mu: 'μ',
  sigma: 'σ',
  omega: 'ω',
  phi: 'φ',
  rho: 'ρ',
  times: '×',
  cdot: '·',
  div: '÷',
  pm: '±',
  mp: '∓',
  leq: '≤',
  le: '≤',
  geq: '≥',
  ge: '≥',
  neq: '≠',
  ne: '≠',
  approx: '≈',
  equiv: '≡',
  infinity: '∞',
  in: '∈',
  notin: '∉',
  subset: '⊂',
  subeq: '⊆',
  sum: '∑',
  prod: '∏',
  integral: '∫',
  partial: '∂',
 nabla: '∇',
  degree: '°',
};

class MathSequenceParser {
  private readonly source: string;
  private readonly base: number;
  private readonly errors: ParseError[];
  private index = 0;

  constructor(source: string, base: number, errors: ParseError[]) {
    this.source = source;
    this.base = base;
    this.errors = errors;
  }

  parseSequence(stopAtBrace: boolean): RenderNode[] {
    const nodes: RenderNode[] = [];
    let buffer = '';

    const flush = (): void => {
      if (buffer.length > 0) {
        nodes.push({ kind: 'text', value: buffer });
        buffer = '';
      }
    };

    while (this.index < this.source.length) {
      const char = this.source[this.index];

      if (char === '{') {
        flush();
        this.index += 1;
        const children = this.parseSequence(true);
        nodes.push(...children);
        continue;
      }

      if (char === '}') {
        if (stopAtBrace) {
          flush();
          this.index += 1;
          return nodes;
        }
        this.errors.push({
          start: this.base + this.index,
          end: this.base + this.index + 1,
          message: '数学公式中出现多余的右花括号',
        });
        this.index += 1;
        continue;
      }

      if (char === '\\') {
        flush();
        this.parseCommand(nodes);
        continue;
      }

      if (char === '^' || char === '_') {
        flush();
        const operatorStart = this.index;
        this.index += 1;
        const operand = this.parseOperand();
        if (operand.length === 0) {
          this.errors.push({
            start: this.base + operatorStart,
            end: this.base + this.index,
            message: `${char === '^' ? '上标' : '下标'}运算符后缺少内容`,
          });
        }
        nodes.push(char === '^' ? { kind: 'sup', children: operand } : { kind: 'sub', children: operand });
        continue;
      }

      buffer += char;
      this.index += 1;
    }

    flush();
    if (stopAtBrace) {
      this.errors.push({
        start: this.base + Math.max(0, this.source.length - 1),
        end: this.base + this.source.length,
        message: '数学公式的花括号没有闭合',
      });
    }
    return nodes;
  }

  private parseOperand(): RenderNode[] {
    if (this.source[this.index] === '{') {
      return this.parseBraceGroup();
    }
    if (this.source[this.index] === '\\') {
      const nodes: RenderNode[] = [];
      this.parseCommand(nodes);
      return nodes;
    }
    const char = this.source[this.index];
    if (char === undefined) return [];
    this.index += 1;
    return [{ kind: 'text', value: char }];
  }

  private parseBraceGroup(): RenderNode[] {
    this.index += 1;
    return this.parseSequence(true);
  }

  private parseCommand(nodes: RenderNode[]): void {
    const start = this.index;
    this.index += 1;
    const nameMatch = /^[a-zA-Z]+/.exec(this.source.slice(this.index));

    if (!nameMatch) {
      const symbol = this.source[this.index];
      if (symbol !== undefined) {
        this.index += 1;
        nodes.push({ kind: 'text', value: symbol });
      }
      return;
    }

    const name = nameMatch[0];
    this.index += name.length;

    if (name === 'frac' || name === 'dfrac') {
      if (this.source[this.index] !== '{') {
        this.errors.push({
          start: this.base + start,
          end: this.base + this.index,
          message: '分式命令缺少分子花括号分组',
        });
        return;
      }
      const numerator = this.parseBraceGroup();
      if (this.source[this.index] !== '{') {
        this.errors.push({
          start: this.base + start,
          end: this.base + this.index,
          message: '分式命令缺少分母花括号分组',
        });
        nodes.push({ kind: 'fraction', numerator, denominator: [] });
        return;
      }
      const denominator = this.parseBraceGroup();
      nodes.push({ kind: 'fraction', numerator, denominator });
      return;
    }

    if (name === 'sqrt') {
      if (this.source[this.index] !== '{') {
        this.errors.push({
          start: this.base + start,
          end: this.base + this.index,
          message: '根号命令缺少花括号分组',
        });
        return;
      }
      nodes.push({ kind: 'radical', children: this.parseBraceGroup() });
      return;
    }

    const symbol = MATH_SYMBOLS[name];
    if (symbol) {
      nodes.push({ kind: 'text', value: symbol });
      return;
    }

    this.errors.push({
      start: this.base + start,
      end: this.base + this.index,
      message: `不支持的数学命令 \\${name}`,
    });
    nodes.push({ kind: 'text', value: `\\${name}` });
  }
}

export function parseMathSource(source: string, baseOffset = 0): { nodes: RenderNode[]; errors: ParseError[] } {
  const errors: ParseError[] = [];
  const parser = new MathSequenceParser(source, baseOffset, errors);
  const merged = mergeAdjacentText(parser.parseSequence(false));
  const onlyWhitespace = merged.length === 1 && merged[0]?.kind === 'text' && merged[0].value.trim().length === 0;
  return { nodes: onlyWhitespace ? [] : merged, errors };
}

function mergeAdjacentText(nodes: RenderNode[]): RenderNode[] {
  const result: RenderNode[] = [];
  for (const node of nodes) {
    if (node.kind === 'text' && result.length > 0) {
      const previous = result[result.length - 1];
      if (previous.kind === 'text') {
        previous.value += node.value;
        continue;
      }
    }
    if (node.kind === 'math') node.children = mergeAdjacentText(node.children);
    if (node.kind === 'strong' || node.kind === 'sub' || node.kind === 'sup' || node.kind === 'radical' || node.kind === 'link') {
      node.children = mergeAdjacentText(node.children);
    }
    if (node.kind === 'fraction') {
      node.numerator = mergeAdjacentText(node.numerator);
      node.denominator = mergeAdjacentText(node.denominator);
    }
    result.push(node);
  }
  return result;
}

class BlockTextParser {
  private readonly text: string;
  private index = 0;
  readonly errors: ParseError[] = [];

  constructor(text: string) {
    this.text = text;
  }

  parseTop(): RenderNode[] {
    const nodes: RenderNode[] = [];
    let buffer = '';

    const flush = (): void => {
      if (buffer.length > 0) {
        nodes.push({ kind: 'text', value: buffer });
        buffer = '';
      }
    };

    while (this.index < this.text.length) {
      const char = this.text[this.index];

      if (char === '$') {
        flush();
        nodes.push(this.parseMathDelimiter());
        continue;
      }

      if (char === '*' && this.text.startsWith('**', this.index)) {
        flush();
        nodes.push(this.parseBold());
        continue;
      }

      if (char === '!' && this.text[this.index + 1] === '[') {
        flush();
        const image = this.parseImage();
        if (image) nodes.push(image);
        else buffer += '!';
        continue;
      }

      if (char === '[') {
        flush();
        const link = this.parseBracket();
        if (link) nodes.push(link);
        else buffer += '[';
        continue;
      }

      buffer += char;
      this.index += 1;
    }

    flush();
    return mergeAdjacentText(nodes);
  }

  private parseMathDelimiter(): RenderNode {
    const start = this.index;
    this.index += 1;
    const doubleDelimiter = this.text[this.index] === '$';
    if (doubleDelimiter) this.index += 1;

    const closeToken = doubleDelimiter ? '$$' : '$';
    const close = this.text.indexOf(closeToken, this.index);
    if (close === -1) {
      this.errors.push({ start, end: this.text.length, message: '数学公式分隔符未闭合' });
      this.index = this.text.length;
      return { kind: 'math', children: [{ kind: 'text', value: this.text.slice(start) }] };
    }

    const inner = this.text.slice(this.index, close);
    const parsed = parseMathSource(inner, this.index);
    this.errors.push(...parsed.errors);
    this.index = close + closeToken.length;
    return { kind: 'math', children: parsed.nodes };
  }

  private parseBold(): RenderNode {
    const start = this.index;
    this.index += 2;
    const close = this.text.indexOf('**', this.index);
    if (close === -1) {
      this.errors.push({ start, end: this.text.length, message: '加粗标记 ** 未闭合' });
      this.index = this.text.length;
      return { kind: 'strong', children: [{ kind: 'text', value: this.text.slice(start) }] };
    }

    const inner = this.text.slice(this.index, close);
    const childParser = new BlockTextParser(inner);
    const children = childParser.parseTop();
    for (const error of childParser.errors) {
      this.errors.push({ ...error, start: error.start + this.index, end: error.end + this.index });
    }
    if (inner.trim().length === 0) {
      this.errors.push({ start, end: close + 2, message: '加粗内容为空' });
    }
    this.index = close + 2;
    return { kind: 'strong', children };
  }

  private parseImage(): RenderNode | null {
    const start = this.index;
    this.index += 1;
    const labelEnd = this.text.indexOf(']', this.index + 1);
    if (labelEnd === -1 || this.text[labelEnd + 1] !== '(') {
      this.errors.push({ start, end: Math.min(this.text.length, start + 2), message: '图片引用缺少 Markdown 目标' });
      this.index += 1;
      return null;
    }
    const alt = this.text.slice(this.index + 1, labelEnd);
    const open = labelEnd + 1;
    const close = this.text.indexOf(')', open + 1);
    if (close === -1) {
      this.errors.push({ start, end: this.text.length, message: '图片目标括号未闭合' });
      this.index = this.text.length;
      return { kind: 'image', src: '', alt };
    }
    const destination = this.text.slice(open + 1, close).trim().split(/\s+/)[0] ?? '';
    this.index = close + 1;
    return { kind: 'image', src: destination, alt };
  }

  private parseBracket(): RenderNode | null {
    const start = this.index;

    if (this.text.startsWith('[[', this.index)) {
      const close = this.text.indexOf(']]', this.index + 2);
      if (close === -1) {
        this.errors.push({ start, end: this.text.length, message: '站内题目引用 [[...]] 未闭合' });
        this.index = this.text.length;
        return null;
      }
      const inner = this.text.slice(this.index + 2, close).trim();
      const match = /^(q|question|a|analysis)\s*:\s*(.+)$/i.exec(inner);
      if (!match) {
        this.errors.push({ start, end: close + 2, message: '站内题目引用必须写成 [[q:题号]] 或 [[a:题号]]' });
        this.index = close + 2;
        return null;
      }
      const kind = match[1].toLowerCase();
      const referenceId = match[2].trim();
      const isAnalysis = kind === 'a' || kind === 'analysis';
      const href = isAnalysis ? `/questions/${encodeURIComponent(referenceId)}/analysis` : `/questions/${encodeURIComponent(referenceId)}`;
      this.index = close + 2;
      return {
        kind: 'link',
        role: isAnalysis ? 'analysis' : 'question',
        href,
        children: [{ kind: 'text', value: isAnalysis ? '解析' : referenceId }],
      };
    }

    const labelEnd = this.text.indexOf(']', this.index + 1);
    if (labelEnd === -1 || this.text[labelEnd + 1] !== '(') {
      return null;
    }

    const labelText = this.text.slice(this.index + 1, labelEnd);
    const childParser = new BlockTextParser(labelText);
    const labelChildren = childParser.parseTop();
    for (const error of childParser.errors) {
      this.errors.push({ ...error, start: error.start + this.index + 1, end: error.end + this.index + 1 });
    }

    const openParen = labelEnd + 1;
    const closeParen = this.text.indexOf(')', openParen + 1);
    if (closeParen === -1) {
      this.errors.push({ start, end: this.text.length, message: '链接目标括号未闭合' });
      this.index = this.text.length;
      return { kind: 'link', role: 'label', href: '', children: labelChildren };
    }

    const rawTarget = this.text.slice(openParen + 1, closeParen).trim();
    const href = rawTarget.split(/\s+/)[0] ?? '';
    this.index = closeParen + 1;
    return {
      kind: 'link',
      role: inferLinkRole(labelText, href),
      href,
      children: labelChildren,
    };
  }
}

export function parseBlockText(text: string): { nodes: RenderNode[]; errors: ParseError[] } {
  const parser = new BlockTextParser(text);
  const nodes = parser.parseTop();
  return { nodes, errors: parser.errors };
}

export function inferLinkRole(label: string, href: string): LinkRole {
  const combined = `${label} ${href}`.toLowerCase();
  if (label.includes('解析') || href.includes('/analysis')) return 'analysis';
  if (label.includes('题库来源') || label.includes('来源') || href.includes('/sources/') || href.includes('source')) return 'source';
  if (combined.includes('question') || href.startsWith('/questions/')) return 'question';
  return 'label';
}

export function projectVisibleText(nodes: RenderNode[]): string {
  return nodes
    .map((node) => {
      switch (node.kind) {
        case 'text':
          return node.value;
        case 'math':
        case 'strong':
        case 'sub':
        case 'sup':
        case 'radical':
        case 'link':
          return projectVisibleText(node.children);
        case 'fraction':
          return `${projectVisibleText(node.numerator)}${projectVisibleText(node.denominator)}`;
        case 'image':
          return node.alt;
      }
    })
    .join('');
}
