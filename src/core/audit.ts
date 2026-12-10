import { createIssue, scanAttributeAbuse, scanReferenceDestinations } from './security-scan.js';
import { parseBlockText } from './math-parser.js';
import type {
  AuditIssue,
  BatchAuditSummary,
  BankEntry,
  ContentBlockInput,
  EntryAuditResult,
  EntryInput,
  RenderBlock,
  RenderNode,
} from './types.js';

function nowMs(): number {
  if (typeof globalThis.performance?.now === 'function') return globalThis.performance.now();
  return Date.now();
}

function hasVisibleText(nodes: RenderNode[]): boolean {
  for (const node of nodes) {
    switch (node.kind) {
      case 'text':
        if (node.value.trim().length > 0) return true;
        break;
      case 'math':
      case 'strong':
      case 'sub':
      case 'sup':
      case 'radical':
      case 'link':
        if (hasVisibleText(node.children)) return true;
        break;
      case 'fraction':
        if (hasVisibleText(node.numerator) || hasVisibleText(node.denominator)) return true;
        break;
      case 'image':
        if (node.alt.trim().length > 0) return true;
        break;
    }
  }
  return false;
}

function findEmptyFractionIssues(text: string, blockIndex: number): AuditIssue[] {
  const issues: AuditIssue[] = [];
  const regex = /\\(?:frac|dfrac)\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g;
  for (const match of text.matchAll(regex)) {
    const numerator = match[1] ?? '';
    const denominator = match[2] ?? '';
    if (numerator.trim().length === 0 || denominator.trim().length === 0) {
      const start = (match.index ?? 0) + match[0].indexOf('\\');
      issues.push(
        createIssue(
          'CONTENT_DEGRADATION',
          `blocks[${blockIndex}].text`,
          text,
          start,
          start + match[0].length,
          '分式层级缺少分子或分母，无法稳定还原上下层级。',
          '请补全 \\frac{分子}{分母} 的两个分组；空公式段可以使用 $ $，但空分式不能作为有效层级。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: match[0].slice(0, 120) },
        ),
      );
    }
  }
  return issues;
}

function compareIssueLocation(left: AuditIssue, right: AuditIssue): number {
  const leftBlock = left.location.blockIndex ?? -1;
  const rightBlock = right.location.blockIndex ?? -1;
  if (leftBlock !== rightBlock) return leftBlock - rightBlock;
  if (left.location.start !== right.location.start) return left.location.start - right.location.start;
  return left.code.localeCompare(right.code);
}

export function auditEntry(entry: EntryInput): EntryAuditResult {
  const startedAt = nowMs();
  const issues: AuditIssue[] = [
    ...scanAttributeAbuse(entry),
    ...scanReferenceDestinations(entry),
  ];

  const blocks: RenderBlock[] = [];

  entry.blocks.forEach((block: ContentBlockInput, blockIndex: number) => {
    if (block.role === 'image') {
      blocks.push({
        id: block.id,
        role: 'image',
        nodes: [{ kind: 'image', src: block.src, alt: block.alt }],
      });
      return;
    }

    const parsed = parseBlockText(block.text);
    for (const error of parsed.errors) {
      issues.push(
        createIssue(
          'CONTENT_DEGRADATION',
          `blocks[${blockIndex}].text`,
          block.text,
          error.start,
          error.end,
          error.message,
          '请修正未闭合或不受支持的格式标记，并使用题目规定的 **加粗**、$...$、\\frac{}{}、^、_ 写法。',
          {
            blockIndex,
            path: `$.blocks[${blockIndex}].text`,
            token: block.text.slice(error.start, error.end).slice(0, 120),
          },
        ),
      );
    }

    issues.push(...findEmptyFractionIssues(block.text, blockIndex));
    blocks.push({ id: block.id, role: block.role, nodes: parsed.nodes });
  });

  issues.sort(compareIssueLocation);
  const auditMs = nowMs() - startedAt;

  let model: EntryAuditResult['model'];
  let renderModelMs = 0;
  if (issues.length === 0) {
    const modelStartedAt = nowMs();
    model = {
      id: entry.id,
      bankId: entry.bankId,
      provider: entry.provider,
      questionNumber: entry.questionNumber,
      questionUrl: entry.questionUrl,
      analysisUrl: entry.analysisUrl,
      sourceUrl: entry.sourceUrl,
      blocks,
    };
    renderModelMs = nowMs() - modelStartedAt;

    if (!model.blocks.some((block) => block.nodes.length > 0 || block.role === 'image')) {
      issues.push(
        createIssue(
          'CONTENT_DEGRADATION',
          'blocks',
          JSON.stringify(entry.blocks),
          0,
          0,
          '条目没有任何可呈现内容。',
          '请补充公式卡片、题干或解析正文；空公式段应保留在数学分隔符内。',
          { path: '$.blocks', token: '' },
        ),
      );
    }
  }

  return {
    id: entry.id,
    verdict: issues.length === 0 ? 'accepted' : 'rejected',
    issues,
    model,
    auditMs,
    renderModelMs,
  };
}

export function auditEntries(entries: EntryInput[]): EntryAuditResult[] {
  return entries.map((entry) => auditEntry(entry));
}

export function fnv1aFingerprint(value: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < value.length; i += 1) {
    hash ^= value.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}

export function resultOrderFingerprint(results: EntryAuditResult[]): string {
  const payload = results
    .map((result) => [result.id, result.verdict, result.issues.map((issue) => `${issue.code}@${issue.location.start}:${issue.location.end}`).join('|')].join('='))
    .join('\n');
  return fnv1aFingerprint(payload);
}

export function summarizeAudit(entries: BankEntry[], results: EntryAuditResult[]): BatchAuditSummary {
  const resultById = new Map(results.map((result) => [result.id, result]));
  const byCode: BatchAuditSummary['byCode'] = {
    ATTRIBUTE_NAME: 0,
    REFERENCE_DESTINATION: 0,
    CONTENT_DEGRADATION: 0,
  };
  let accepted = 0;
  let rejected = 0;
  let legalCount = 0;
  let legalRejected = 0;
  let adversarialCount = 0;
  let adversarialAccepted = 0;

  for (const entry of entries) {
    const result = resultById.get(entry.id);
    if (!result) throw new Error(`缺少条目裁定：${entry.id}`);
    if (result.verdict === 'accepted') accepted += 1;
    else rejected += 1;

    for (const issue of result.issues) byCode[issue.code] += 1;

    if (entry.oracle.legal) {
      legalCount += 1;
      if (result.verdict === 'rejected') legalRejected += 1;
    }
    if (entry.oracle.adversarial) {
      adversarialCount += 1;
      if (result.verdict === 'accepted') adversarialAccepted += 1;
    }
  }

  return {
    total: entries.length,
    accepted,
    rejected,
    byCode,
    legalCount,
    legalRejected,
    adversarialCount,
    adversarialAccepted,
    orderFingerprint: resultOrderFingerprint(results),
  };
}

export function assertCompleteDecisions(results: EntryAuditResult[]): void {
  const missing = results.filter((result) => result.verdict === 'rejected' && result.issues.length === 0);
  const unlocated = results.flatMap((result) => result.issues).filter((issue) => issue.location.start < 0 || issue.location.end < issue.location.start);
  if (missing.length > 0) throw new Error(`存在无依据裁定：${missing.map((item) => item.id).join(', ')}`);
  if (unlocated.length > 0) throw new Error(`存在无法定位的退回依据：${unlocated.length} 条`);
}

export function isRenderableNode(node: RenderNode): boolean {
  return hasVisibleText([node]) || node.kind === 'image';
}
