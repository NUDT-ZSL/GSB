import { CATEGORY_META } from '../cnote/audit';
import type { Decision, EvidenceLocation, FragmentVerdict } from '../cnote/types';
import { h } from './dom';

export function verdictBadge(verdict: FragmentVerdict, adminDecision: Decision | null = null): HTMLElement {
  const effective = adminDecision ?? verdict.decision;
  const label = effective === 'publish' ? '可发布' : '需退回';
  const text = adminDecision ? `${label}（管理员裁定）` : label;
  return h('span', {
    class: `verdict-badge ${effective}`,
    dataset: { verdict: effective, testid: 'verdict-badge' },
  }, [text]);
}

export function categoryChips(verdict: FragmentVerdict): HTMLElement {
  const categories = Array.from(new Set(verdict.reasons.map((reason) => reason.category)));
  return h('span', { class: 'category-chips' },
    categories.length === 0
      ? [h('span', { class: 'cat-chip', style: 'background:var(--jade-soft);color:var(--jade);border-color:#b9d8cb' }, ['保真通过'])]
      : categories.map((category) => h('span', { class: 'cat-chip', title: CATEGORY_META[category].label }, [CATEGORY_META[category].short])),
  );
}

export function formatLocation(location: EvidenceLocation): string {
  if (location.kind === 'token' && typeof location.block === 'number') {
    return `第 ${location.block + 1} 段 · 行内字符 ${(location.start ?? 0) + 1}–${location.end ?? 0}（引用 ${location.refId ?? ''}）`;
  }
  if (location.kind === 'newline') {
    return `节点路径 ${location.path ?? ''} · 换行位于文本偏移 ${(location.newlineIndex ?? 0) + 1}（${location.value ?? ''}）`;
  }
  if (location.kind === 'attribute') {
    return `元素 ${location.path ?? ''} · 属性 ${location.attr ?? ''}=${location.value ?? ''}`;
  }
  if (location.kind === 'moved' && location.canonical) {
    const canonical = location.canonical;
    return `原稿位置：第 ${canonical.block + 1} 段 · 字符 ${canonical.start + 1}–${canonical.end}（${canonical.label ?? ''}）；旧产物位置：${location.legacyPath ?? ''}`;
  }
  return location.path ?? JSON.stringify(location);
}

export function formatDateTime(value: string): string {
  if (!value) return '时间未标注';
  return String(value).replace('T', ' ').replace(/\+08:00$/, '').slice(0, 16);
}
