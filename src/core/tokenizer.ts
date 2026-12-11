export interface AttributeToken {
  name: string;
  lowerName: string;
  value: string;
  start: number;
  end: number;
  valueStart: number;
  valueEnd: number;
  quoted: '"' | "'" | null;
  quoteClosed: boolean;
  ordinal: number;
}

export interface TagToken {
  type: 'tag';
  kind: 'open' | 'close' | 'comment' | 'doctype' | 'cdata' | 'processing';
  raw: string;
  start: number;
  end: number;
  name: string;
  lowerName: string;
  attrs: AttributeToken[];
  selfClosing: boolean;
  truncated: boolean;
  quoteUnclosed: boolean;
  malformedName: boolean;
}

export interface TextToken {
  type: 'text';
  raw: string;
  start: number;
  end: number;
}

export type MarkupToken = TagToken | TextToken;

interface EndScan {
  end: number;
  quoteUnclosed: boolean;
  truncated: boolean;
}

function scanToTagEnd(text: string, from: number): EndScan {
  let quoted: '"' | "'" | null = null;
  for (let index = from; index < text.length; index += 1) {
    const char = text[index];
    if (quoted) {
      if (char === quoted) quoted = null;
      continue;
    }
    if (char === '"' || char === "'") {
      quoted = char;
      continue;
    }
    if (char === '>') {
      return { end: index + 1, quoteUnclosed: false, truncated: false };
    }
  }
  return { end: text.length, quoteUnclosed: quoted !== null, truncated: true };
}

function isNameStart(char: string | undefined): boolean {
  return Boolean(char && /[A-Za-z_:]/.test(char));
}

function readTagName(text: string, from: number): { name: string; end: number; malformed: boolean } {
  let cursor = from;
  while (cursor < text.length && /\s/.test(text[cursor])) cursor += 1;
  const start = cursor;
  while (cursor < text.length && !/[\s/>]/.test(text[cursor])) cursor += 1;
  const name = text.slice(start, cursor);
  return {
    name,
    end: cursor,
    malformed: name.length === 0 || !/^[A-Za-z_:][-A-Za-z0-9_:.]*$/.test(name),
  };
}

function parseAttributes(text: string, from: number, endExclusive: number): AttributeToken[] {
  const attrs: AttributeToken[] = [];
  let cursor = from;
  let ordinal = 0;
  while (cursor < endExclusive) {
    while (cursor < endExclusive && /\s/.test(text[cursor])) cursor += 1;
    if (cursor >= endExclusive) break;
    if (text[cursor] === '/' && (cursor + 1 >= endExclusive || text[cursor + 1] === '>')) break;
    if (text[cursor] === '>') break;

    const nameStart = cursor;
    while (
      cursor < endExclusive
      && !/[\s=/>]/.test(text[cursor])
    ) {
      cursor += 1;
    }
    if (cursor === nameStart) {
      cursor += 1;
      continue;
    }
    const name = text.slice(nameStart, cursor);
    while (cursor < endExclusive && /\s/.test(text[cursor])) cursor += 1;
    let value = '';
    let valueStart = cursor;
    let valueEnd = cursor;
    let quoted: '"' | "'" | null = null;
    let quoteClosed = true;

    if (text[cursor] === '=') {
      cursor += 1;
      while (cursor < endExclusive && /\s/.test(text[cursor])) cursor += 1;
      valueStart = cursor;
      if (text[cursor] === '"' || text[cursor] === "'") {
        quoted = text[cursor] as '"' | "'";
        cursor += 1;
        valueStart = cursor;
        while (cursor < endExclusive && text[cursor] !== quoted) cursor += 1;
        valueEnd = cursor;
        value = text.slice(valueStart, valueEnd);
        if (text[cursor] === quoted) {
          cursor += 1;
        } else {
          quoteClosed = false;
        }
      } else {
        while (cursor < endExclusive && !/[\s>]/.test(text[cursor])) cursor += 1;
        valueEnd = cursor;
        value = text.slice(valueStart, valueEnd);
      }
    }

    attrs.push({
      name,
      lowerName: name.toLowerCase(),
      value,
      start: nameStart,
      end: cursor,
      valueStart,
      valueEnd,
      quoted,
      quoteClosed,
      ordinal,
    });
    ordinal += 1;
  }
  return attrs;
}

function makeTag(
  raw: string,
  start: number,
  end: number,
  kind: TagToken['kind'],
  name: string,
  lowerName: string,
  attrs: AttributeToken[],
  selfClosing: boolean,
  truncated: boolean,
  quoteUnclosed: boolean,
  malformedName: boolean,
): TagToken {
  return {
    type: 'tag',
    kind,
    raw,
    start,
    end,
    name,
    lowerName,
    attrs,
    selfClosing,
    truncated,
    quoteUnclosed,
    malformedName,
  };
}

export function tokenize(text: string): MarkupToken[] {
  const tokens: MarkupToken[] = [];
  let textStart = 0;
  let index = 0;

  const flushText = (until: number): void => {
    if (until > textStart) {
      tokens.push({ type: 'text', raw: text.slice(textStart, until), start: textStart, end: until });
    }
  };

  while (index < text.length) {
    if (text[index] !== '<') {
      index += 1;
      continue;
    }

    if (text.startsWith('<!--', index)) {
      flushText(index);
      const close = text.indexOf('-->', index + 4);
      const end = close >= 0 ? close + 3 : text.length;
      tokens.push(makeTag(text.slice(index, end), index, end, 'comment', '', '', [], false, close < 0, false, false));
      index = end;
      textStart = end;
      continue;
    }

    if (text.startsWith('<![CDATA[', index)) {
      flushText(index);
      const close = text.indexOf(']]>', index + 9);
      const end = close >= 0 ? close + 3 : text.length;
      tokens.push(makeTag(text.slice(index, end), index, end, 'cdata', '', '', [], false, close < 0, false, false));
      index = end;
      textStart = end;
      continue;
    }

    if (text.startsWith('<!', index)) {
      flushText(index);
      const scan = scanToTagEnd(text, index + 2);
      tokens.push(makeTag(text.slice(index, scan.end), index, scan.end, 'doctype', '', '', [], false, scan.truncated, scan.quoteUnclosed, false));
      index = scan.end;
      textStart = scan.end;
      continue;
    }

    if (text.startsWith('<?', index)) {
      flushText(index);
      const scan = scanToTagEnd(text, index + 2);
      tokens.push(makeTag(text.slice(index, scan.end), index, scan.end, 'processing', '', '', [], false, scan.truncated, scan.quoteUnclosed, false));
      index = scan.end;
      textStart = scan.end;
      continue;
    }

    if (text[index + 1] === '/') {
      const afterSlash = index + 2;
      if (!isNameStart(text[afterSlash]) && text[afterSlash] !== '>') {
        index += 1;
        continue;
      }
      flushText(index);
      const nameInfo = readTagName(text, afterSlash);
      const scan = scanToTagEnd(text, nameInfo.end);
      const contentEnd = text[scan.end - 1] === '>' ? scan.end - 1 : scan.end;
      tokens.push(makeTag(
        text.slice(index, scan.end),
        index,
        scan.end,
        'close',
        nameInfo.name,
        nameInfo.name.toLowerCase(),
        [],
        false,
        scan.truncated,
        scan.quoteUnclosed,
        nameInfo.malformed,
      ));
      void contentEnd;
      index = scan.end;
      textStart = scan.end;
      continue;
    }

    if (!isNameStart(text[index + 1])) {
      index += 1;
      continue;
    }

    flushText(index);
    const nameInfo = readTagName(text, index + 1);
    const scan = scanToTagEnd(text, nameInfo.end);
    const contentEnd = text[scan.end - 1] === '>' ? scan.end - 1 : scan.end;
    const attrStart = nameInfo.end;
    const attrs = parseAttributes(text, attrStart, contentEnd);
    const raw = text.slice(index, scan.end);
    const selfClosing = /\/\s*>$/.test(raw);
    tokens.push(makeTag(
      raw,
      index,
      scan.end,
      'open',
      nameInfo.name,
      nameInfo.name.toLowerCase(),
      attrs,
      selfClosing,
      scan.truncated,
      scan.quoteUnclosed,
      nameInfo.malformed,
    ));
    index = scan.end;
    textStart = scan.end;
  }

  flushText(text.length);
  return tokens;
}
