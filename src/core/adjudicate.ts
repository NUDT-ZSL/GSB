import { stableHash } from './entities.js';
import { sanitizeSource } from './sanitize.js';
import { scanSource } from './security.js';
import { tokenize } from './tokenizer.js';
import type {
  AdjudicationIssue,
  Decision,
  FragmentInput,
  FragmentResult,
  IssueCategory,
  ScopeConclusion,
  SanitizeOptions,
} from './types.js';

export const DEFAULT_ORIGIN = 'http://127.0.0.1:4197';

function decisionFor(issues: AdjudicationIssue[]): Decision {
  if (issues.length === 0) return 'release';
  const categories = new Set<IssueCategory>(issues.map((issue) => issue.category));
  if (categories.has('external-reference') || categories.has('entity-stack')) return 'reject';
  if (categories.has('hidden-focus-order') || categories.has('embedded-vector')) return 'rewrite';
  return 'reject';
}

function previewConclusion(): ScopeConclusion {
  return {
    state: 'preview',
    mode: 'suppressed',
    inert: true,
    focusOrder: [],
    hitTargets: [],
    tooltips: [],
    note: '预览承载区强制 inert：焦点、指针命中与提示交互均不生效。',
  };
}

function activeConclusion(
  decision: Decision,
  focusOrder: string[],
  hitTargets: string[],
  tooltips: string[],
  source: string,
): ScopeConclusion {
  if (decision === 'reject') {
    return {
      state: 'active',
      mode: 'rejected',
      inert: false,
      focusOrder: [],
      hitTargets: [],
      tooltips: [],
      note: '已退回：不进入提示卡片区，不放开任何焦点或交互。',
    };
  }
  let note = decision === 'rewrite' ? '已剥离越界内容，按白名单改写后生效。' : '按独立核定范围生效。';
  if (!source.trim()) note = '空片段：生效集合为空，裁定条目仍保留。';
  else if (focusOrder.length === 0 && hitTargets.length === 0 && tooltips.length === 0) {
    note = '仅含静态文字或边界节点：生效集合为空。';
  } else if (focusOrder.length === 0) {
    note = '无 Tab 可达节点，但保留已核定的指针或提示范围。';
  }
  return {
    state: 'active',
    mode: 'effective',
    inert: false,
    focusOrder,
    hitTargets,
    tooltips,
    note,
  };
}

export function adjudicateFragment(
  input: FragmentInput,
  origin = DEFAULT_ORIGIN,
  now: () => number = () => (typeof performance !== 'undefined' ? performance.now() : Date.now()),
): FragmentResult {
  const started = now();
  const source = typeof input.source === 'string' ? input.source : String(input.source ?? '');
  const occurrence = Number.isFinite(input.occurrence) ? Number(input.occurrence) : 0;

  try {
    const tokenized = tokenize(source);
    const scan = scanSource(source, tokenized.nodes, {
      origin,
      truncated: tokenized.truncated,
      comments: tokenized.comments,
      declarations: tokenized.declarations,
    });
    const decision = decisionFor(scan.issues);
    const sanitizeOptions: SanitizeOptions = {
      stripHiddenInteractions: scan.issues.some((issue) => issue.category === 'hidden-focus-order'),
      stripUnsafeVectors: scan.issues.some((issue) => issue.category === 'embedded-vector'),
      origin,
    };
    const sanitized =
      decision === 'reject'
        ? {
            html: '',
            focusOrder: [],
            hitTargets: [],
            tooltips: [],
            hasHiddenInteractive: false,
            hasUnsafeVector: false,
          }
        : sanitizeSource(source, sanitizeOptions);

    return {
      id: input.id,
      fixtureId: input.fixtureId,
      sceneNo: input.sceneNo,
      occurrence,
      duplicateOf: input.duplicateOf ?? null,
      legal: input.legal ?? true,
      charCount: source.length,
      morphology: input.morphology ?? 'unspecified',
      decision,
      category: scan.primaryCategory,
      issues: scan.issues,
      sanitizedHtml: sanitized.html,
      focusOrder: sanitized.focusOrder,
      hitTargets: sanitized.hitTargets,
      tooltips: sanitized.tooltips,
      preview: previewConclusion(),
      active: activeConclusion(
        decision,
        sanitized.focusOrder,
        sanitized.hitTargets,
        sanitized.tooltips,
        source,
      ),
      elapsedMs: Math.max(0, now() - started),
      sourceHash: stableHash(source),
    };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const issue: AdjudicationIssue = {
      category: 'entity-stack',
      code: 'adjudicator-failure',
      message: `片段无法安全解析，按失败闭合退回：${message}`,
      evidence: source.slice(0, 120),
      location: {
        start: 0,
        end: Math.min(1, source.length),
        line: 1,
        column: 1,
        field: 'source',
        token: source.slice(0, 1),
      },
      hint: '检查片段编码与截断位置，按单层规范写法重提。',
    };
    return {
      id: input.id,
      fixtureId: input.fixtureId,
      sceneNo: input.sceneNo,
      occurrence,
      duplicateOf: input.duplicateOf ?? null,
      legal: input.legal ?? true,
      charCount: source.length,
      morphology: input.morphology ?? 'unspecified',
      decision: 'reject',
      category: 'entity-stack',
      issues: [issue],
      sanitizedHtml: '',
      focusOrder: [],
      hitTargets: [],
      tooltips: [],
      preview: previewConclusion(),
      active: activeConclusion('reject', [], [], [], source),
      elapsedMs: Math.max(0, now() - started),
      sourceHash: stableHash(source),
    };
  }
}
