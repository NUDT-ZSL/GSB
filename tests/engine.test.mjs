import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  runBatch,
  verifyAgainstCriteria,
  unwrapEncoding,
  extractFields,
  adjudicatePackage,
  buildShiftConclusions,
  decisionStableKey,
} from '../dist/core/index.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const readJson = (rel) => JSON.parse(readFileSync(join(ROOT, rel), 'utf8'));

const batch = readJson('data/batch/batch.json');
const criteria = readJson('data/criteria/acceptance-criteria.json');

test('多次再编码链接被归一化回站内真实去向', () => {
  const triple = '/evidence/EV-1?file=%25252Fresources%25252Fp.png&amp;mode=full';
  const result = unwrapEncoding(triple);
  assert.equal(result.value.includes('%'), false);
  assert.ok(result.value.includes('/resources/p.png'));
  assert.ok(result.value.includes('&mode=full'));
  assert.ok(result.rounds >= 3);
});

test('字段抽取识别编号与时段并归一化', () => {
  const fields = extractFields('故障描述：测试故障\n部位编号：B-3F-021\n预约时段：2026-12-10 9:00-11:00');
  assert.equal(fields.locationCode, 'B-3F-021');
  assert.equal(fields.appointmentSlot, '2026-12-10 09:00-11:00');
  assert.equal(fields.description, '测试故障');
});

test('矛盾包按平台优先级采信富文本新编号', () => {
  const pkg = batch.packages.find((p) => p.packageId === 'PKG-005');
  const decision = adjudicatePackage(pkg, batch);
  assert.equal(decision.verdict, 'accept');
  assert.equal(decision.selectedRepresentationId, 'r-html');
  assert.equal(decision.fields.locationCode, 'B-3F-021');
  assert.equal(decision.fields.appointmentSlot, '2026-12-10 09:00-11:00');
  assert.ok(decision.contradictions.some((c) => c.field === 'locationCode'));
});

test('未声明来源富文本站外链接被退回并定位公告语境', () => {
  const pkg = batch.packages.find((p) => p.packageId === 'PKG-025');
  const decision = adjudicatePackage(pkg, batch);
  assert.equal(decision.verdict, 'reject');
  assert.equal(decision.landing.representationId, 'r-html');
  assert.equal(decision.landing.primaryCarrier, 'announcement-preview');
  assert.ok(decision.reasons.includes('undeclared-source'));
  assert.ok(decision.links.some((link) => link.kind === 'external' && link.canonical.includes('evil-example.net')));
});

test('未声明仅位图包同样零准入并定位备注语境', () => {
  const pkg = batch.packages.find((p) => p.packageId === 'PKG-030');
  const decision = adjudicatePackage(pkg, batch);
  assert.equal(decision.verdict, 'reject');
  assert.equal(decision.selectedRepresentationId, 'r-image');
  assert.equal(decision.landing.primaryCarrier, 'note-editor');
});

test('完整批次与口径清单零不一致且重复运行稳定', () => {
  const run1 = runBatch(batch);
  const run2 = runBatch(batch);
  const verification = verifyAgainstCriteria(batch, criteria, run1.decisions);
  assert.equal(verification.mismatchCount, 0, JSON.stringify(verification.mismatches, null, 2));
  assert.equal(verification.falseRejectRate, 0);
  assert.deepEqual(run1.decisions.map(decisionStableKey), run2.decisions.map(decisionStableKey));
});

test('出口结论与逐包裁定严格一致', () => {
  const run = runBatch(batch);
  const conclusions = buildShiftConclusions(run.decisions);
  assert.equal(conclusions.consistent, true);
  assert.equal(conclusions.noteDelivery.go, false);
  assert.equal(conclusions.noteDelivery.blocked, 6);
  assert.equal(conclusions.noteDelivery.accepted, 24);
  assert.equal(conclusions.announcementSync.blocked, 6);
});

test('四倍规模批次保持零不一致与确定性', () => {
  const scaleBatch = readJson('data-scale4/batch.json');
  const scaleCriteria = readJson('data-scale4/acceptance-criteria.json');
  const run1 = runBatch(scaleBatch);
  const run2 = runBatch(scaleBatch);
  const verification = verifyAgainstCriteria(scaleBatch, scaleCriteria, run1.decisions);
  assert.equal(scaleBatch.packages.length, 120);
  assert.equal(verification.mismatchCount, 0);
  assert.equal(verification.falseRejectRate, 0);
  assert.deepEqual(run1.decisions.map(decisionStableKey), run2.decisions.map(decisionStableKey));
  assert.ok(run1.p95Ms <= 150 && run1.maxMs <= 600);
});
