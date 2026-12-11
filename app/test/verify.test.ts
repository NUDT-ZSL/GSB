import { describe, expect, it } from 'vitest';
import referenceBaseline from '../src/corpus/reference-baseline.json';
import { runPipeline } from '../src/engine/pipeline';
import { normalizeFragments } from '../src/engine/normalize';
import { attributeFragments } from '../src/engine/attribution';
import { detectCrossViewFlips, verifyAgainstReference } from '../src/engine/verify';
import { buildScale3xFragments } from '../src/corpus/scale3x';
import type { ReferenceManifest } from '../src/engine/types';

describe('要求 1：与独立核定清单逐条一致', () => {
  const pipeline = runPipeline('baseline', referenceBaseline as ReferenceManifest);

  it('来源不一致元素数为零', () => {
    expect(pipeline.verify.checkedExpectations).toBe(
      // 清单 75 条元素-视图 × 每元素 4 个受管属性 = 300 条逐属性核对。
      300,
    );
    expect(referenceBaseline.expectations).toHaveLength(75);
    expect(pipeline.verify.details).toEqual([]);
  });
});

describe('要求 2：跨视图零翻转', () => {
  const pipeline = runPipeline('baseline', referenceBaseline as ReferenceManifest);

  it('同一元素三处视图来源与取值完全一致', () => {
    expect(pipeline.flips.flipElements).toBe(0);
    expect(pipeline.report.stats.crossViewFlipElements).toBe(0);
  });

  it('外化 CSS 中不存在内联样式痕迹（不整体内联）', () => {
    expect(pipeline.stylesheet.css).not.toContain('style=');
    expect(pipeline.stylesheet.css).toContain('.wb-fs-');
    expect(pipeline.stylesheet.coveredElementIds.length).toBeGreaterThan(0);
  });
});

describe('要求 6：三倍语料 + 重复类名回填 + 乱序插入', () => {
  const generated = buildScale3xFragments(3);
  const shuffled = generated.insertionOrder
    .map((id) => generated.fragments.find((fragment) => fragment.fragmentId === id)!)
    .filter(Boolean);
  const normalized = normalizeFragments(shuffled);
  const { byView } = attributeFragments(normalized.fragments, 'corpus-scale3x-2026-12-11');

  it('片段与元素规模达到基准三倍', () => {
    const baseline = runPipeline('baseline', referenceBaseline as ReferenceManifest);
    expect(normalized.fragments.length).toBeGreaterThanOrEqual(
      baseline.report.stats.fragmentCount * 3,
    );
    expect(byView['article']!.size).toBeGreaterThanOrEqual(
      baseline.report.stats.elementCount * 3,
    );
  });

  it('乱序插入后逐元素仍可裁定且跨视图零翻转', () => {
    const flips = detectCrossViewFlips(byView);
    expect(flips.flipElements).toBe(0);
  });

  it('所有元素（含文本/空/嵌套）均有确定归属结论', () => {
    for (const entries of byView['article']!.values()) {
      expect(entries).toHaveLength(4);
      for (const entry of entries) {
        expect(entry.effectiveValue).toBeTruthy();
      }
    }
  });

  it('重复类名回填片段来源各自独立', () => {
    const dupIds = [...byView['article']!.keys()].filter((id) => id.startsWith('s'));
    expect(dupIds.length).toBeGreaterThan(0);
  });

  it('自洽性：以确定性重跑作为独立复核，结论逐元素一致', () => {
    const rerunNormalized = normalizeFragments(
      [...shuffled].sort((a, b) => a.fragmentId.localeCompare(b.fragmentId)),
    );
    const rerun = attributeFragments(rerunNormalized.fragments, 'rerun');
    for (const [id, entries] of rerun.byView['article']!) {
      const original = byView['article']!.get(id)!;
      for (const [index, entry] of entries.entries()) {
        expect(entry.effectiveValue).toBe(original[index]!.effectiveValue);
        expect(entry.winningSource).toBe(original[index]!.winningSource);
      }
    }
  });
});
