import test from 'node:test';
import assert from 'node:assert/strict';
import { buildCorpus } from '../src/core/corpus-generator.js';
import { processBatch } from '../src/core/pipeline.js';
import { compareBatchToReference } from '../src/core/compare.js';
import { buildFailureDigest } from '../src/core/failure-summary.js';

const corpus = buildCorpus(1);
const result = processBatch(corpus.batch);
const comparison = compareBatchToReference(result, corpus.reference, corpus.manifest);

test('400 条核心归属与独立参照零差异且裁定分区完整', () => {
  assert.equal(result.total, 400);
  assert.equal(result.acceptedCount + result.rejectedCount, 400);
  assert.equal(comparison.mismatchCount, 0, comparison.mismatches.slice(0, 5).map((item) => item.message).join('\n'));
  assert.equal(comparison.falseRejects.length, 0);
  assert.equal(comparison.missedMutations.length, 0);
});

test('跨行合并的世代文字归属被跨越的首行单元和网格列', () => {
  const g001 = result.analyses.find((analysis) => analysis.input.id === 'G-001');
  assert.ok(g001);
  const generation = g001.attribution.items.find((item) => item.kind === 'text' && item.text === '三世');
  assert.ok(generation);
  assert.equal(generation.gridRow, 1);
  assert.equal(generation.gridCol, 0);
  assert.equal(generation.rowspan, 2);
  assert.equal(generation.role, 'generation');
  assert.match(generation.cellPath, /table>tbody>tr:nth-of-type\(1\)>td:nth-of-type\(1\)/);

  const shouren = g001.attribution.items.find((item) => item.kind === 'link' && item.text === '张守仁');
  const chengye = g001.attribution.items.find((item) => item.kind === 'link' && item.text === '张承业');
  assert.ok(shouren && chengye);
  assert.equal(shouren.gridRow, 1);
  assert.equal(shouren.gridCol, 1);
  assert.equal(chengye.gridRow, 2);
  assert.equal(chengye.gridCol, 1);
});

test('32 条变异片段全部拒绝并带可定位字节依据', () => {
  const mutationIds = corpus.manifest.fragments.filter((fragment) => fragment.expectedVerdict === 'reject').map((fragment) => fragment.id);
  assert.equal(mutationIds.length, 32);
  for (const id of mutationIds) {
    const analysis = result.analyses.find((item) => item.input.id === id);
    assert.ok(analysis, id);
    assert.equal(analysis.verdict, 'reject', id);
    assert.ok(analysis.issues.length > 0, id);
    const issue = analysis.issues[0];
    assert.ok(issue.category, id);
    assert.ok(issue.path, id);
    assert.ok(issue.range.byteStart >= 0, id);
    assert.ok(issue.range.byteEnd <= analysis.byteLength, id);
  }
});

test('同一世系重复提交合并后文字并集一致且只生成一个世系卡', () => {
  const group = result.duplicateGroups.find((item) => item.groupId === 'DUP-LIN-DUP-HE-09');
  assert.ok(group);
  assert.deepEqual(group.sourceFragmentIds, ['G-005', 'G-006']);
  const lineage = result.mergedLineages.find((item) => item.lineageId === 'LIN-DUP-HE-09');
  assert.ok(lineage);
  assert.equal(lineage.sourceFragmentIds.length, 2);
  const representative = result.analyses.find((analysis) => analysis.input.id === 'G-005');
  assert.ok(representative);
  const representativeTextCount = representative.attribution.items.filter((item) => item.kind === 'text').length;
  assert.equal(lineage.uniqueTextCount, representativeTextCount);
  assert.ok(lineage.mergedHtml.includes('何观澜'));
  assert.equal((lineage.mergedHtml.match(/何观澜/g) ?? []).length, 1);
  assert.equal((lineage.mergedHtml.match(/>北支</g) ?? []).length, 2);
});

test('失败定位摘要总量不超过 256 KiB 且保留片段与区间', () => {
  const entries = Array.from({ length: 500 }, (_, index) => ({
    fragmentId: `BATCH-FAIL-${String(index + 1).padStart(4, '0')}`,
    lineageId: `LIN-${index % 20}`,
    byteStart: index * 128,
    byteEnd: index * 128 + 64,
    category: 'unadjudicable' as const,
    path: `html/table/tbody/tr[${(index % 8) + 1}]/td[${(index % 4) + 1}]`,
    reason: '结构无法裁定，需要按片段标识和字节区间缩小重提范围。',
  }));
  const digest = buildFailureDigest(entries, 'test-batch');
  assert.ok(digest.summaryBytes <= 256 * 1024);
  assert.ok(digest.entries.length > 0);
  assert.ok(digest.entries.every((entry) => entry.fragmentId && entry.byteEnd > entry.byteStart));
});

test('三倍语料保持约 1200 条和同比例变异/重复形态', () => {
  const scaleCorpus = buildCorpus(3);
  assert.equal(scaleCorpus.batch.fragments.length, 1200);
  assert.equal(scaleCorpus.manifest.totals.mutation, 96);
  assert.ok(scaleCorpus.manifest.totals.duplicateGroups >= 30);
});
