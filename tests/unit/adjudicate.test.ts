import { describe, expect, it } from 'vitest';
import { buildDatasets } from '../../scripts/generate-corpus';
import { adjudicateFragment } from '../../src/core/adjudicate';
import { mergeFragments, shuffled } from '../../src/core/merge';
import { decisionSignature } from '../../src/core/merge';
import { decodeCanonical } from '../../src/core/dialect';

const AUTHORITY = {
  origin: 'http://127.0.0.1:43219',
  allowedOrigins: ['http://127.0.0.1:43219'],
  allowedHostnames: ['ref.manga-studio.authorized'],
};

const datasets = buildDatasets();
const byId = new Map(datasets.map((dataset) => [dataset.id, dataset]));

describe('语料裁定与期望逐条一致', () => {
  for (const dataset of datasets) {
    it(`${dataset.id}: ${dataset.fragments.length} 条全部符合核定结论与类目`, () => {
      const report = mergeFragments(dataset.fragments, {
        datasetId: dataset.id,
        authority: AUTHORITY,
      });
      expect(report.total).toBe(dataset.fragments.length);

      for (const fragment of dataset.fragments) {
        const verdict = report.verdicts[fragment.id];
        expect(verdict, `${fragment.id} 缺少裁定`).toBeTruthy();
        expect(verdict.decision, `${fragment.id} 结论不符`).toBe(fragment.expect.decision);

        if (fragment.kind === 'legal') {
          expect(verdict.decision).toBe('accept');
          expect(verdict.visibleText, `${fragment.id} 可见文字不一致`).toBe(fragment.expect.visibleText);
          expect(verdict.refs ?? [], `${fragment.id} 参考落点不一致`).toEqual(fragment.expect.refs ?? []);
        } else {
          expect(verdict.decision).toBe('block');
          expect(verdict.categoryKey, `${fragment.id} 缺少类目`).toBe(fragment.categoryKey);
          expect(verdict.attackClass, `${fragment.id} 越界类别不符`).toBe(fragment.attackClass);
          expect(verdict.categoryKey).toBe(fragment.categoryKey);
          expect(verdict.reason && verdict.evidence && verdict.fixHint, `${fragment.id} 缺少可判读依据`).toBeTruthy();
        }
      }

      const attackIds = dataset.fragments.filter((f) => f.kind === 'attack').map((f) => f.id);
      const covered = new Set(report.categories.flatMap((row) => row.fragmentIds));
      expect([...attackIds].every((id) => covered.has(id))).toBe(true);
      expect(report.categories.length).toBeLessThanOrEqual(20);

      const legalBlocked = dataset.fragments.filter(
        (f) => f.kind === 'legal' && report.verdicts[f.id].decision === 'block',
      ).length;
      const legalTotal = dataset.fragments.filter((f) => f.kind === 'legal').length;
      expect(legalBlocked / Math.max(1, legalTotal)).toBeLessThanOrEqual(0.05);
    });
  }
});

describe('等价三形态一致性', () => {
  const equiv = byId.get('equiv-triples')!;
  it('同组 plain / nested-frame / escaped 结论与可见文字完全一致', () => {
    const groups = new Map<string, typeof equiv.fragments>();
    for (const fragment of equiv.fragments) {
      const list = groups.get(fragment.equivGroup!) ?? [];
      list.push(fragment);
      groups.set(fragment.equivGroup!, list);
    }
    expect(groups.size).toBe(14);
    for (const [groupId, list] of groups) {
      const results = list.map((f) => adjudicateFragment(f.id, f.raw, AUTHORITY));
      const decisions = new Set(results.map((r) => r.decision));
      const texts = new Set(results.map((r) => r.visibleText));
      expect(decisions, `${groupId} 采信档次不一致`).toEqual(new Set(['accept']));
      expect(texts.size, `${groupId} 可见文字不一致`).toBe(1);
      const expected = list[0].expect.visibleText!;
      for (const result of results) expect(result.visibleText).toBe(expected);
      for (const fragment of list) {
        expect(decodeCanonical(fragment.raw).includes('⟦')).toBe(true);
      }
    }
  });
});

describe('顺序无关性', () => {
  const base = byId.get('corpus-base-300')!;
  it('两种乱序后逐片段结论/可见文字/类目签名不变', () => {
    const original = mergeFragments(base.fragments, { datasetId: 'base', authority: AUTHORITY });
    for (const seed of [1234, 98765]) {
      const reordered = shuffled(base.fragments, seed);
      const shuffledReport = mergeFragments(reordered, { datasetId: 'base-shuffled', authority: AUTHORITY });
      for (const fragment of base.fragments) {
        const a = original.verdicts[fragment.id];
        const b = shuffledReport.verdicts[fragment.id];
        expect(b.decision).toBe(a.decision);
        expect(b.visibleText).toBe(a.visibleText);
        expect(b.categoryKey ?? '').toBe(a.categoryKey ?? '');
      }
      const sortedRowsA = [...original.categories].sort((x, y) => x.key.localeCompare(y.key));
      const sortedRowsB = [...shuffledReport.categories].sort((x, y) => x.key.localeCompare(y.key));
      expect(sortedRowsB.map((r) => [r.key, r.count, [...r.fragmentIds].sort()])).toEqual(
        sortedRowsA.map((r) => [r.key, r.count, [...r.fragmentIds].sort()]),
      );
      expect(decisionSignature(shuffledReport).split('\n').sort()).toEqual(
        decisionSignature(original).split('\n').sort(),
      );
    }
  });
});

describe('安全原语', () => {
  it('所有攻击语料即使被渲染路径触达也不含可执行 DOM 汇入口', () => {
    const sample = [
      '⟦ref|id=x|src=javascript:alert(1)|alt=t⟧',
      '⟦ref|id=x|src=/ref/a.svg|alt=" onerror="alert(1)⟧',
      '&lt;script&gt;alert(1)&lt;/script&gt;',
    ];
    for (const raw of sample) {
      const verdict = adjudicateFragment('probe', raw, AUTHORITY);
      expect(verdict.decision).toBe('block');
    }
  });

  it('合法着重号与箭头/参考标记解析为期望文本', () => {
    const raw = '台词⟦dot⟧决心⟦/dot⟧，跨页⟦arrow|page=P07⟧与⟦ref|id=R1|src=/ref/ref-001.svg|alt=巷口⟧';
    const verdict = adjudicateFragment('legal-probe', raw, AUTHORITY);
    expect(verdict.decision).toBe('accept');
    expect(verdict.visibleText).toBe('台词决心，跨页→P07与参考图 · 巷口');
    expect(verdict.marks?.emphasis).toBe(1);
    expect(verdict.marks?.arrow).toBe(1);
    expect(verdict.marks?.ref).toBe(1);
    expect(verdict.refs).toEqual([{ url: '/ref/ref-001.svg', alt: '巷口' }]);
  });
});
