import { test } from 'node:test';
import assert from 'node:assert/strict';
import { adjudicateBatch, adjudicateFragment, measurePerFragmentLatency } from '../src/core/admission.js';
import { baseFragments, catalogEntries } from '../src/generated/corpus.js';
import { expandCorpusForScale } from '../src/core/scale.js';
import { parseStrictFragment } from '../src/core/parser.js';
import scaleSnapshot from '../data/corpus.scale.json';
import type { CatalogEntry, FragmentRecord } from '../src/core/types.js';

test('base corpus has complete two-tier verdicts and exact legal text', () => {
  const report = adjudicateBatch(baseFragments, 'base');

  assert.equal(report.total, 24);
  assert.equal(report.publicCount + report.returnCount, report.total);
  assert.equal(report.publicCount, 18);
  assert.equal(report.returnCount, 6);
  assert.equal(report.legalTotal, 18);
  assert.equal(report.legalRejected, 0);
  assert.equal(report.legalPublic, 18);
  assert.equal(report.suspiciousTotal, 6);
  assert.equal(report.suspiciousReleased, 0);

  for (const fragment of baseFragments) {
    const result = report.results.find((item) => item.id === fragment.id);
    assert.ok(result, `missing result for ${fragment.id}`);
    assert.equal(result.decision, fragment.expectedDecision);

    if (fragment.kind === 'legal-reference') {
      assert.equal(result.issues.length, 0, `${fragment.id} should be admitted: ${result.issues.map((i) => i.message).join('; ')}`);
      assert.equal(result.visibleText, fragment.expectedVisibleText, `${fragment.id} visible text differs`);
      assert.ok(result.safeTree && result.safeTree.length > 0);
    } else {
      assert.ok(result.issues.length > 0, `${fragment.id} must have a locatable rejection`);
      const categories = new Set(result.issues.map((issue) => issue.category));
      for (const expectedCategory of fragment.expectedCategories ?? []) {
        assert.ok(categories.has(expectedCategory), `${fragment.id} missing ${expectedCategory}`);
      }
      for (const issue of result.issues) {
        assert.ok(['attribute', 'element', 'text'].includes(issue.category));
        assert.ok(issue.position.start >= 0 && issue.position.end > issue.position.start);
        assert.match(issue.position.approximate, /第 \d+ 行第 \d+ 列/);
        assert.ok(issue.repairHint.length > 0);
      }
    }
  }
});

test('quote and event attribute breakout is located in attribute context', () => {
  const fragment = baseFragments.find((item) => item.id === 'FR-BAD-001');
  assert.ok(fragment);
  const result = adjudicateFragment(fragment);
  assert.equal(result.decision, 'return');
  assert.ok(result.issues.some((issue) => issue.code === 'ATTRIBUTE_BREAKOUT' && issue.category === 'attribute'));
  assert.ok(result.issues.some((issue) => issue.code === 'EXECUTABLE_ATTRIBUTE' && issue.category === 'attribute'));
});

test('container escaping markup is rejected at element hierarchy', () => {
  const fragment = baseFragments.find((item) => item.id === 'FR-BAD-005');
  assert.ok(fragment);
  const result = adjudicateFragment(fragment);
  assert.equal(result.decision, 'return');
  assert.ok(result.issues.some((issue) => issue.category === 'element'));
  assert.ok(result.issues.some((issue) => ['UNEXPECTED_CLOSING_TAG', 'HIERARCHY_MISMATCH', 'DISALLOWED_ELEMENT'].includes(issue.code)));
});

test('legitimate Unicode superscripts and coordinate punctuation survive parsing', () => {
  const legal = baseFragments.find((item) => item.id === 'FR-OK-001');
  assert.ok(legal);
  const result = adjudicateFragment(legal);
  assert.equal(result.decision, 'public');
  assert.match(result.visibleText, /M31 仙女座星系/);
  assert.match(result.visibleText, /00h42m44\.33s/);
  assert.match(result.visibleText, /\+41°16′07\.5″/);
  assert.match(result.visibleText, /×106 单位/);
  assert.ok(result.visibleText.includes("Barnard's Star") === false);

  const barnard = baseFragments.find((item) => item.id === 'FR-OK-010');
  assert.ok(barnard);
  const barnardResult = parseStrictFragment(adjudicateFragment(barnard).raw);
  assert.equal(barnardResult.issues.length, 0);
  assert.ok(barnardResult.visibleText.includes("Barnard's Star"));
  assert.ok(barnardResult.visibleText.includes('10.3 arcsec/yr'));
});

test('three-times scale preserves adjudication boundaries and latency distribution', () => {
  const scale = expandCorpusForScale(baseFragments, catalogEntries, 3);
  assert.equal(scale.fragments.length, 72);
  assert.equal(scale.catalogEntries.length, 54);
  const report = adjudicateBatch(scale.fragments, 'scale');
  assert.equal(report.total, 72);
  assert.equal(report.publicCount, 54);
  assert.equal(report.returnCount, 18);
  assert.equal(report.legalRejected, 0);
  assert.equal(report.suspiciousReleased, 0);
  assert.equal(report.publicCount + report.returnCount, report.total);

  const baseLatency = measurePerFragmentLatency(baseFragments, 11);
  const scaleLatency = measurePerFragmentLatency(scale.fragments, 11);
  assert.ok(scaleLatency.medianByFragmentP95 <= baseLatency.medianByFragmentP95 * 2 + 0.05);

  const snapshotFragments = scaleSnapshot.fragments as unknown as FragmentRecord[];
  const snapshotCatalogEntries = scaleSnapshot.catalogEntries as unknown as CatalogEntry[];
  assert.equal(snapshotFragments.length, 72);
  assert.equal(snapshotCatalogEntries.length, 54);
  const snapshotReport = adjudicateBatch(snapshotFragments, 'scale');
  assert.equal(snapshotReport.publicCount, 54);
  assert.equal(snapshotReport.returnCount, 18);
  assert.equal(snapshotReport.legalRejected, 0);
  assert.equal(snapshotReport.suspiciousReleased, 0);
});

test('strict parser rejects executable markup but accepts declared sup tree', () => {
  const accepted = parseStrictFragment(
    '<span class="obs-fragment" data-fragment-id="X"><strong>名</strong><span>RA 01h</span>×10<sup>−3</sup></span>',
  );
  assert.equal(accepted.issues.length, 0);
  assert.equal(accepted.visibleText, '名RA 01h×10−3');

  const attacked = parseStrictFragment('<span class="obs-fragment" onclick="steal()">x</span>');
  assert.ok(attacked.issues.some((issue) => issue.code === 'EXECUTABLE_ATTRIBUTE'));
});
