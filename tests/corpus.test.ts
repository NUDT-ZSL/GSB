import { describe, expect, it } from 'vitest';
import { buildCorpus, buildBaseSeeds } from '../scripts/corpus-content.js';
import { adjudicateFragment } from '../src/core/security.js';
import type { IssueCategory, SerializedNode } from '../src/core/types.js';

const ALL_CATEGORIES: IssueCategory[] = [
  'math-nested-markup',
  'foreign-namespace-element',
  'event-attribute',
  'link-writing',
];

function walkNodes(node: SerializedNode, callback: (node: Extract<SerializedNode, { nodeType: 'element' }>) => void): void {
  if (node.nodeType === 'text') return;
  callback(node);
  for (const child of node.children) walkNodes(child, callback);
}

describe('确定性语料规模与裁定', () => {
  it('基准 200 条、三倍 600 条且种子预期与内核一致', () => {
    const base = buildCorpus('base');
    const triple = buildCorpus('triple');
    expect(base.fragments).toHaveLength(200);
    expect(triple.fragments).toHaveLength(600);
    expect(buildBaseSeeds()).toHaveLength(200);

    const baseCounts = { public: 0, rewrite: 0, reject: 0 };
    for (const fragment of base.fragments) {
      const seed = base.seedByFragmentId.get(fragment.id)!;
      const result = adjudicateFragment(fragment);
      expect(result.verdict).toBe(seed.verdict);
      baseCounts[result.verdict] += 1;
      const categories = new Set(result.issues.map((issue) => issue.category));
      for (const category of seed.categories) expect(categories.has(category)).toBe(true);
    }
    expect(baseCounts).toEqual({ public: 152, rewrite: 14, reject: 34 });

    const tripleCounts = { public: 0, rewrite: 0, reject: 0 };
    for (const fragment of triple.fragments) {
      const result = adjudicateFragment(fragment);
      tripleCounts[result.verdict] += 1;
    }
    expect(tripleCounts).toEqual({ public: 456, rewrite: 42, reject: 102 });
  });

  it('每条问题都可回溯到类别和片段内位置', () => {
    for (const profile of ['base', 'triple'] as const) {
      const corpus = buildCorpus(profile);
      for (const fragment of corpus.fragments) {
        const result = adjudicateFragment(fragment);
        for (const issue of result.issues) {
          expect(ALL_CATEGORIES).toContain(issue.category);
          expect(issue.code.length).toBeGreaterThan(0);
          expect(issue.message.length).toBeGreaterThan(0);
          expect(issue.suggestion.length).toBeGreaterThan(0);
          expect(issue.location.path).toContain('text');
          expect(issue.location.line).toBeGreaterThanOrEqual(1);
          expect(issue.location.column).toBeGreaterThanOrEqual(1);
          expect(issue.location.offsetStart).toBeGreaterThanOrEqual(0);
          expect(issue.location.offsetEnd).toBeGreaterThan(issue.location.offsetStart);
          expect(issue.location.offsetEnd).toBeLessThanOrEqual(fragment.text.length);
          expect(issue.location.token.length).toBeGreaterThan(0);
        }
      }
    }
  });

  it('乱序提交和更换承载位不改变裁定与指纹', () => {
    const base = buildCorpus('base');
    const first = new Map(base.fragments.map((fragment) => [fragment.id, adjudicateFragment(fragment)]));
    const reversed = [...base.fragments].reverse();
    for (const fragment of reversed) {
      const result = adjudicateFragment(fragment);
      expect(result.verdict).toBe(first.get(fragment.id)?.verdict);
      expect(result.fingerprint).toBe(first.get(fragment.id)?.fingerprint);
    }

    const carriers = ['body', 'formula', 'figure', 'legend', 'inline'] as const;
    for (const fragment of base.fragments.slice(0, 80)) {
      const canonical = first.get(fragment.id)!;
      for (const carrier of carriers) {
        const moved = { ...fragment, carrier };
        const movedResult = adjudicateFragment(moved);
        expect(movedResult.verdict).toBe(canonical.verdict);
        expect(movedResult.fingerprint).toBe(canonical.fingerprint);
      }
    }
  });

  it('四类边界各自给出确定归属且空/重复不计入公式保真分母', () => {
    const base = buildCorpus('base');
    const seeds = buildBaseSeeds();
    const byKey = new Map(seeds.map((seed) => [seed.key, seed]));
    const idByKey = new Map(base.fragments.map((fragment) => [base.seedByFragmentId.get(fragment.id)!.key, fragment.id]));

    for (const key of ['EDGE-EMPTY-01', 'EDGE-WHITESPACE-02']) {
      const id = idByKey.get(key)!;
      const fragment = base.fragments.find((item) => item.id === id)!;
      const result = adjudicateFragment(fragment);
      expect(result.verdict).toBe('public');
      const root = result.document.root as Extract<SerializedNode, { nodeType: 'element' }>;
      expect(root.attrs['data-boundary']).toBe('empty');
      expect(root.children).toHaveLength(0);
    }

    const duplicateKey = 'EDGE-DUP-PARAGRAPH-05';
    const duplicateId = idByKey.get(duplicateKey)!;
    const duplicateFragment = base.fragments.find((item) => item.id === duplicateId)!;
    const duplicateResult = adjudicateFragment(duplicateFragment);
    expect(duplicateResult.document.paragraphCount).toBe(2);
    expect(byKey.get(duplicateKey)?.duplicateGroup).toBe('DUP-PARAGRAPH-12');

    const longId = idByKey.get('EDGE-LONG-FORMULA-07')!;
    const longFragment = base.fragments.find((item) => item.id === longId)!;
    const longResult = adjudicateFragment(longFragment);
    expect(longFragment.text.length).toBeGreaterThan(2000);
    expect(longResult.document.mathRoots).toHaveLength(1);
    expect(longResult.document.mathRoots[0]?.fractionCount).toBeGreaterThan(100);
    expect(longResult.verdict).toBe('public');
  });

  it('全部安全投影树不含活动标签、事件属性或站外/危险 URL', () => {
    const forbiddenTags = new Set(['script', 'iframe', 'object', 'embed', 'foreignobject', 'img', 'image', 'use', 'link', 'meta', 'base']);
    for (const profile of ['base', 'triple'] as const) {
      const corpus = buildCorpus(profile);
      for (const fragment of corpus.fragments) {
        const result = adjudicateFragment(fragment);
        walkNodes(result.document.root, (element) => {
          expect(forbiddenTags.has(element.tag)).toBe(false);
          for (const [name, value] of Object.entries(element.attrs)) {
            expect(/^on[a-z]+$/.test(name.toLowerCase())).toBe(false);
            if (['href', 'src', 'xlink:href', 'poster', 'action', 'background'].includes(name.toLowerCase())) {
              expect(value.startsWith('javascript:') || value.startsWith('data:text/html') || /^https?:\/\/(?!127\.0\.0\.1|localhost)/.test(value) || value.startsWith('//')).toBe(false);
            }
          }
          expect(['http://www.w3.org/1999/xhtml', 'http://www.w3.org/2000/svg', 'http://www.w3.org/1998/Math/MathML']).toContain(element.namespace);
        });
      }
    }
  });

  it('107 条基准合法公式均生成非空 MathML 结构并保持公开', () => {
    const base = buildCorpus('base');
    let denominator = 0;
    let matched = 0;
    for (const fragment of base.fragments) {
      const seed = base.seedByFragmentId.get(fragment.id)!;
      if (!seed.fidelity) continue;
      denominator += 1;
      const result = adjudicateFragment(fragment);
      expect(result.verdict).toBe('public');
      expect(result.document.mathRoots.length).toBeGreaterThan(0);
      const structuralText = result.document.mathRoots.map((root) => root.visibleText.replace(/\s+/g, '')).join('');
      expect(structuralText.length).toBeGreaterThan(0);
      matched += 1;
    }
    expect(denominator).toBe(107);
    expect(matched / denominator).toBeGreaterThanOrEqual(0.99);
  });
});
