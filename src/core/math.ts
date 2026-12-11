import type { FormulaShape } from './types.js';

const MATH_NAMESPACE = 'http://www.w3.org/1998/Math/MathML';

const COMMAND_SYMBOLS: Record<string, string> = {
  alpha: 'α',
  beta: 'β',
  gamma: 'γ',
  delta: 'δ',
  epsilon: 'ε',
  varepsilon: 'ε',
  theta: 'θ',
 vartheta: 'ϑ',
  lambda: 'λ',
  mu: 'μ',
  pi: 'π',
  rho: 'ρ',
  sigma: 'σ',
  phi: 'φ',
  varphi: 'φ',
  omega: 'ω',
  Gamma: 'Γ',
  Delta: 'Δ',
  Theta: 'Θ',
  Lambda: 'Λ',
  Pi: 'Π',
  Sigma: 'Σ',
  Phi: 'Φ',
  Omega: 'Ω',
  times: '×',
  cdot: '·',
  div: '÷',
  pm: '±',
 mp: '∓',
  le: '≤',
  leq: '≤',
  ge: '≥',
  geq: '≥',
  ne: '≠',
  approx: '≈',
  equiv: '≡',
  sim: '∼',
  sum: '∑',
  prod: '∏',
  integral: '∫',
  int: '∫',
  in: '∈',
  notin: '∉',
  subset: '⊂',
  supset: '⊃',
  cup: '∪',
  cap: '∩',
  arrow: '→',
  rightarrow: '→',
  leftarrow: '←',
  leftrightarrow: '↔',
  iff: '⇔',
  infinity: '∞',
  partial: '∂',
  degree: '°',
  quad: ' ',
  qquad: '  ',
  comma: ',',
  colon: ':',
  semicolon: ';',
};

function textNode(text: string, tag = 'mi'): FormulaShape {
  return { tag, text };
}

function element(tag: string, children: FormulaShape[]): FormulaShape {
  return { tag, children };
}

function group(nodes: FormulaShape[]): FormulaShape {
  if (nodes.length === 1) return nodes[0];
  return element('mrow', nodes);
}

class MathExpressionParser {
  private readonly input: string;
  private position = 0;

  constructor(input: string) {
    this.input = input;
  }

  parse(): FormulaShape {
    const nodes = this.parseSequence(false);
    return group(nodes);
  }

  private peek(offset = 0): string {
    return this.input[this.position + offset] ?? '';
  }

  private consume(): string {
    const char = this.input[this.position] ?? '';
    this.position += 1;
    return char;
  }

  private skipSpaces(): void {
    while (/\s/.test(this.peek())) this.position += 1;
  }

  private parseSequence(stopAtClosingBrace: boolean): FormulaShape[] {
    const nodes: FormulaShape[] = [];
    while (this.position < this.input.length) {
      const char = this.peek();
      if (char === '}') {
        if (stopAtClosingBrace) return nodes;
        this.consume();
        continue;
      }
      if (char === '{') {
        this.consume();
        const inner = this.parseSequence(true);
        if (this.peek() === '}') this.consume();
        nodes.push(group(inner));
        continue;
      }
      if (char === '\\') {
        nodes.push(this.parseCommand());
        continue;
      }
      if (char === '^' || char === '_') {
        this.consume();
        const base = nodes.pop() ?? textNode('');
        const argument = this.parseArgument();
        nodes.push(element(char === '^' ? 'msup' : 'msub', [base, argument]));
        continue;
      }
      if (/[0-9]/.test(char)) {
        let value = '';
        while (this.position < this.input.length && /[0-9.]/.test(this.peek())) value += this.consume();
        nodes.push(textNode(value, 'mn'));
        continue;
      }
      if (/[A-Za-z]/.test(char)) {
        nodes.push(textNode(this.consume(), 'mi'));
        continue;
      }
      if (/\s/.test(char)) {
        this.consume();
        continue;
      }
      this.consume();
      nodes.push(textNode(char, /[=<>+\-*/()[\]|]/.test(char) ? 'mo' : 'mi'));
    }
    return nodes;
  }

  private parseArgument(): FormulaShape {
    this.skipSpaces();
    if (this.peek() === '{') {
      this.consume();
      const inner = this.parseSequence(true);
      if (this.peek() === '}') this.consume();
      return group(inner);
    }
    return this.parseAtom();
  }

  private parseAtom(): FormulaShape {
    const char = this.peek();
    if (char === '\\') return this.parseCommand();
    if (char === '^' || char === '_') {
      this.consume();
      const argument = this.parseArgument();
      return element(char === '^' ? 'msup' : 'msub', [textNode(''), argument]);
    }
    if (/[0-9.]/.test(char)) {
      let value = '';
      while (this.position < this.input.length && /[0-9.]/.test(this.peek())) value += this.consume();
      return textNode(value, 'mn');
    }
    if (char) this.consume();
    return textNode(char || '', /[=<>+\-*/()[\]|]/.test(char) ? 'mo' : 'mi');
  }

  private parseCommand(): FormulaShape {
    this.consume();
    if (this.peek() && !/[A-Za-z]/.test(this.peek())) {
      const symbol = this.consume();
      return textNode(symbol, 'mo');
    }
    let command = '';
    while (/[A-Za-z]/.test(this.peek())) command += this.consume();

    if (command === 'frac' || command === 'dfrac' || command === 'tfrac') {
      const numerator = this.parseArgument();
      const denominator = this.parseArgument();
      return element('mfrac', [numerator, denominator]);
    }
    if (command === 'binom') {
      const numerator = this.parseArgument();
      const denominator = this.parseArgument();
      return element('mfrac', [numerator, denominator]);
    }
    if (command === 'sqrt') {
      return element('msqrt', [this.parseArgument()]);
    }
    if (command === 'text' || command === 'mbox' || command === 'mathrm' || command === 'mathbf' || command === 'mathit') {
      this.skipSpaces();
      if (this.peek() === '{') {
        this.consume();
        let raw = '';
        while (this.position < this.input.length && this.peek() !== '}') {
          if (this.peek() === '\\' && this.position + 1 < this.input.length) {
            this.consume();
            raw += this.consume();
          } else {
            raw += this.consume();
          }
        }
        if (this.peek() === '}') this.consume();
        return textNode(raw, 'mtext');
      }
      return textNode(command, 'mtext');
    }
    if (command === 'left' || command === 'right') {
      this.skipSpaces();
      const delimiter = this.consume() || '';
      return textNode(delimiter, 'mo');
    }
    const mapped = COMMAND_SYMBOLS[command];
    if (mapped !== undefined) return textNode(mapped, command === 'quad' || command === 'qquad' ? 'mtext' : 'mi');
    return textNode(command, 'mi');
  }
}

export function parseMathExpression(input: string): FormulaShape {
  return new MathExpressionParser(input).parse();
}

export function shapeVisibleText(shape: FormulaShape): string {
  if (shape.text !== undefined) return shape.text;
  return (shape.children ?? []).map(shapeVisibleText).join('');
}

export function countShapeTags(shape: FormulaShape, tag: string): number {
  const self = shape.tag === tag ? 1 : 0;
  return self + (shape.children ?? []).reduce((sum, child) => sum + countShapeTags(child, tag), 0);
}

export function normalizeMathText(text: string): string {
  return text.replace(/\s+/g, '').replace(/[−–—]/g, '-');
}

export function mathNamespace(): string {
  return MATH_NAMESPACE;
}
