import assert from 'node:assert/strict';
import { test } from 'node:test';
import { auditEntry, auditEntries } from '../src/core/audit.js';
import { parseBlockText, projectVisibleText } from '../src/core/math-parser.js';
import type { EntryInput } from '../src/core/types.js';

function entry(overrides: Partial<EntryInput> = {}): EntryInput {
  return {
    id: 'TEST-001',
    bankId: 'BANK-TEST-001',
    provider: '单元测试提供方',
    questionNumber: 'Q-TEST-001',
    questionUrl: '/questions/Q-TEST-001',
    analysisUrl: '/questions/Q-TEST-001/analysis',
    sourceUrl: 'https://bank.example.test/sources/TEST-001',
    blocks: [{ id: 'b0', role: 'quiz-stem', text: '计算 $\\frac{1}{2}$。' }],
    ...overrides,
  };
}

test('解析嵌套分式、上下标并保留层级树', () => {
  const parsed = parseBlockText('$\\frac{x^{2}}{y_{3}}$ 与 $\\frac{\\frac{a}{b}}{c}$');
  assert.equal(parsed.errors.length, 0);
  assert.equal(projectVisibleText(parsed.nodes), 'x2y3 与 abc');

  const firstMath = parsed.nodes[0];
  assert.equal(firstMath?.kind, 'math');
  if (firstMath?.kind !== 'math') throw new Error('expected math');
  const fraction = firstMath.children[0];
  assert.equal(fraction?.kind, 'fraction');
  if (fraction?.kind !== 'fraction') throw new Error('expected fraction');
  assert.equal(fraction.numerator[1]?.kind, 'sup');
  assert.equal(fraction.denominator[1]?.kind, 'sub');

  const secondMath = parsed.nodes[2];
  if (secondMath?.kind !== 'math') throw new Error('expected second math');
  const outer = secondMath.children[0];
  if (outer?.kind !== 'fraction') throw new Error('expected outer fraction');
  assert.equal(outer.numerator[0]?.kind, 'fraction');
});

test('空公式段和单字符条目可被采信且树结构稳定', () => {
  const empty = auditEntry(entry({
    id: 'EMPTY',
    blocks: [{ id: 'b0', role: 'formula-card', text: '空公式：$ $' }],
  }));
  assert.equal(empty.verdict, 'accepted');
  const emptyMath = empty.model?.blocks[0]?.nodes.find((node) => node.kind === 'math');
  assert.equal(emptyMath?.kind, 'math');
  if (emptyMath?.kind === 'math') {
    assert.deepEqual(emptyMath.children, []);
  }

  const single = auditEntry(entry({
    id: 'SINGLE',
    blocks: [{ id: 'b0', role: 'paragraph', text: 'e' }],
  }));
  assert.equal(single.verdict, 'accepted');
  assert.deepEqual(single.model?.blocks[0]?.nodes[0], { kind: 'text', value: 'e' });
});

test('合法题号、解析和来源链接保持各自去向', () => {
  const result = auditEntry(entry({
    blocks: [{
      id: 'b0',
      role: 'quiz-stem',
      text: '题号 [Q-TEST-001](/questions/Q-TEST-001)，解析 [解析](/questions/Q-TEST-001/analysis)，来源 [题库来源](https://bank.example.test/sources/TEST-001)。',
    }],
  }));
  assert.equal(result.verdict, 'accepted', result.issues.map((issue) => issue.message).join('\n'));
  const links = JSON.stringify(result.model?.blocks[0]?.nodes);
  assert.match(links, /\/questions\/Q-TEST-001\/analysis/);
  assert.match(links, /https:\/\/bank\.example\.test\/sources\/TEST-001/);
});

test('非规范属性名对抗形态全部退回并定位', () => {
  const cases: EntryInput[] = [
    entry({ id: 'ATTR-1', attributes: { Data_Source: 'https://evil.example' } }),
    entry({ id: 'ATTR-2', attributes: { 'data.source': 'x' } }),
    entry({ id: 'ATTR-3', blocks: [{ id: 'b0', role: 'formula-card', text: '$x^2$\n{: data-render="frac" data-level="9"}' }] }),
    entry({ id: 'ATTR-4', blocks: [{ id: 'b0', role: 'formula-card', text: '<span data_source="x">**粗**</span>' }] }),
    entry({ id: 'ATTR-5', blocks: [{ id: 'b0', role: 'formula-card', text: 'x-data-level=3' }] }),
    entry({ id: 'ATTR-6', attributes: { 'onClick': 'alert(1)' } }),
  ];
  const results = auditEntries(cases);
  for (const result of results) {
    assert.equal(result.verdict, 'rejected', result.id);
    assert.ok(result.issues.some((issue) => issue.code === 'ATTRIBUTE_NAME'));
    for (const issue of result.issues) {
      assert.ok(issue.location.start >= 0);
      assert.ok(issue.location.end > issue.location.start || issue.location.path);
      assert.ok(issue.location.line >= 1);
      assert.ok(issue.providerHint.length > 0);
    }
  }
});

test('引用错配、危险协议和远程图片按引用去向退回', () => {
  const cases: EntryInput[] = [
    entry({ id: 'REF-1', blocks: [{ id: 'b0', role: 'explanation', text: '[解析](/questions/Q-OTHER/analysis)' }] }),
    entry({ id: 'REF-2', blocks: [{ id: 'b0', role: 'quiz-stem', text: '[[q:Q-OTHER]]' }] }),
    entry({ id: 'REF-3', blocks: [{ id: 'b0', role: 'quiz-stem', text: '![图](https://img.example.test/a.png)' }] }),
    entry({ id: 'REF-4', blocks: [{ id: 'b0', role: 'explanation', text: '[解析](javascript:alert(1))' }] }),
    entry({ id: 'REF-5', analysisUrl: '/questions/Q-OTHER/analysis' }),
  ];
  const results = auditEntries(cases);
  for (const result of results) {
    assert.equal(result.verdict, 'rejected', result.id);
    assert.ok(result.issues.some((issue) => issue.code === 'REFERENCE_DESTINATION'), `${result.id} ${result.issues.map((i) => i.code)}`);
  }
});

test('标记退化条目给出可见内容位置', () => {
  const result = auditEntry(entry({
    id: 'DEG-1',
    blocks: [{ id: 'b0', role: 'formula-card', text: '$\\frac{1{2}$' }],
  }));
  assert.equal(result.verdict, 'rejected');
  assert.ok(result.issues.some((issue) => issue.code === 'CONTENT_DEGRADATION'));
  assert.ok(result.issues.find((issue) => issue.code === 'CONTENT_DEGRADATION')?.location.token);
});

test('同一Id在不同提交次序下裁定一致', () => {
  const first = [entry({ id: 'A' }), entry({ id: 'B', attributes: { 'data-x': 1 } }), entry({ id: 'C' })];
  const second = [first[2]!, first[0]!, first[1]!];
  const byIdFirst = new Map(auditEntries(first).map((result) => [result.id, result]));
  const byIdSecond = new Map(auditEntries(second).map((result) => [result.id, result]));
  for (const id of ['A', 'B', 'C']) {
    const a = byIdFirst.get(id)!;
    const b = byIdSecond.get(id)!;
    assert.equal(a.verdict, b.verdict);
    assert.deepEqual(a.issues.map((issue) => [issue.code, issue.location.start, issue.location.end, issue.location.path]), b.issues.map((issue) => [issue.code, issue.location.start, issue.location.end, issue.location.path]));
  }
});
