import { decodeCssIdent } from './css-syntax.js';
import type { TraceStep } from './types.js';

export interface VarDefinition {
  name: string;
  valueRaw: string;
  sourceId: string;
  selector: string;
}

export type VarLookup = (name: string, scopeSelector: string) => VarDefinition | null;

export class VarMissingError extends Error {
  variable: string;
  chain: string[];
  constructor(variable: string, chain: string[]) {
    super(`变量 ${variable} 未定义且无回退`);
    this.name = 'VarMissingError';
    this.variable = variable;
    this.chain = chain;
  }
}

export interface VarResolution {
  text: string;
  steps: TraceStep[];
  variables: string[];
}

function findVarCall(text: string, from: number): { start: number; nameStart: number; openParen: number; closeParen: number; inner: string } | null {
  const lower = text.toLowerCase();
  const matcher = /var\s*\(/gi;
  matcher.lastIndex = Math.max(0, from);
  const hit = matcher.exec(lower);
  if (!hit) return null;
  const start = hit.index;
  if (start > 0 && /[A-Za-z0-9_-]/.test(text[start - 1] ?? '')) {
    return findVarCall(text, start + 3);
  }
  const openParen = lower.indexOf('(', start);
  if (openParen === -1) return null;
  let depth = 1;
  let close = openParen + 1;
  let quote: string | null = null;
  while (close < text.length && depth > 0) {
    const char = text[close];
    if (quote) {
      if (char === '\\') close += 1;
      else if (char === quote) quote = null;
    } else if (char === '"' || char === "'") {
      quote = char;
    } else if (char === '(') depth += 1;
    else if (char === ')') depth -= 1;
    close += 1;
  }
  if (depth !== 0) return null;
  return { start, nameStart: start, openParen, closeParen: close - 1, inner: text.slice(openParen + 1, close - 1) };
}

function splitVarInner(inner: string): { name: string; fallback: string | null } {
  let depth = 0;
  let quote: string | null = null;
  let comma = -1;
  for (let i = 0; i < inner.length; i += 1) {
    const char = inner[i];
    if (quote) {
      if (char === '\\') i += 1;
      else if (char === quote) quote = null;
      continue;
    }
    if (char === '"' || char === "'") quote = char;
    else if (char === '(') depth += 1;
    else if (char === ')') depth -= 1;
    else if (char === ',' && depth === 0) {
      comma = i;
      break;
    }
  }
  if (comma === -1) return { name: inner.trim(), fallback: null };
  return { name: inner.slice(0, comma).trim(), fallback: inner.slice(comma + 1).trim() };
}

export function resolveVarFunctions(
  raw: string,
  scopeSelector: string,
  selfId: string,
  lookup: VarLookup,
  active: Set<string> = new Set(),
  chain: string[] = [],
): VarResolution {
  const steps: TraceStep[] = [];
  const variables: string[] = [];
  let result = raw;
  let offset = 0;
  for (;;) {
    const call = findVarCall(result, offset);
    if (!call) break;
    const { name: rawName, fallback } = splitVarInner(call.inner);
    const name = decodeCssIdent(rawName).value;
    variables.push(name);
    const chainKey = `${scopeSelector}::${name}`;
    if (active.has(chainKey)) {
      throw new VarMissingError(name, [...chain, name]);
    }
    const definition = lookup(name, scopeSelector);
    let replacement: string;
    if (definition) {
      active.add(chainKey);
      const nested = resolveVarFunctions(definition.valueRaw, scopeSelector, definition.sourceId, lookup, active, [...chain, name]);
      active.delete(chainKey);
      steps.push({
        kind: 'custom-property',
        name,
        sourceDeclarationId: definition.sourceId,
        value: definition.valueRaw.trim(),
      });
      steps.push(...nested.steps);
      replacement = nested.text;
    } else if (fallback !== null) {
      const nested = resolveVarFunctions(fallback, scopeSelector, selfId, lookup, active, [...chain, name]);
      steps.push({
        kind: 'fallback',
        name,
        sourceDeclarationId: selfId,
        value: fallback,
        viaFallback: true,
      });
      steps.push(...nested.steps);
      replacement = nested.text;
    } else {
      throw new VarMissingError(name, [...chain, name]);
    }
    result = result.slice(0, call.start) + replacement + result.slice(call.closeParen + 1);
    offset = call.start + replacement.length;
  }
  return { text: result, steps, variables: [...new Set(variables)] };
}

export function containsVar(raw: string): boolean {
  return /var\s*\(/i.test(raw);
}
