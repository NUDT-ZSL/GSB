import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import {
  auditPage,
  parseCsv,
  processCsv,
  serializeCsv,
  sourceFragment,
  detectFieldReasons,
  AUDIT_CAP,
} from '../src/core/index';

const ROOT = join(import.meta.dirname, '..');

function readText(relative: string): string {
  return readFileSync(join(ROOT, relative), 'utf8');
}

interface OracleReason {
  category: string;
  field: string;
}

interface OracleRecord {
  index: number;
  recordNo: string;
  caseId: string;
  cells: Record<string, string>;
  verdict: 'pass' | 'quarantine';
  expectedReasons: OracleReason[];
}

interface Oracle {
  headers: string[];
  records: OracleRecord[];
}

function loadOracle(scale: 50 | 500): Oracle {
  return JSON.parse(readText(`data/oracle/tensile_records_${scale}.expected.json`)) as Oracle;
}

test('CSV 解析还原与生成器期望文本逐字符一致（50 与 500 两档）', () => {
  for (const scale of [50, 500] as const) {
    const csv = readText(`public/data/tensile_records_${scale}.csv`);
    const oracle = loadOracle(scale);
    const doc = parseCsv(csv);
    assert.deepEqual(doc.headers, oracle.headers, `scale ${scale} 表头一致`);
    assert.equal(doc.records.length, oracle.records.length, `scale ${scale} 记录数`);
    for (const expected of oracle.records) {
      const record = doc.records[expected.index - 1];
      assert.ok(record, `记录 ${expected.index} 存在`);
      oracle.headers.forEach((header, column) => {
        const actual = record.fields[column]?.value ?? '';
        assert.equal(
          actual,
          expected.cells[header],
          `scale ${scale} 记录 ${expected.index} 字段「${header}」逐字符一致`,
        );
      });
    }
  }
});

test('两档结论与设计标签一致，合法记录误隔离数为零', () => {
  for (const scale of [50, 500] as const) {
    const csv = readText(`public/data/tensile_records_${scale}.csv`);
    const oracle = loadOracle(scale);
    const batch = processCsv(csv, `tensile_records_${scale}.csv`);
    assert.equal(batch.records.length, oracle.records.length);
    let falseIsolatedLegal = 0;
    for (const expected of oracle.records) {
      const actual = batch.records[expected.index - 1];
      assert.equal(actual.recordNo, expected.recordNo);
      assert.equal(
        actual.rowVerdict,
        expected.verdict,
        `scale ${scale} 记录 ${expected.index}（${expected.caseId}）结论 ${expected.verdict}`,
      );
      if (expected.verdict === 'pass') {
        if (actual.reasons.length > 0) {
          falseIsolatedLegal += 1;
          assert.fail(
            `合法记录 ${expected.index}（${expected.caseId}）被误隔离：${actual.reasons
              .map((r) => `${r.category}@${r.field}`)
              .join(', ')}`,
          );
        }
      }
      for (const wanted of expected.expectedReasons) {
        const hit = actual.reasons.some((reason) => reason.category === wanted.category && reason.field === wanted.field);
        assert.ok(
          hit,
          `scale ${scale} 记录 ${expected.index}（${expected.caseId}）应命中 ${wanted.category}@${wanted.field}，实际 ${actual.reasons
            .map((r) => `${r.category}@${r.field}`)
            .join(',')}`,
        );
      }
    }
    assert.equal(falseIsolatedLegal, 0);
    const expectedPass = oracle.records.filter((r) => r.verdict === 'pass').length;
    const expectedQuarantine = oracle.records.length - expectedPass;
    assert.equal(batch.passCount, expectedPass);
    assert.equal(batch.quarantineCount, expectedQuarantine);
  }
});

test('500 条逐记录时延满足 p95≤12ms 且 max≤40ms', () => {
  const batch = processCsv(readText('public/data/tensile_records_500.csv'), '500');
  assert.equal(batch.timing.count, 500);
  assert.ok(batch.timing.p95Ms <= 12, `p95=${batch.timing.p95Ms}ms`);
  assert.ok(batch.timing.maxMs <= 40, `max=${batch.timing.maxMs}ms`);
});

test('重复处理同一批数据，结论与逐字段文本完全稳定', () => {
  const csv = readText('public/data/tensile_records_500.csv');
  const first = processCsv(csv, 'same.csv');
  const second = processCsv(csv, 'same.csv');
  for (let i = 0; i < first.records.length; i += 1) {
    const a = first.records[i];
    const b = second.records[i];
    assert.equal(a.rowVerdict, b.rowVerdict);
    assert.deepEqual(a.cells, b.cells);
    assert.deepEqual(
      a.reasons.map((r) => [r.category, r.field]),
      b.reasons.map((r) => [r.category, r.field]),
    );
  }
});

test('拒绝依据回读首页条数受固定上限约束，分页可按游标读取', () => {
  const batch = processCsv(readText('public/data/tensile_records_500.csv'), '500');
  assert.ok(batch.auditTotal > AUDIT_CAP, '500 档依据总数应超过单页上限以验证截断');
  assert.equal(batch.auditEntries.length, AUDIT_CAP);
  assert.equal(batch.auditEntries.length, Math.min(batch.auditTotal, AUDIT_CAP));
  const page = auditPage(batch, 0, 500);
  assert.equal(page.entries.length, AUDIT_CAP);
  assert.equal(page.cap, AUDIT_CAP);
  assert.equal(page.nextCursor, AUDIT_CAP);
  const second = auditPage(batch, AUDIT_CAP, AUDIT_CAP);
  assert.equal(second.entries.length, batch.auditTotal - AUDIT_CAP);
});

test('合法结构式、上下标、希腊字母与单位符号全部放行', () => {
  const legalSamples = [
    'H₂O、H₂SO₄、Fe₃C、Al₂O₃、Ca(OH)₂、Fe₃O₄',
    'Rₚ₀.₂ = 355 MPa；Rₘ = 490 MPa；E = 2.06×10⁵ MPa；A = 22%',
    '23 ± 2 ℃；120 kN；250 N/mm²；Φ10 mm；L₀ = 50 mm；0.0025 s⁻¹',
    'CH₃–CH₂–OH；–OH；–NH₂；–COOH；[–CH₂–CH₂–]ₙ；CH₂=CH₂；HC≡CH',
    'σ_b ≥ 400 MPa 且 δ₅ ≥ 14%；ΔL = L_u − L₀ ≈ 24 mm；−20 ℃～+80 ℃',
    '[–O–CH₂–CH₂–O–CO–C₆H₄–CO–]ₙ；mm²；cm³；m/s²',
    '旧记法 &lt;sub&gt;2&lt;/sub&gt; 为实体字面量，不是标签',
    '多行说明：\n第二行带缩进\n  含制表\t分隔与首尾空白  ',
    'H2SO4；Fe3C；Ca(OH)2；[Si-O]n；CH3-CH2-OH',
    '加载路径：弹性段 → 屈服平台 → 强化段 → 颈缩；∑ 1200 点',
  ];
  for (const sample of legalSamples) {
    const reasons = detectFieldReasons('备注', sample);
    assert.deepEqual(reasons, [], `合法描述被误判：${sample.slice(0, 40)} => ${reasons.map((r) => r.category).join(',')}`);
  }
});

test('各类危险标记字符串被精确识别到对应类别', () => {
  const cases: [string, string][] = [
    ['<script>alert(1)</script>', 'markup-structure'],
    ['<img src=x onerror=alert(1)>', 'event-handler'],
    ['<svg/onload=alert(1)>', 'markup-structure'],
    ['javascript:alert(1)', 'script-protocol'],
    ['vbscript:MsgBox(1)', 'script-protocol'],
    ['data:text/html,<script>x</script>', 'script-protocol'],
    ['<!-- 残留注释 -->', 'markup-structure'],
    ['<iframe src="x"></iframe>', 'markup-structure'],
    ['{{ledger.append(row)}}', 'template-marker'],
    ['${PROCESS_SECRET}', 'template-marker'],
    ['<%= x %>', 'template-marker'],
    ['[[RECALL-01]]', 'template-marker'],
    ['含\u0007响铃控制符', 'control-character'],
    ['含\u0000空字符', 'control-character'],
    ['室温\u000b异常', 'control-character'],
    ['onclick=submit()', 'event-handler'],
  ];
  for (const [value, category] of cases) {
    const reasons = detectFieldReasons('备注', value);
    assert.ok(
      reasons.some((reason) => reason.category === category),
      `「${value.slice(0, 32)}」应命中 ${category}，实际 ${reasons.map((r) => r.category).join(',')}`,
    );
  }
});

test('CSV 扫描器处理引号多行、双引号转义、CRLF、BOM 与源片段', () => {
  const source = '﻿记录序号,备注\r\nR1,"第一行\r\n第二行含 ""引号"""\r\nR2,"  首尾空白\t"\r\n';
  const doc = parseCsv(source);
  assert.equal(doc.hasBom, true);
  assert.deepEqual(doc.headers, ['记录序号', '备注']);
  assert.equal(doc.records.length, 2);
  assert.equal(doc.records[0].fields[1].value, '第一行\r\n第二行含 "引号"');
  assert.equal(doc.records[1].fields[1].value, '  首尾空白\t');
  const field = doc.records[0].fields[1];
  const fragment = sourceFragment(source, field);
  assert.equal(fragment, '"第一行\r\n第二行含 ""引号"""');
  assert.ok(fragment.startsWith('"'));
});

test('序列化与解析互逆且保留全部字符', () => {
  const headers = ['记录序号', '备注'];
  const rows = [
    { 记录序号: 'R1', 备注: '多行\n带,逗号与"引号"' },
    { 记录序号: 'R2', 备注: '\t 空白与控制\u0007' },
  ];
  const csv = serializeCsv(headers, rows);
  const doc = parseCsv(csv);
  assert.equal(doc.records[0].fields[1].value, rows[0].备注);
  assert.equal(doc.records[1].fields[1].value, rows[1].备注);
  const batch = processCsv(csv);
  assert.equal(batch.quarantineCount, 1);
  assert.equal(batch.records[1].reasons[0].category, 'control-character');
});
