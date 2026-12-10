import type { SourceLocation } from './types.js';

export function lineColumn(text: string, index: number): { line: number; column: number } {
  let line = 1;
  let lineStart = 0;
  const safeIndex = Math.max(0, Math.min(index, text.length));
  for (let i = 0; i < safeIndex; i += 1) {
    if (text[i] === '\n') {
      line += 1;
      lineStart = i + 1;
    }
  }
  return { line, column: safeIndex - lineStart + 1 };
}

export function makeLocation(
  field: string,
  text: string,
  start: number,
  end: number,
  extra: Partial<SourceLocation> = {},
): SourceLocation {
  const safeStart = Math.max(0, Math.min(start, text.length));
  const safeEnd = Math.max(safeStart, Math.min(end, text.length));
  const { line, column } = lineColumn(text, safeStart);
  const token = text.slice(safeStart, safeEnd) || extra.token;
  return {
    field,
    start: safeStart,
    end: safeEnd,
    line,
    column,
    token,
    ...extra,
  };
}

export function snippet(text: string, start: number, end: number, radius = 28): string {
  const from = Math.max(0, start - radius);
  const to = Math.min(text.length, end + radius);
  return text.slice(from, to).replace(/\s+/g, ' ').trim();
}

export function locationKey(location: SourceLocation): string {
  return `${location.field}:${location.path ?? ''}:${location.start}:${location.end}`;
}
