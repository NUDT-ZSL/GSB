import type { Position } from './types.js';

export interface DecodedIdent {
  value: string;
  escaped: boolean;
  malformed: boolean;
}

const HEX_DIGITS = '0123456789abcdefABCDEF';
const WHITESPACE = new Set([' ', '\t', '\n', '\r', '\f', '\v']);

export function decodeCssIdent(input: string): DecodedIdent {
  let output = '';
  let escaped = false;
  let malformed = false;
  let index = 0;
  while (index < input.length) {
    const char = input[index];
    if (char !== '\\') {
      output += char;
      index += 1;
      continue;
    }
    escaped = true;
    if (index + 1 >= input.length) {
      malformed = true;
      index += 1;
      break;
    }
    const next = input[index + 1];
    if (HEX_DIGITS.includes(next)) {
      let hex = '';
      let cursor = index + 1;
      while (cursor < input.length && hex.length < 6 && HEX_DIGITS.includes(input[cursor])) {
        hex += input[cursor];
        cursor += 1;
      }
      const codePoint = Number.parseInt(hex, 16);
      if (cursor < input.length && WHITESPACE.has(input[cursor])) cursor += 1;
      output += String.fromCodePoint(codePoint);
      index = cursor;
    } else {
      output += next;
      index += 2;
    }
  }
  return { value: output, escaped, malformed };
}

export function buildLineStarts(text: string): number[] {
  const starts = [0];
  for (let index = 0; index < text.length; index += 1) {
    if (text[index] === '\n') starts.push(index + 1);
  }
  return starts;
}

export function positionAt(lineStarts: number[], offset: number, endOffset?: number): Position {
  let line = 1;
  for (let i = 0; i < lineStarts.length; i += 1) {
    if (lineStarts[i] <= offset) line = i + 1;
    else break;
  }
  const lineStart = lineStarts[line - 1] ?? 0;
  return {
    line,
    column: offset - lineStart + 1,
    offset,
    endOffset: endOffset ?? offset,
  };
}

export interface ParsedDeclaration {
  selector: string;
  selectorIndex: number;
  text: string;
  position: Position;
}

export interface ParsedRule {
  selector: string;
  selectorOffset: number;
  bodyStart: number;
  bodyEnd: number;
  declarationIndexes: number[];
}

export interface ParsedSheet {
  rules: ParsedRule[];
  declarations: ParsedDeclaration[];
}

function isQuote(char: string | undefined): boolean {
  return char === '"' || char === "'";
}

function skipComment(text: string, index: number): number {
  if (text[index] === '/' && text[index + 1] === '*') {
    const end = text.indexOf('*/', index + 2);
    return end === -1 ? text.length : end + 2;
  }
  return index;
}

export function parseStylesheet(css: string): ParsedSheet {
  const lineStarts = buildLineStarts(css);
  const rules: ParsedRule[] = [];
  const declarations: ParsedDeclaration[] = [];
  let cursor = 0;

  while (cursor < css.length) {
    cursor = skipComment(css, cursor);
    if (cursor >= css.length) break;
    if (WHITESPACE.has(css[cursor])) {
      cursor += 1;
      continue;
    }

    const selectorStart = cursor;
    let selectorEnd = -1;
    let depthParen = 0;
    let quote: string | null = null;
    while (cursor < css.length) {
      const char = css[cursor];
      if (quote) {
        if (char === '\\') {
          cursor += 2;
          continue;
        }
        if (char === quote) quote = null;
      } else if (isQuote(char)) {
        quote = char;
      } else if (char === '(') {
        depthParen += 1;
      } else if (char === ')') {
        depthParen -= 1;
      } else if (char === '{' && depthParen === 0) {
        selectorEnd = cursor;
        break;
      } else if (char === '}' && depthParen === 0) {
        break;
      } else if (char === '/' && css[cursor + 1] === '*') {
        cursor = skipComment(css, cursor);
        continue;
      }
      cursor += 1;
    }

    if (selectorEnd === -1) break;

    const selector = css.slice(selectorStart, selectorEnd).trim();
    const bodyStart = selectorEnd + 1;
    let bodyCursor = bodyStart;
    let bodyEnd = -1;
    quote = null;
    depthParen = 0;
    while (bodyCursor < css.length) {
      const char = css[bodyCursor];
      if (quote) {
        if (char === '\\') {
          bodyCursor += 2;
          continue;
        }
        if (char === quote) quote = null;
      } else if (isQuote(char)) {
        quote = char;
      } else if (char === '(') {
        depthParen += 1;
      } else if (char === ')') {
        depthParen -= 1;
      } else if (char === '}' && depthParen === 0) {
        bodyEnd = bodyCursor;
        break;
      } else if (char === '/' && css[bodyCursor + 1] === '*') {
        bodyCursor = skipComment(css, bodyCursor);
        continue;
      }
      bodyCursor += 1;
    }

    if (bodyEnd === -1) bodyEnd = css.length;

    const ruleIndex = rules.length;
    const rule: ParsedRule = {
      selector,
      selectorOffset: selectorStart,
      bodyStart,
      bodyEnd,
      declarationIndexes: [],
    };

    let segmentStart = bodyStart;
    let segmentCursor = bodyStart;
    quote = null;
    depthParen = 0;
    const flushSegment = (segmentEnd: number) => {
      let rawStart = segmentStart;
      while (rawStart < segmentEnd && WHITESPACE.has(css[rawStart])) rawStart += 1;
      let rawEnd = segmentEnd;
      while (rawEnd > rawStart && WHITESPACE.has(css[rawEnd - 1])) rawEnd -= 1;
      if (rawEnd <= rawStart) return;
      const text = css.slice(rawStart, rawEnd);
      const position = positionAt(lineStarts, rawStart, rawEnd);
      const declIndex = declarations.length;
      declarations.push({ selector, selectorIndex: ruleIndex, text, position });
      rule.declarationIndexes.push(declIndex);
    };

    while (segmentCursor < bodyEnd) {
      const char = css[segmentCursor];
      if (quote) {
        if (char === '\\') {
          segmentCursor += 2;
          continue;
        }
        if (char === quote) quote = null;
      } else if (isQuote(char)) {
        quote = char;
      } else if (char === '(') {
        depthParen += 1;
      } else if (char === ')') {
        depthParen -= 1;
      } else if (char === ';' && depthParen === 0) {
        flushSegment(segmentCursor);
        segmentStart = segmentCursor + 1;
      } else if (char === '/' && css[segmentCursor + 1] === '*') {
        const next = skipComment(css, segmentCursor);
        segmentCursor = next;
        continue;
      }
      segmentCursor += 1;
    }
    flushSegment(bodyEnd);

    rules.push(rule);
    cursor = bodyEnd + 1;
  }

  return { rules, declarations };
}

export interface DeclarationSplit {
  nameRaw: string;
  valueRaw: string;
  colonIndex: number;
}

export function splitDeclaration(body: string): DeclarationSplit | null {
  let quote: string | null = null;
  let depthParen = 0;
  for (let index = 0; index < body.length; index += 1) {
    const char = body[index];
    if (char === '\\') {
      index += 1;
      continue;
    }
    if (quote) {
      if (char === quote) quote = null;
      continue;
    }
    if (isQuote(char)) {
      quote = char;
      continue;
    }
    if (char === '(') depthParen += 1;
    else if (char === ')') depthParen -= 1;
    else if (char === ':' && depthParen === 0) {
      const nameRaw = body.slice(0, index).trim();
      const valueRaw = body.slice(index + 1).trim();
      return { nameRaw, valueRaw, colonIndex: index };
    }
  }
  return null;
}

export interface ValueToken {
  kind: 'word' | 'number' | 'dimension' | 'string' | 'function' | 'punct';
  raw: string;
  name?: string;
  value?: string;
  unit?: string;
  decoded?: string;
  inner?: string;
}

export function tokenizeValue(value: string): ValueToken[] {
  const tokens: ValueToken[] = [];
  let index = 0;
  while (index < value.length) {
    const char = value[index];
    if (WHITESPACE.has(char)) {
      index += 1;
      continue;
    }
    if (char === '"' || char === "'") {
      const quote = char;
      let cursor = index + 1;
      let decoded = '';
      while (cursor < value.length && value[cursor] !== quote) {
        if (value[cursor] === '\\' && cursor + 1 < value.length) {
          const decodedEscape = decodeCssIdent(value.slice(cursor, cursor + 2)).value;
          decoded += decodedEscape;
          cursor += 2;
        } else {
          decoded += value[cursor];
          cursor += 1;
        }
      }
      const raw = value.slice(index, Math.min(cursor + 1, value.length));
      tokens.push({ kind: 'string', raw, decoded });
      index = cursor + 1;
      continue;
    }
    if (char === '(' || char === ')' || char === ',' || char === '/') {
      tokens.push({ kind: 'punct', raw: char });
      index += 1;
      continue;
    }
    if (/[A-Za-z0-9_$.-]/.test(char) || char === '\\' || char === '#') {
      let cursor = index;
      while (cursor < value.length) {
        const current = value[cursor];
        if (WHITESPACE.has(current) || current === '(' || current === ')' || current === ',' || current === '/' || current === '"' || current === "'") break;
        if (current === '\\') cursor += 2;
        else cursor += 1;
      }
      const raw = value.slice(index, cursor);
      if (value[cursor] === '(') {
        const open = cursor;
        let depth = 1;
        let close = open + 1;
        while (close < value.length && depth > 0) {
          if (value[close] === '(') depth += 1;
          else if (value[close] === ')') depth -= 1;
          close += 1;
        }
        const inner = value.slice(open + 1, close - 1);
        const nameDecoded = decodeCssIdent(raw).value;
        tokens.push({ kind: 'function', raw: value.slice(index, close), name: nameDecoded.toLowerCase(), inner });
        index = close;
        continue;
      }
      const dimensionMatch = /^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([A-Za-z%]+)?/.exec(raw);
      if (dimensionMatch && dimensionMatch[2]) {
        tokens.push({
          kind: 'dimension',
          raw,
          value: dimensionMatch[1],
          unit: dimensionMatch[2] ?? '',
        });
      } else if (/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(raw)) {
        tokens.push({ kind: 'number', raw, value: raw });
      } else {
        const decoded = decodeCssIdent(raw);
        tokens.push({ kind: 'word', raw, value: decoded.value, decoded: decoded.value });
      }
      index = cursor;
      continue;
    }
    tokens.push({ kind: 'word', raw: char, value: char });
    index += 1;
  }
  return tokens;
}

export function stripComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, '');
}
