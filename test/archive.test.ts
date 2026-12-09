import assert from 'node:assert/strict';
import { BoundedArchive, MAX_DETAIL, type ArchiveEntry } from '../src/core/archive';

let passed = 0;
function check(name: string, fn: () => void): void {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

function rejectEntry(id: string): ArchiveEntry {
  return {
    id,
    threat: 'probe',
    verdict: 'reject',
    reasons: [
      { kind: 'unsafe-link', selector: 'a', declared: 'javascript:x', parsed: 'javascript:x', reason: 'forbidden-protocol' },
    ],
    externalRequests: [],
  };
}

check('退回/对外请求明细不超过 MAX_DETAIL 上限', () => {
  const archive = new BoundedArchive();
  for (let i = 0; i < MAX_DETAIL + 50; i += 1) archive.add(rejectEntry(`f${i}`));
  assert.equal(archive.entries.length, MAX_DETAIL);
  assert.equal(archive.summary().droppedDetailCount, 50);
});

check('仅通过片段不产生明细，只累加计数', () => {
  const archive = new BoundedArchive();
  for (let i = 0; i < 1000; i += 1) {
    archive.add({ id: `p${i}`, threat: 'legal', verdict: 'pass', reasons: [], externalRequests: [] });
  }
  assert.equal(archive.entries.length, 0);
  assert.equal(archive.summary().passOnlyCount, 1000);
});

check('环形覆盖保留最新条目', () => {
  const archive = new BoundedArchive();
  for (let i = 0; i < MAX_DETAIL + 5; i += 1) archive.add(rejectEntry(`f${i}`));
  assert.equal(archive.entries[0].id, 'f5');
  assert.equal(archive.entries[MAX_DETAIL - 1].id, `f${MAX_DETAIL + 4}`);
});

console.log(`\n${passed} 个留档边界测试全部通过`);
