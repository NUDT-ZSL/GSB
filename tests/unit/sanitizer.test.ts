import assert from 'node:assert/strict';
import { test } from 'node:test';
import { snippets } from '../../data/snippets';
import { linkedomDocument } from './linkedom-adapter';
import { sanitizeSnippet } from '../../src/sanitizer/sanitize';
import { AUDIT_RECORD_CAP, AuditTrail, pickStableSubset } from '../../src/sanitizer/audit-trail';

const doc = linkedomDocument();
const results = snippets.map((snippet) => sanitizeSnippet(snippet, doc));

test('裁定与预期安全标记一致', () => {
  for (const [idx, snippet] of snippets.entries()) {
    const result = results[idx]!;
    assert.equal(result.verdict, snippet.expectSafe ? 'admit' : 'reject', `${snippet.id} 裁定不符`);
  }
});

test('合法片段语义标签全部保留且不被整体移除', () => {
  for (const [idx, snippet] of snippets.entries()) {
    if (!snippet.expectSafe) continue;
    const result = results[idx]!;
    for (const tag of snippet.mustRetain) {
      assert.ok(result.retainedTags.includes(tag), `${snippet.id} 丢失语义标签 ${tag}`);
    }
    if (snippet.html.trim() !== '') {
      assert.ok(result.retainedText.trim().length > 0, `${snippet.id} 文本被整体移除`);
    }
  }
});

test('合法片段输出中不含事件属性、脚本或外联', () => {
  for (const [idx, snippet] of snippets.entries()) {
    if (!snippet.expectSafe) continue;
    const html = results[idx]!.safeHtml.toLowerCase();
    assert.doesNotMatch(html, /<script|on\w+\s*=|javascript:|vbscript:|<iframe|<svg|https?:\/\//, `${snippet.id} 输出仍有危险内容`);
  }
});

test('每条退回片段至少带一条可定位的危险依据', () => {
  for (const [idx, snippet] of snippets.entries()) {
    if (snippet.expectSafe) continue;
    const result = results[idx]!;
    const dangers = result.findings.filter((f) => f.severity === 'danger');
    assert.ok(dangers.length >= 1, `${snippet.id} 缺少退回依据`);
    for (const finding of dangers) {
      assert.ok(finding.category && finding.detail, `${snippet.id} 依据不完整`);
      assert.ok(finding.path.startsWith('root') || finding.path.includes('[') || finding.offset >= 0, `${snippet.id} 缺少位置`);
    }
  }
});

test('放行数与退回数之和等于片段总数', () => {
  const admitted = results.filter((r) => r.verdict === 'admit').length;
  const rejected = results.filter((r) => r.verdict === 'reject').length;
  assert.equal(admitted + rejected, snippets.length);
});

test('审计环缓冲有固定上限，扩容数据不突破上限', () => {
  const trail = new AuditTrail(AUDIT_RECORD_CAP);
  for (let i = 0; i < AUDIT_RECORD_CAP * 5; i += 1) {
    trail.record({ kind: 'context-transition', at: i, detail: `e-${i}` });
  }
  const snap = trail.snapshot();
  assert.equal(snap.cap, AUDIT_RECORD_CAP);
  assert.equal(snap.size, AUDIT_RECORD_CAP);
});

test('稳定子集大小固定且来自输入', () => {
  const subset = pickStableSubset(snippets);
  assert.equal(subset.length, 12);
  for (const item of subset) assert.ok(snippets.includes(item));
});

test('空片段与单字符片段均准入', () => {
  const empty = results.find((r) => r.id === 'L-13')!;
  const single = results.find((r) => r.id === 'L-14')!;
  assert.equal(empty.verdict, 'admit');
  assert.equal(single.verdict, 'admit');
  assert.equal(empty.safeHtml, '');
  assert.equal(single.safeHtml, '档');
});
