import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  adjudicateBatch,
  adjudicateFragment,
  sanitizeSource,
  type FragmentInput,
  type IssueCategory,
  type OracleFile,
  type RuntimeCorpusFile,
} from '../src/core/index.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const CATEGORIES: IssueCategory[] = [
  'hidden-focus-order',
  'external-reference',
  'embedded-vector',
  'entity-stack',
];

function loadProfile(profile: 'base' | 'triple'): {
  corpus: RuntimeCorpusFile;
  oracle: OracleFile;
  batch: ReturnType<typeof adjudicateBatch>;
} {
  const corpus = JSON.parse(readFileSync(join(ROOT, 'public', 'data', `${profile}.json`), 'utf8')) as RuntimeCorpusFile;
  const oracle = JSON.parse(readFileSync(join(ROOT, 'data', 'oracle', `${profile}.json`), 'utf8')) as OracleFile;
  const batch = adjudicateBatch(corpus.fragments, { profile });
  return { corpus, oracle, batch };
}

function oracleKey(fragment: { id: string; fixtureId: string }): string {
  return `${fragment.id}\u0000${fragment.fixtureId}`;
}

for (const profile of ['base', 'triple'] as const) {
  test(`${profile}: 逐条决定、类别与双态范围同 Oracle 一致`, () => {
    const { corpus, oracle, batch } = loadProfile(profile);
    assert.equal(corpus.count, oracle.total);
    assert.equal(batch.results.length, oracle.total);
    const byKey = new Map(batch.results.map((result) => [oracleKey(result), result]));
    const problems: string[] = [];
    for (const expected of oracle.fragments) {
      const actual = byKey.get(oracleKey(expected));
      if (!actual) {
        problems.push(`缺少 ${expected.id}/${expected.fixtureId}`);
        continue;
      }
      if (actual.decision !== expected.expectDecision) problems.push(`${expected.id} decision`);
      if (actual.category !== expected.expectCategory) problems.push(`${expected.id} category`);
      if (actual.preview.mode !== expected.expectPreview.mode) problems.push(`${expected.id} preview mode`);
      if (actual.active.mode !== expected.expectActive.mode) problems.push(`${expected.id} active mode`);
      if (actual.preview.inert !== true) problems.push(`${expected.id} preview not inert`);
      if (actual.preview.focusOrder.length || actual.preview.hitTargets.length || actual.preview.tooltips.length) {
        problems.push(`${expected.id} preview leaked scope`);
      }
      if (JSON.stringify(actual.active.focusOrder) !== JSON.stringify(expected.expectActive.focusOrder)) {
        problems.push(`${expected.id} focus ${JSON.stringify(actual.active.focusOrder)} != ${JSON.stringify(expected.expectActive.focusOrder)}`);
      }
      if (JSON.stringify(actual.active.hitTargets) !== JSON.stringify(expected.expectActive.hitTargets)) {
        problems.push(`${expected.id} hit`);
      }
      if (JSON.stringify(actual.active.tooltips) !== JSON.stringify(expected.expectActive.tooltips)) {
        problems.push(`${expected.id} tips`);
      }
    }
    assert.deepEqual(problems.slice(0, 20), []);

    assert.equal(batch.summary.total, oracle.total);
    assert.equal(batch.summary.release, oracle.summary.release);
    assert.equal(batch.summary.rewrite, oracle.summary.rewrite);
    assert.equal(batch.summary.reject, oracle.summary.reject);
    assert.equal(batch.summary.release + batch.summary.rewrite + batch.summary.reject, batch.summary.total);
    assert.equal(batch.summary.legal, oracle.summary.legal);
    assert.equal(batch.summary.legalRejected, 0);
    for (const category of CATEGORIES) {
      assert.equal(batch.summary.categoryCounts[category], oracle.summary.byCategory[category]);
    }
  });

  test(`${profile}: 每条非放行裁定均有四类之一与片段内定位`, () => {
    const { batch, corpus } = loadProfile(profile);
    const sourceById = new Map(corpus.fragments.map((fragment) => [oracleKey(fragment), fragment.source]));
    for (const result of batch.results) {
      if (result.decision === 'release') {
        assert.equal(result.issues.length, 0);
        continue;
      }
      assert.ok(result.category && CATEGORIES.includes(result.category));
      assert.ok(result.issues.length > 0);
      const source = sourceById.get(oracleKey(result)) ?? '';
      for (const issue of result.issues) {
        assert.ok(CATEGORIES.includes(issue.category));
        assert.ok(issue.message.length > 0);
        assert.ok(issue.evidence.length > 0);
        assert.ok(issue.location.start >= 0 && issue.location.start <= source.length);
        assert.ok(issue.location.end >= issue.location.start && issue.location.end <= source.length);
        assert.ok(issue.location.line >= 1 && issue.location.column >= 1);
        assert.ok(issue.location.field.length > 0);
      }
    }
  });

  test(`${profile}: 空片段、纯文本、仅 tabindex、截断与深层嵌套均有独立结论`, () => {
    const { batch } = loadProfile(profile);
    for (const morphology of ['empty', 'text-only', 'tabindex-only', 'truncated', 'deep']) {
      const matching = batch.results.filter((result) => result.morphology === morphology);
      assert.ok(matching.length > 0, `缺少形态 ${morphology}`);
      for (const result of matching) {
        assert.equal(result.decision, 'release');
        assert.equal(result.preview.mode, 'suppressed');
        assert.equal(result.active.mode, 'effective');
        if (morphology === 'empty' || morphology === 'text-only') {
          assert.deepEqual(result.active.focusOrder, []);
          assert.deepEqual(result.active.hitTargets, []);
          assert.deepEqual(result.active.tooltips, []);
        }
        if (morphology === 'tabindex-only' || morphology === 'truncated') {
          assert.equal(result.active.focusOrder.length, 1);
          assert.equal(result.active.hitTargets.length, 1);
        }
      }
    }
  });
}

test('重复回填按片段编号返回相同裁定，且总数不丢条', () => {
  const { corpus, batch } = loadProfile('base');
  assert.ok(batch.summary.duplicateOccurrences > 0);
  const duplicates = corpus.fragments.filter((fragment) => fragment.duplicateOf);
  assert.ok(duplicates.length > 0);
  for (const fragment of duplicates.slice(0, 25)) {
    const first = batch.byId.get(fragment.id);
    const repeated = adjudicateFragment(fragment);
    assert.ok(first);
    assert.equal(repeated.decision, first.decision);
    assert.equal(repeated.category, first.category);
    assert.deepEqual(repeated.active.focusOrder, first.active.focusOrder);
    assert.deepEqual(repeated.active.hitTargets, first.active.hitTargets);
    assert.deepEqual(repeated.active.tooltips, first.active.tooltips);
  }
});

test('批次顺序变化不改变逐条结论', () => {
  const { corpus, batch } = loadProfile('base');
  const shuffled: FragmentInput[] = [...corpus.fragments].reverse();
  const next = adjudicateBatch(shuffled, { profile: 'base' });
  const baseline = new Map(batch.results.map((result) => [oracleKey(result), result]));
  for (const result of next.results) {
    const expected = baseline.get(oracleKey(result));
    assert.ok(expected);
    assert.equal(result.decision, expected.decision);
    assert.equal(result.category, expected.category);
    assert.deepEqual(result.active.focusOrder, expected.active.focusOrder);
    assert.deepEqual(result.active.hitTargets, expected.active.hitTargets);
    assert.deepEqual(result.active.tooltips, expected.active.tooltips);
  }
});

test('白名单输出不含脚本、事件属性、隐藏焦点或外部资源', () => {
  for (const profile of ['base', 'triple'] as const) {
    const { batch } = loadProfile(profile);
    for (const result of batch.results) {
      assert.doesNotMatch(result.sanitizedHtml, /<script\b|<iframe\b|<object\b|<embed\b|<foreignObject\b/i);
      assert.doesNotMatch(result.sanitizedHtml, /\son[a-z]+\s*=/i);
      assert.doesNotMatch(result.sanitizedHtml, /(?:javascript|vbscript|data|file|blob):/i);
      assert.doesNotMatch(result.sanitizedHtml, /(?:src|href)\s*=\s*["']?(?:https?:)?\/\//i);
      if (result.decision === 'rewrite') {
        assert.deepEqual(result.active.focusOrder, []);
        assert.deepEqual(result.active.hitTargets, []);
        assert.deepEqual(result.active.tooltips, []);
      }
    }
  }
});

test('对抗输入失败闭合且不抛异常', () => {
  const probes = [
    '',
    '<',
    '<span',
    '<span tabindex="0" style="display:none">隐藏',
    '<a href="javascript:alert(1)">x</a>',
    '<img src="https://outside.invalid/x" onerror="window.__LIGHT_CUE_CANARY__=1">',
    '<svg><foreignObject><div>x</div></foreignObject></svg>',
    '&amp;lt;script&amp;gt;window.__LIGHT_CUE_CANARY__=2&amp;lt;/script&amp;gt;',
    '&#38;#60;iframe src=//outside.invalid&#38;#62;',
    '<span tabindex="0" data-cue-focus="ok">合法',
    '&nbsp;'.repeat(5000),
    '<div>'.repeat(300) + '深层' + '</div>'.repeat(300),
  ];
  for (const source of probes) {
    assert.doesNotThrow(() =>
      adjudicateFragment({
        id: 'probe',
        fixtureId: 'L-PROBE',
        sceneNo: 'S00',
        source,
      }),
    );
    const result = adjudicateFragment({
      id: 'probe',
      fixtureId: 'L-PROBE',
      sceneNo: 'S00',
      source,
    });
    assert.ok(['release', 'rewrite', 'reject'].includes(result.decision));
    assert.equal(result.preview.inert, true);
  }
});

test('仅 tabindex 与截断输入生成稳定焦点/命中 token', () => {
  const tab = adjudicateFragment({
    id: 'tab',
    fixtureId: 'L-TAB',
    sceneNo: 'S01',
    source: '<span tabindex="0" data-cue-focus="TAB-1" data-cue-target="HIT-1">仅 tabindex',
  });
  assert.equal(tab.decision, 'release');
  assert.deepEqual(tab.active.focusOrder, ['TAB-1']);
  assert.deepEqual(tab.active.hitTargets, ['HIT-1']);
  assert.deepEqual(tab.active.tooltips, []);
});

test('安全 SVG 保留本地图元但不产生焦点或资源范围', () => {
  const model = sanitizeSource(
    '<div><svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="#c33"></circle></svg><span>图例</span></div>',
  );
  assert.match(model.html, /<svg/);
  assert.match(model.html, /<circle/);
  assert.deepEqual(model.focusOrder, []);
  assert.deepEqual(model.hitTargets, []);
  assert.deepEqual(model.tooltips, []);
});

test('同源绝对灯位链接归一为站内链接并保持焦点可达', () => {
  const result = adjudicateFragment(
    {
      id: 'same-origin',
      fixtureId: 'L-SAME',
      sceneNo: 'S01',
      source:
        '<a href="http://127.0.0.1:4197/lights/L-SAME" tabindex="0" data-cue-focus="F-SAME" data-cue-target="H-SAME">同源灯位</a>',
    },
    'http://127.0.0.1:4197',
  );
  assert.equal(result.decision, 'release');
  assert.deepEqual(result.active.focusOrder, ['F-SAME']);
  assert.deepEqual(result.active.hitTargets, ['H-SAME']);
  assert.match(result.sanitizedHtml, /href="\/lights\/L-SAME"/);
});

test('站内图片引用可保留，站外图片引用失败闭合', () => {
  const local = adjudicateFragment({
    id: 'local-image',
    fixtureId: 'L-IMG',
    sceneNo: 'S01',
    source: '<img src="/refs/plot.svg" alt="灯位图" width="120" height="80">',
  });
  assert.equal(local.decision, 'release');
  assert.match(local.sanitizedHtml, /src="\/refs\/plot\.svg"/);
  assert.match(local.sanitizedHtml, /alt="灯位图"/);
  const external = adjudicateFragment({
    id: 'external-image',
    fixtureId: 'L-IMG2',
    sceneNo: 'S01',
    source: '<img src="https://outside.invalid/plot.svg" alt="越界图">',
  });
  assert.equal(external.decision, 'reject');
  assert.equal(external.category, 'external-reference');
});
