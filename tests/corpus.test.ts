import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { auditEntries, assertCompleteDecisions } from '../src/core/audit.js';
import { parseBlockText } from '../src/core/math-parser.js';
import type { BankEntry, CorpusFile } from '../src/core/types.js';

function loadProfile(profile: '060' | '240'): CorpusFile {
  const path = new URL(`../data/oracle/math-corpus-${profile}.json`, import.meta.url);
  return JSON.parse(readFileSync(path, 'utf8')) as CorpusFile;
}

for (const profile of ['060', '240'] as const) {
  test(`${profile} 语料全部裁定、Oracle 与界限一致`, () => {
    const corpus = loadProfile(profile);
    const entries = corpus.entries as BankEntry[];
    const results = auditEntries(entries);
    assert.equal(results.length, entries.length);
    assertCompleteDecisions(results);

    const byId = new Map(results.map((result) => [result.id, result]));
    let legalCount = 0;
    let legalRejected = 0;
    let adversarialCount = 0;
    let adversarialAccepted = 0;

    for (const entry of entries) {
      const result = byId.get(entry.id)!;
      assert.equal(result.verdict, entry.oracle.verdict, `${entry.id} verdict`);
      if (entry.oracle.expectedCode) {
        assert.ok(result.issues.some((issue) => issue.code === entry.oracle.expectedCode), `${entry.id} expected ${entry.oracle.expectedCode}`);
      }
      for (const issue of result.issues) {
        assert.ok(issue.category.length > 0);
        assert.ok(issue.providerHint.length > 0);
        assert.ok(issue.location.line >= 1);
        assert.ok(issue.location.column >= 1);
        assert.ok(issue.location.field.length > 0);
      }

      if (entry.oracle.legal) {
        legalCount += 1;
        if (result.verdict === 'rejected') legalRejected += 1;
      }
      if (entry.oracle.adversarial) {
        adversarialCount += 1;
        if (result.verdict === 'accepted') adversarialAccepted += 1;
      }

      if (entry.oracle.verdict === 'accepted') {
        for (const expectedBlock of entry.oracle.blockTrees ?? []) {
          const sourceBlock = entry.blocks.find((block) => block.id === expectedBlock.id);
          assert.ok(sourceBlock, `${entry.id} ${expectedBlock.id}`);
          if (!sourceBlock || sourceBlock.role === 'image') continue;
          const parsed = parseBlockText(sourceBlock.text);
          assert.deepEqual(parsed.nodes, expectedBlock.tree, `${entry.id} ${expectedBlock.id} tree`);
        }
      }
    }

    assert.equal(adversarialAccepted, 0);
    assert.ok(legalRejected / legalCount <= 0.05, `合法误退回 ${legalRejected}/${legalCount}`);
    if (profile === '060') {
      assert.equal(entries.length, 60);
      assert.ok(entries.some((entry) => entry.blocks.some((block) => block.role !== 'image' && block.text.includes('$ $'))));
      assert.ok(entries.some((entry) => entry.blocks.some((block) => block.role !== 'image' && block.text.trim() === 'e')));
    } else {
      assert.equal(entries.length, 240);
    }
  });

  test(`${profile} 乱序提交裁定与位置完全一致`, () => {
    const corpus = loadProfile(profile);
    const entries = corpus.entries as BankEntry[];
    const shuffled = [...entries].sort((left, right) => {
      const hash = (value: string): number => [...value].reduce((acc, char) => Math.imul(acc ^ char.charCodeAt(0), 2654435761) >>> 0, 0);
      return hash(left.id) - hash(right.id);
    });
    const normal = new Map(auditEntries(entries).map((result) => [result.id, result]));
    const reordered = new Map(auditEntries(shuffled).map((result) => [result.id, result]));
    assert.equal(reordered.size, entries.length);
    for (const entry of entries) {
      const a = normal.get(entry.id)!;
      const b = reordered.get(entry.id)!;
      assert.equal(a.verdict, b.verdict);
      assert.deepEqual(
        a.issues.map((issue) => [issue.code, issue.location.field, issue.location.path, issue.location.start, issue.location.end]),
        b.issues.map((issue) => [issue.code, issue.location.field, issue.location.path, issue.location.start, issue.location.end]),
      );
    }
  });
}
