import type { IssueLocation } from './types.js';

export function lineColumnAt(text: string, offset: number): { line: number; column: number } {
  const safeOffset = Math.max(0, Math.min(offset, text.length));
  let line = 1;
  let lineStart = 0;
  for (let index = 0; index < safeOffset; index += 1) {
    if (text.charCodeAt(index) === 10) {
      line += 1;
      lineStart = index + 1;
    }
  }
  return { line, column: safeOffset - lineStart + 1 };
}

export function makeLocation(
  text: string,
  offsetStart: number,
  offsetEnd: number,
  token?: string,
  path = 'fragment.text',
): IssueLocation {
  const start = Math.max(0, Math.min(offsetStart, text.length));
  const end = Math.max(start, Math.min(offsetEnd, text.length));
  const position = lineColumnAt(text, start);
  return {
    path,
    line: position.line,
    column: position.column,
    offsetStart: start,
    offsetEnd: end,
    token: token ?? text.slice(start, end).slice(0, 120),
  };
}

export function stableFingerprint(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}

export function percentile(sortedValues: number[], percentileValue: number): number {
  if (sortedValues.length === 0) return 0;
  const sorted = [...sortedValues].sort((left, right) => left - right);
  if (sorted.length === 1) return sorted[0];
  const position = (sorted.length - 1) * percentileValue;
  const lower = Math.floor(position);
  const upper = Math.ceil(position);
  if (lower === upper) return sorted[lower];
  const weight = position - lower;
  return sorted[lower] * (1 - weight) + sorted[upper] * weight;
}
