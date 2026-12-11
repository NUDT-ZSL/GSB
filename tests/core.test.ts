import { describe, expect, it } from 'vitest';
import { adjudicateFragment, adjudicateText } from '../src/core/adjudicate.js';
import { decodeEntitiesDeep } from '../src/core/entities.js';
import { buildCorpus } from '../scripts/corpus-content.js';
import type { Placement, Verdict } from '../src/core/types.js';

const PLACEMENTS: Placement[] = ['editor', 'entry', 'embed'];

describe('entity decoding', () => {
  it('decodes multi-layer named and numeric entities to a stable value', () => {
    expect(decodeEntitiesDeep('&amp;lt;em&amp;gt;叶&amp;lt;/em&amp;gt;').value).toBe('<em>叶</em>');
    expect(decodeEntitiesDeep('&amp;amp;#x5C71;').value).toBe('山');
    expect(decodeEntitiesDeep('&#21494;&#32536;').value).toBe('叶缘');
  });

  it('keeps source offsets for the decoded span', () => {
    const decoded = decodeEntitiesDeep('a&amp;lt;b');
    const index = decoded.value.indexOf('<');
    expect(decoded.value[index]).toBe('<');
    expect(decoded.rawStart[index]).toBe(1);
  });
});

describe('sanitize and adjudicate', () => {
  it('keeps visible text, image alt and station link targets identical across placements', () => {
    const result = adjudicateText('<img src="/images/a.png" alt="叶面"><a href="/species/a">叶片</a>', 'mixed');
    expect(result.verdict).toBe('release');
    for (const placement of PLACEMENTS) {
      expect(result.placements[placement].visibleText).toBe('叶片');
      expect(result.placements[placement].imageAlts).toEqual(['叶面']);
      expect(result.placements[placement].linkTargets).toEqual(['/species/a']);
    }
  });

  it('marks inline vectors unavailable in the embed container without rejecting the fragment', () => {
    const result = adjudicateText('<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"></circle></svg>叶片', 'svg');
    expect(result.verdict).toBe('release');
    expect(result.placements.editor.applicable).toBe(true);
    expect(result.placements.entry.applicable).toBe(true);
    expect(result.placements.embed.applicable).toBe(false);
    expect(result.placements.embed.visibleText).toBe('叶片');
  });

  it('keeps SVG text and station links when the embed container flattens a vector', () => {
    const result = adjudicateText('<svg viewBox="0 0 16 16"><a href="/species/svg"><text>图标</text></a></svg>叶片', 'svg-link');
    expect(result.verdict).toBe('release');
    expect(result.placements.editor.visibleText).toBe('图标叶片');
    expect(result.placements.embed.visibleText).toBe('图标叶片');
    expect(result.placements.embed.linkTargets).toEqual(['/species/svg']);
  });

  it('does not reject benign truncation and auto-closes the visible structure', () => {
    const result = adjudicateText('<span style="color:#333">叶柄长 8 cm', 'truncated');
    expect(result.verdict).toBe('release');
    expect(result.placements.editor.visibleText).toBe('叶柄长 8 cm');
  });

  it('keeps empty fragments at an explicit zero-text result', () => {
    const result = adjudicateText('', 'empty');
    expect(result.verdict).toBe('release');
    for (const placement of PLACEMENTS) {
      expect(result.placements[placement].visibleText).toBe('');
      expect(result.placements[placement].imageAlts).toEqual([]);
      expect(result.placements[placement].linkTargets).toEqual([]);
    }
  });

  it('rejects dangerous schemes and event attributes with locatable issues', () => {
    const result = adjudicateText('<a href="java&#115;cript:alert(1)">叶片</a>', 'danger');
    expect(result.verdict).toBe('reject');
    expect(result.issues[0].category).toBe('link-protocol');
    expect(result.issues[0].location.offsetStart).toBeGreaterThanOrEqual(0);
    expect(result.issues[0].location.token.length).toBeGreaterThan(0);

    const encodedColon = adjudicateText('<a href="javascript&colon;alert(1)">叶片</a>', 'encoded-colon');
    expect(encodedColon.verdict).toBe('reject');
    expect(encodedColon.issues[0].category).toBe('link-protocol');

    const event = adjudicateText('<img src="/images/a.png" alt="叶面" onerror="alert(1)">', 'event');
    expect(event.verdict).toBe('reject');
    expect(event.issues.some((issue) => issue.category === 'attribute-boundary')).toBe(true);
  });

  it('flags stray closing tags as attribution errors', () => {
    const result = adjudicateText('</span>叶片边缘', 'stray');
    expect(result.verdict).toBe('rewrite');
    expect(result.issues[0].category).toBe('text-attribution');
    expect(result.placements.editor.visibleText).toBe('叶片边缘');
  });

  it('marks active vector content as unpublishable', () => {
    const result = adjudicateText('<svg viewBox="0 0 16 16"><script>alert(1)</script><circle cx="8" cy="8" r="6"></circle></svg>叶片', 'svg-script');
    expect(result.verdict).toBe('reject');
    expect(result.issues.some((issue) => issue.category === 'inline-vector')).toBe(true);
    expect(result.placements.editor.visibleText).toBe('叶片');
  });
});

describe('corpus invariants', () => {
  it('has exactly three times the base scale and no legal false rejects', () => {
    const base = buildCorpus('base');
    const triple = buildCorpus('triple');
    expect(base.seeds).toHaveLength(1000);
    expect(triple.seeds).toHaveLength(3000);
    let legalFalseRejects = 0;
    let adversarialMisses = 0;
    const totals: Record<Verdict, number> = { release: 0, rewrite: 0, reject: 0 };
    for (const seed of base.seeds) {
      const result = adjudicateFragment(seed.source);
      totals[result.verdict] += 1;
      if (seed.expected.verdict === 'release' && result.verdict !== 'release') legalFalseRejects += 1;
      if (seed.expected.verdict !== 'release' && result.verdict === 'release') adversarialMisses += 1;
    }
    expect(legalFalseRejects).toBe(0);
    expect(adversarialMisses).toBe(0);
    expect(totals.release + totals.rewrite + totals.reject).toBe(1000);
  });

  it('is invariant under fragment order changes', () => {
    const seeds = buildCorpus('base').seeds.slice(0, 120);
    const forward = new Map(seeds.map((seed) => [seed.source.id, adjudicateFragment(seed.source)]));
    const reverse = new Map([...seeds].reverse().map((seed) => [seed.source.id, adjudicateFragment(seed.source)]));
    for (const [id, result] of forward) {
      const other = reverse.get(id);
      expect(other?.verdict).toBe(result.verdict);
      expect(other?.fingerprint).toBe(result.fingerprint);
      for (const placement of PLACEMENTS) {
        expect(other?.placements[placement].visibleText).toBe(result.placements[placement].visibleText);
        expect(other?.placements[placement].imageAlts).toEqual(result.placements[placement].imageAlts);
        expect(other?.placements[placement].linkTargets).toEqual(result.placements[placement].linkTargets);
      }
    }
  });

  it('moves only placement applicability when the nesting limit is tightened', () => {
    const seeds = buildCorpus('base').seeds;
    const deep = seeds.find((seed) => seed.source.title === '十层深层嵌套');
    expect(deep).toBeDefined();
    const standard = adjudicateFragment(deep!.source);
    const tight = adjudicateFragment(deep!.source, { editorMaxDepth: 3, entryMaxDepth: 3, embedMaxDepth: 3 });
    expect(tight.verdict).toBe(standard.verdict);
    expect(tight.verdict).toBe('release');
    expect(tight.placements.editor.applicable).toBe(false);
    expect(tight.placements.editor.visibleText).toBe(standard.placements.editor.visibleText);
  });

  it('keeps every non-release result traceable to a fragment offset', () => {
    const seeds = buildCorpus('base').seeds;
    for (const seed of seeds) {
      const result = adjudicateFragment(seed.source);
      if (result.verdict === 'release') {
        expect(result.issues).toHaveLength(0);
        continue;
      }
      expect(result.issues.length).toBeGreaterThan(0);
      for (const issue of result.issues) {
        expect(issue.location.offsetStart).toBeGreaterThanOrEqual(0);
        expect(issue.location.offsetEnd).toBeLessThanOrEqual(seed.source.text.length);
        expect(issue.location.line).toBeGreaterThanOrEqual(1);
        expect(issue.location.column).toBeGreaterThanOrEqual(1);
      }
    }
  });
});
