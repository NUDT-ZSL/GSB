import { describe, expect, it } from 'vitest';
import { buildBaselineFragments } from '../src/corpus/baseline';
import { normalizeFragments } from '../src/engine/normalize';
import { attributeFragments } from '../src/engine/attribution';
import { flatten } from '../src/engine/traverse';

describe('基准语料逐元素归属', () => {
  const normalized = normalizeFragments(buildBaselineFragments());
  const { byView, report } = attributeFragments(
    normalized.fragments,
    'corpus-baseline-2026-12-11',
  );

  it('每个节点（含文本节点与空片段）都有四属性确定结论', () => {
    const flat = flatten(normalized.fragments);
    expect(flat.length).toBeGreaterThan(0);
    for (const item of flat) {
      for (const view of ['catalog', 'article', 'formula'] as const) {
        const entries = byView[view]!.get(item.node.id)!;
        expect(entries).toHaveLength(4);
        for (const entry of entries) {
          expect(entry.effectiveValue).toBeTruthy();
          expect(entry.winningSource).toBeTruthy();
          expect(['default', 'inherit', 'explicit']).toContain(entry.fallback);
        }
      }
    }
  });

  it('空片段 e60 的缩进由自身显式声明裁定，不静默沿用父级', () => {
    const entries = byView['article']!.get('e60')!;
    const indent = entries.find((entry) => entry.prop === 'paddingLeft')!;
    expect(indent.effectiveValue).toBe('24px');
    expect(indent.winningSource).toBe('collaborator-snippet');
    expect(indent.fallback).toBe('explicit');
  });

  it('单文本节点 e70t 显式记录继承/默认结论，不静默沿用', () => {
    const entries = byView['article']!.get('e70t')!;
    const fontSize = entries.find((entry) => entry.prop === 'fontSize')!;
    expect(fontSize.fallback).toBe('default');
    expect(fontSize.winningSource).toBe('editor-base');
  });

  it('深层嵌套 e12t 的字号继承自 e12，行距继承自 e10', () => {
    const entries = byView['article']!.get('e12t')!;
    const fontSize = entries.find((entry) => entry.prop === 'fontSize')!;
    const lineHeight = entries.find((entry) => entry.prop === 'lineHeight')!;
    expect(fontSize.inherited).toBe(true);
    expect(fontSize.inheritedFrom).toBe('e12');
    expect(lineHeight.inherited).toBe(true);
    expect(lineHeight.inheritedFrom).toBe('e10');
  });

  it('内部合法排版声明被重新归属为 rehomed-legal', () => {
    const entries = byView['article']!.get('e81')!;
    const fontSize = entries.find((entry) => entry.prop === 'fontSize')!;
    expect(fontSize.winningSource).toBe('rehomed-legal');
    expect(fontSize.effectiveValue).toBe('15px');
  });

  it('条件类名未激活被识别为偏差且标注涉及视图', () => {
    const deviation = report.deviations.find(
      (candidate) =>
        candidate.elementId === 'e41' &&
        candidate.category === 'conditional-class-inactive',
    );
    expect(deviation).toBeDefined();
    expect(deviation!.views).toEqual(['catalog', 'article', 'formula']);
  });

  it('重复类名片段各自独立裁定，来源不串扰', () => {
    const a = byView['article']!.get('e51')!;
    const b = byView['article']!.get('e53')!;
    expect(a.find((entry) => entry.prop === 'fontSize')!.winningSource).toBe(
      'external-questionbank',
    );
    expect(b.find((entry) => entry.prop === 'fontSize')!.winningSource).toBe(
      'collaborator-snippet',
    );
  });
});
