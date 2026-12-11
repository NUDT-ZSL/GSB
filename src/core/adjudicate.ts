import {
  DEFAULT_LENGTH_CONTEXT,
  PROPERTY_RULES,
  canonicalizeLonghand,
  decodeName,
  type LengthContext,
} from './canonical.js';
import { parseStylesheet, splitDeclaration, tokenizeValue, type DeclarationSplit } from './css-syntax.js';
import { expandShorthand, type ShorthandResult } from './shorthand.js';
import { containsVar, resolveVarFunctions, VarMissingError, type VarDefinition } from './vars.js';
import {
  ENGINE_VERSION,
  REASON_LABELS_ZH,
  type AdjudicationResult,
  type BatchVerdict,
  type CascadeBinding,
  type Decision,
  type DeclarationEntryInput,
  type DrawCostTier,
  type Expansion,
  type FailureCode,
  type Position,
  type ResolutionTrace,
  type StyleBatchFile,
  type TraceStep,
} from './types.js';

export interface ResolvedEntry extends DeclarationEntryInput {
  id: string;
  index: number;
  position: Position;
}

export interface BatchContext {
  batchId: string;
  sheetId: string;
  version: string;
  title: string;
  sourceSha256?: string;
  baseFontSizePx: number;
  entries: ResolvedEntry[];
  groups: Map<string, number[]>;
  scopeCustoms: Map<string, Map<string, VarDefinition>>;
  ruleFontPx: Map<string, number>;
}

export interface Analysis {
  entry: ResolvedEntry;
  split: DeclarationSplit | null;
  nameRaw: string;
  valueRaw: string;
  name: string;
  nameEscaped: boolean;
  nameMalformed: boolean;
  isCustom: boolean;
  normalizedValue: string | null;
  candidate: boolean;
  failureCode: FailureCode | null;
  failureDetail: string | null;
  shorthand: boolean;
  expansions: Expansion[];
  resolution: ResolutionTrace | null;
  trace: TraceStep[];
  costWeight: number;
  usedVar: boolean;
}

function makePosition(entry: DeclarationEntryInput, textLength: number): Position {
  return {
    line: entry.line ?? 1,
    column: entry.column ?? 1,
    offset: entry.offset ?? 0,
    endOffset: entry.endOffset ?? textLength,
  };
}

export function createContext(batch: StyleBatchFile): BatchContext {
  const baseFontSizePx = batch.baseFontSizePx ?? 16;
  const entries: ResolvedEntry[] = batch.entries.map((entry, index) => ({
    ...entry,
    id: entry.id ?? `D${String(index + 1).padStart(4, '0')}`,
    index,
    position: makePosition(entry, entry.text?.length ?? 0),
  }));
  const groups = new Map<string, number[]>();
  const scopeCustoms = new Map<string, Map<string, VarDefinition>>();
  const ruleFontPx = new Map<string, number>();

  for (const entry of entries) {
    const selector = entry.selector || '(unknown)';
    const group = groups.get(selector);
    if (group) group.push(entry.index);
    else groups.set(selector, [entry.index]);

    const split = splitDeclaration(entry.text ?? '');
    if (split) {
      const nameInfo = decodeName(split.nameRaw);
      if (nameInfo.isCustom) {
        let scope = scopeCustoms.get(selector);
        if (!scope) {
          scope = new Map();
          scopeCustoms.set(selector, scope);
        }
        scope.set(nameInfo.canonical, {
          name: nameInfo.canonical,
          valueRaw: split.valueRaw,
          sourceId: entry.id,
          selector,
        });
      }
      if (nameInfo.canonical === 'font-size') {
        const first = tokenizeValue(split.valueRaw)[0];
        if (first && first.kind === 'dimension' && first.unit === 'px' && first.value !== undefined) {
          const px = Number.parseFloat(first.value);
          if (Number.isFinite(px)) ruleFontPx.set(selector, px);
        }
      }
    }
  }

  return {
    batchId: batch.batchId,
    sheetId: batch.sheetId,
    version: batch.version,
    title: batch.title,
    sourceSha256: batch.sourceSha256,
    baseFontSizePx,
    entries,
    groups,
    scopeCustoms,
    ruleFontPx,
  };
}

function varLookup(ctx: BatchContext): (name: string, selector: string) => VarDefinition | null {
  return (name, selector) => {
    const scope = ctx.scopeCustoms.get(selector);
    if (scope?.has(name)) return scope.get(name) ?? null;
    const root = ctx.scopeCustoms.get(':root');
    if (root?.has(name)) return root.get(name) ?? null;
    return null;
  };
}

function collapseWhitespace(value: string): string {
  return value.replace(/\s+/g, ' ').trim();
}

export function analyzeEntry(entry: ResolvedEntry, ctx: BatchContext): Analysis {
  const base: Analysis = {
    entry,
    split: null,
    nameRaw: '',
    valueRaw: '',
    name: '',
    nameEscaped: false,
    nameMalformed: false,
    isCustom: false,
    normalizedValue: null,
    candidate: false,
    failureCode: null,
    failureDetail: null,
    shorthand: false,
    expansions: [],
    resolution: null,
    trace: [],
    costWeight: 0,
    usedVar: false,
  };

  const text = entry.text ?? '';
  if (text.trim() === '') {
    return {
      ...base,
      nameRaw: '',
      failureCode: 'empty-value',
      failureDetail: '声明文本为空或仅含空白字符',
    };
  }

  const split = splitDeclaration(text);
  base.split = split;
  if (!split) {
    return {
      ...base,
      nameRaw: text.trim(),
      failureCode: 'syntax-error',
      failureDetail: '未找到未被转义的冒号，无法拆分为属性名与取值',
    };
  }
  base.nameRaw = split.nameRaw;
  base.valueRaw = split.valueRaw;

  const nameInfo = decodeName(split.nameRaw);
  base.name = nameInfo.canonical;
  base.nameEscaped = nameInfo.escaped;
  base.nameMalformed = nameInfo.malformed;
  base.isCustom = nameInfo.isCustom;

  if (nameInfo.malformed) {
    return {
      ...base,
      failureCode: 'property-name-escape',
      failureDetail: `属性名 "${split.nameRaw}" 含残缺的 CSS 转义序列`,
      normalizedValue: collapseWhitespace(split.valueRaw),
    };
  }

  const fontSizePx = ctx.ruleFontPx.get(entry.selector) ?? ctx.baseFontSizePx;
  const lengthContext: LengthContext = { fontSizePx, rootFontSizePx: ctx.baseFontSizePx };
  const lookup = varLookup(ctx);

  if (nameInfo.isCustom) {
    let resolvedText = split.valueRaw;
    let resolution: ResolutionTrace | null = null;
    if (containsVar(split.valueRaw)) {
      try {
        const resolved = resolveVarFunctions(split.valueRaw, entry.selector, entry.id, lookup);
        resolvedText = resolved.text;
        resolution = { raw: split.valueRaw, resolved: resolved.text, steps: resolved.steps };
      } catch (error) {
        if (error instanceof VarMissingError) {
          return {
            ...base,
            usedVar: true,
            resolution: { raw: split.valueRaw, resolved: '', steps: [] },
            failureCode: 'var-fallback-missing',
            failureDetail: `自定义属性 ${error.variable} 被引用但未在本样式表定义，且 var() 未提供回退值`,
          };
        }
        throw error;
      }
    }
    return {
      ...base,
      candidate: true,
      normalizedValue: collapseWhitespace(resolvedText),
      resolution,
      trace: resolution?.steps ?? [],
      costWeight: 0,
      usedVar: resolution !== null,
    };
  }

  const rule = PROPERTY_RULES[nameInfo.canonical];
  if (!rule) {
    const code: FailureCode = nameInfo.escaped ? 'property-name-escape' : 'unknown-property';
    return {
      ...base,
      failureCode: code,
      failureDetail: nameInfo.escaped
        ? `转义属性名 "${split.nameRaw}" 归一为 "${nameInfo.canonical}"，不在注记样式出图契约的登记属性表内`
        : `属性 "${nameInfo.canonical}" 不在注记样式出图契约的登记属性表内`,
      normalizedValue: collapseWhitespace(split.valueRaw),
    };
  }

  if (split.valueRaw.trim() === '') {
    return { ...base, failureCode: 'empty-value', failureDetail: `${nameInfo.canonical} 的取值为空` };
  }

  let resolvedText = split.valueRaw;
  let resolution: ResolutionTrace | null = null;
  if (containsVar(split.valueRaw)) {
    try {
      const resolved = resolveVarFunctions(split.valueRaw, entry.selector, entry.id, lookup);
      resolvedText = resolved.text;
      resolution = { raw: split.valueRaw, resolved: resolved.text, steps: resolved.steps };
    } catch (error) {
      if (error instanceof VarMissingError) {
        return {
          ...base,
          usedVar: true,
          resolution: { raw: split.valueRaw, resolved: '', steps: [] },
          failureCode: 'var-fallback-missing',
          failureDetail: `变量 ${error.variable} 被引用但未定义且缺少回退值（来源链：${error.chain.join(' → ') || error.variable}）`,
        };
      }
      throw error;
    }
  }

  if (rule.shorthand) {
    const expanded: ShorthandResult = expandShorthand(nameInfo.canonical, resolvedText, lengthContext);
    const trace: TraceStep[] = [...(resolution?.steps ?? [])];
    if (!expanded.ok) {
      return {
        ...base,
        shorthand: true,
        usedVar: resolution !== null,
        resolution,
        trace,
        failureCode: expanded.failureCode ?? 'unit-out-of-range',
        failureDetail: `简写 ${nameInfo.canonical} 展开失败：${expanded.failureDetail ?? '分量非法'}`,
      };
    }
    const expansions: Expansion[] = expanded.expansions.map((item) => ({
      name: item.name,
      value: item.value,
      sourceDeclarationId: entry.id,
      won: false,
    }));
    for (const item of expanded.expansions) {
      trace.push({
        kind: 'shorthand-subproperty',
        name: item.name,
        sourceDeclarationId: entry.id,
        value: item.value,
      });
    }
    return {
      ...base,
      candidate: true,
      shorthand: true,
      normalizedValue: expanded.canonicalValue,
      expansions,
      resolution,
      trace,
      costWeight: expanded.costWeight,
      usedVar: resolution !== null,
    };
  }

  const canonical = canonicalizeLonghand(nameInfo.canonical, resolvedText, lengthContext);
  if (!canonical.ok || canonical.value === null) {
    return {
      ...base,
      usedVar: resolution !== null,
      resolution,
      trace: resolution?.steps ?? [],
      failureCode: canonical.failureCode ?? 'unit-out-of-range',
      failureDetail: canonical.failureDetail ?? `取值归一失败：${split.valueRaw}`,
    };
  }
  return {
    ...base,
    candidate: true,
    normalizedValue: canonical.value,
    resolution,
    trace: resolution?.steps ?? [],
    costWeight: canonical.costWeight ?? rule.costWeight,
    usedVar: resolution !== null,
  };
}

interface Holder {
  entryIndex: number;
  viaShorthand: boolean;
  value: string;
}

function buildFixHint(code: FailureCode, decision: Decision): string {
  switch (code) {
    case 'property-name-escape':
      return `将属性名改写为契约内的标准写法 "${decision.name}"（去掉不可识别的转义），或从批次中删除该条`;
    case 'unit-out-of-range':
      return `把取值改为允许单位与区间内的值：${decision.rawValue} → 参照归一值 ${decision.normalizedValue ?? '（需重写）'}`;
    case 'duplicate-covered':
      return `删除或合并本条重复声明，保留胜出声明 ${decision.cascade.winnerId ?? ''}，使同属性只保留一个生效值`;
    case 'var-fallback-missing':
      return `在 :root 或同选择器规则中补定义 ${decision.rawValue.match(/var\(\s*(--[\w-]+)/)?.[1] ?? '对应变量'}，或为 var() 增加回退值`;
    case 'empty-value':
      return '补全属性取值或删除该空声明';
    case 'invalid-value':
      return '按该属性的合法取值语法重写（颜色/阴影/变换等分量无法解析），或删除该条';
    case 'unknown-property':
      return `核对属性名 "${decision.name}" 是否拼写正确，或改用出图契约登记属性`;
    case 'syntax-error':
      return '补全属性名与取值之间的冒号及完整声明语法';
    default:
      return '修订该条目后重新提交本批';
  }
}

export function adjudicateBatch(batch: StyleBatchFile, coveredIds?: ReadonlySet<string>): AdjudicationResult {
  const ctx = createContext(batch);
  const analyses = ctx.entries.map((entry) => analyzeEntry(entry, ctx));

  const decisions: Decision[] = new Array(analyses.length);
  const cascadeBindings: CascadeBinding[] = [];
  const reasonCounts: Partial<Record<FailureCode, number>> = {};
  let effectiveCount = 0;
  let escapedNameCount = 0;
  let shorthandCount = 0;
  let varReplacementCount = 0;
  let tracedCount = 0;
  let untraceableCount = 0;
  let costScore = 0;

  let groupSequence = 0;
  for (const [selector, groupIndexes] of ctx.groups) {
    const ownHolder = new Map<string, number>();
    const longhandHolder = new Map<string, Holder>();
    for (const index of groupIndexes) {
      const analysis = analyses[index];
      if (analysis.nameEscaped) escapedNameCount += 1;
      if (analysis.shorthand) shorthandCount += 1;
      if (analysis.usedVar) varReplacementCount += 1;
      if (analysis.trace.length > 0) tracedCount += 1;
      if (analysis.trace.some((step) => step.sourceDeclarationId === null)) untraceableCount += 1;
      if (!analysis.candidate) continue;
      ownHolder.set(analysis.name, index);
      if (analysis.expansions.length > 0) {
        for (const expansion of analysis.expansions) {
          longhandHolder.set(expansion.name, { entryIndex: index, viaShorthand: true, value: expansion.value });
        }
      } else {
        longhandHolder.set(analysis.name, {
          entryIndex: index,
          viaShorthand: false,
          value: analysis.normalizedValue ?? '',
        });
      }
    }

    for (const longhand of longhandHolder.keys()) {
      const holder = longhandHolder.get(longhand)!;
      const winnerEntry = ctx.entries[holder.entryIndex];
      cascadeBindings.push({
        selector,
        ruleIndex: groupSequence,
        longhand,
        declarationId: winnerEntry.id,
        viaShorthand: holder.viaShorthand,
        value: holder.value,
        order: holder.entryIndex,
      });
    }
    groupSequence += 1;

    for (const index of groupIndexes) {
      const analysis = analyses[index];
      const entry = analysis.entry;
      const baseDecision: Decision = {
        id: entry.id,
        index,
        selector,
        position: entry.position,
        rawText: entry.text ?? '',
        rawName: analysis.nameRaw,
        rawValue: analysis.valueRaw,
        name: analysis.name,
        nameEscaped: analysis.nameEscaped,
        nameMalformed: analysis.nameMalformed,
        isCustomProperty: analysis.isCustom,
        normalizedValue: analysis.normalizedValue,
        status: 'effective',
        reasonCode: null,
        reasonLabel: null,
        reasonDetail: null,
        expansions: analysis.expansions,
        resolution: analysis.resolution,
        trace: analysis.trace,
        cascade: { groupKey: analysis.name, role: 'alone', winnerId: null, coverKind: null },
        fixHint: null,
        referenceCoverage: coveredIds?.has(entry.id) ? 'covered' : coveredIds ? 'uncovered' : 'covered',
        costWeight: analysis.costWeight,
      };

      if (!analysis.candidate) {
        baseDecision.status = 'ineffective';
        baseDecision.reasonCode = analysis.failureCode;
        baseDecision.reasonLabel = analysis.failureCode ? REASON_LABELS_ZH[analysis.failureCode] : null;
        baseDecision.reasonDetail = analysis.failureDetail;
        baseDecision.cascade = { groupKey: analysis.name, role: 'alone', winnerId: null, coverKind: null };
        baseDecision.fixHint = buildFixHint(analysis.failureCode ?? 'syntax-error', baseDecision);
        reasonCounts[analysis.failureCode ?? 'syntax-error'] = (reasonCounts[analysis.failureCode ?? 'syntax-error'] ?? 0) + 1;
        decisions[index] = baseDecision;
        continue;
      }

      let coveredByIndex: number | null = null;
      let coverKind: 'exact-repeat' | 'shorthand-expansion' | null = null;
      const ownFinal = ownHolder.get(analysis.name);
      if (ownFinal !== undefined && ownFinal > index) {
        coveredByIndex = ownFinal;
        coverKind = 'exact-repeat';
      } else if (!analysis.isCustom && analysis.expansions.length === 0) {
        const holder = longhandHolder.get(analysis.name);
        if (holder && holder.entryIndex > index && holder.viaShorthand) {
          coveredByIndex = holder.entryIndex;
          coverKind = 'shorthand-expansion';
        }
      }

      for (const expansion of analysis.expansions) {
        const holder = longhandHolder.get(expansion.name);
        expansion.won = holder?.entryIndex === index;
      }

      if (coveredByIndex !== null) {
        const winnerEntry = ctx.entries[coveredByIndex];
        baseDecision.status = 'ineffective';
        baseDecision.reasonCode = 'duplicate-covered';
        baseDecision.reasonLabel = REASON_LABELS_ZH['duplicate-covered'];
        baseDecision.reasonDetail = coverKind === 'shorthand-expansion'
          ? `本条 ${analysis.name} 的生效子属性被后续简写声明 ${winnerEntry.id}（${winnerEntry.text.split(':')[0]?.trim() ?? '简写'}）展开值覆盖`
          : `同选择器 "${selector}" 内后续同类声明 ${winnerEntry.id} 再次声明 ${analysis.name}，本条被覆盖`;
        baseDecision.cascade = {
          groupKey: analysis.name,
          role: 'covered',
          winnerId: winnerEntry.id,
          coverKind,
        };
        baseDecision.fixHint = buildFixHint('duplicate-covered', baseDecision);
        reasonCounts['duplicate-covered'] = (reasonCounts['duplicate-covered'] ?? 0) + 1;
        decisions[index] = baseDecision;
        continue;
      }

      baseDecision.cascade = {
        groupKey: analysis.name,
        role: 'winner',
        winnerId: entry.id,
        coverKind: null,
      };
      effectiveCount += 1;
      costScore += analysis.costWeight;
      decisions[index] = baseDecision;
    }
  }

  const total = ctx.entries.length;
  const ineffectiveCount = total - effectiveCount;
  const tier: DrawCostTier = costScore < 260 ? 'light' : costScore <= 950 ? 'standard' : 'heavy';

  const verdictReasons: string[] = [];
  let verdict: BatchVerdict;
  if (total === 0) {
    verdict = 'inconclusive';
    verdictReasons.push('批次不含任何声明（空白批次），无法与预览样式表建立对应，不得给出下发结论');
  } else if (ineffectiveCount > 0) {
    verdict = 'needs-revision';
    for (const code of Object.keys(reasonCounts) as FailureCode[]) {
      verdictReasons.push(`${REASON_LABELS_ZH[code]} ${reasonCounts[code] ?? 0} 条`);
    }
  } else {
    verdict = 'releasable';
    verdictReasons.push(`全部 ${total} 条声明归一、校验与层叠归属均通过，且与预览样式表同源同哈希`);
  }

  cascadeBindings.sort((a, b) => a.selector.localeCompare(b.selector) || a.longhand.localeCompare(b.longhand));

  return {
    schema: 'map-label-adjudication-v1',
    engineVersion: ENGINE_VERSION,
    batchId: ctx.batchId,
    sheetId: ctx.sheetId,
    version: ctx.version,
    title: ctx.title,
    sourceSha256: ctx.sourceSha256,
    total,
    effectiveCount,
    ineffectiveCount,
    reasonCounts,
    escapedNameCount,
    shorthandCount,
    varReplacementCount,
    tracedCount,
    untraceableCount,
    drawCostTier: tier,
    costScore,
    verdict,
    verdictReasons,
    decisions,
    cascadeBindings,
    generatedAt: new Date().toISOString(),
  };
}

export function adjudicateSheetText(
  css: string,
  meta: { batchId: string; sheetId: string; version: string; title: string; sourceSha256?: string; baseFontSizePx?: number },
  coveredIds?: ReadonlySet<string>,
): AdjudicationResult {
  const parsed = parseStylesheet(css);
  const batch: StyleBatchFile = {
    schema: 'map-label-style-batch-v1',
    ...meta,
    entries: parsed.declarations.map((declaration, index) => ({
      id: `D${String(index + 1).padStart(4, '0')}`,
      selector: declaration.selector,
      text: declaration.text,
      line: declaration.position.line,
      column: declaration.position.column,
      offset: declaration.position.offset,
      endOffset: declaration.position.endOffset,
    })),
  };
  return adjudicateBatch(batch, coveredIds);
}

export function percentileMs(samplesMs: number[], percentile: number): number {
  if (samplesMs.length === 0) return 0;
  const sorted = [...samplesMs].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil((percentile / 100) * sorted.length) - 1);
  return sorted[Math.max(0, index)];
}

export { DEFAULT_LENGTH_CONTEXT };
