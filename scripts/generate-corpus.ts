import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { adjudicateFragment } from '../src/core/adjudicate.js';
import { buildCorpus, type Seed } from './corpus-content.js';
import type {
  CorpusFile,
  FragmentExpectation,
  OracleEntry,
  OracleFile,
  Placement,
  Scale,
  Verdict,
} from '../src/core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const generatedAt = '2026-12-11T00:00:00.000Z';
const PLACEMENTS: Placement[] = ['editor', 'entry', 'embed'];

function workspace(): { commit: string; recordId: string } {
  try {
    const parsed = JSON.parse(readFileSync(resolve(root, 'artifacts/workspace.json'), 'utf8')) as {
      sha?: string;
      uploadRecordId?: string;
    };
    return {
      commit: parsed.sha ?? '064a9306baa59ce14c3ca448a71b1729399e7d7f',
      recordId: parsed.uploadRecordId ?? 'reczz28jqmfguSsX',
    };
  } catch {
    return {
      commit: '064a9306baa59ce14c3ca448a71b1729399e7d7f',
      recordId: 'reczz28jqmfguSsX',
    };
  }
}

function sha256(content: string): string {
  return createHash('sha256').update(content).digest('hex');
}

function sameArray(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function verifySeed(seed: Seed): {
  counts: Record<Verdict, number>;
  actual: ReturnType<typeof adjudicateFragment>;
} {
  const actual = adjudicateFragment(seed.source);
  const expected = seed.expected;
  if (actual.verdict !== expected.verdict) {
    throw new Error(`${seed.source.id} 裁定不一致：期望 ${expected.verdict}，实际 ${actual.verdict}；${actual.issues.map((issue) => issue.code).join(',')}`);
  }
  const actualCategories = [...new Set(actual.issues.map((issue) => issue.category))].sort();
  const expectedCategories = [...expected.categories].sort();
  if (!sameArray(actualCategories, expectedCategories)) {
    throw new Error(`${seed.source.id} 问题类别不一致：期望 ${expectedCategories.join(',')}，实际 ${actualCategories.join(',')}`);
  }
  for (const placement of PLACEMENTS) {
    const expectedPlacement = expected[placement];
    const actualPlacement = actual.placements[placement];
    if (actualPlacement.applicable !== expectedPlacement.applicable) {
      throw new Error(`${seed.source.id} ${placement} 适用性不一致：期望 ${expectedPlacement.applicable}，实际 ${actualPlacement.applicable}（${actualPlacement.reason}）`);
    }
    if (actualPlacement.visibleText !== expectedPlacement.visibleText) {
      throw new Error(`${seed.source.id} ${placement} 可见文字不一致：期望 ${JSON.stringify(expectedPlacement.visibleText)}，实际 ${JSON.stringify(actualPlacement.visibleText)}`);
    }
    if (!sameArray(actualPlacement.imageAlts, expectedPlacement.imageAlts)) {
      throw new Error(`${seed.source.id} ${placement} 替代文本不一致：期望 ${JSON.stringify(expectedPlacement.imageAlts)}，实际 ${JSON.stringify(actualPlacement.imageAlts)}`);
    }
    if (!sameArray(actualPlacement.linkTargets, expectedPlacement.linkTargets)) {
      throw new Error(`${seed.source.id} ${placement} 链接目标不一致：期望 ${JSON.stringify(expectedPlacement.linkTargets)}，实际 ${JSON.stringify(actualPlacement.linkTargets)}`);
    }
  }
  return {
    counts: { release: actual.verdict === 'release' ? 1 : 0, rewrite: actual.verdict === 'rewrite' ? 1 : 0, reject: actual.verdict === 'reject' ? 1 : 0 },
    actual,
  };
}

function generateProfile(profile: Scale, baseline: { commit: string; recordId: string }): Record<string, unknown> {
  const build = buildCorpus(profile);
  const counts: Record<Verdict, number> = { release: 0, rewrite: 0, reject: 0 };
  const categories: Record<string, number> = {};
  const oracleEntries: OracleEntry[] = [];
  let legalFalseRejects = 0;
  let adversarialMisses = 0;

  for (const seed of build.seeds) {
    const verified = verifySeed(seed);
    counts.release += verified.counts.release;
    counts.rewrite += verified.counts.rewrite;
    counts.reject += verified.counts.reject;
    for (const issue of verified.actual.issues) {
      categories[issue.category] = (categories[issue.category] ?? 0) + 1;
    }
    if (seed.expected.verdict === 'release' && verified.actual.verdict !== 'release') legalFalseRejects += 1;
    if (seed.expected.verdict !== 'release' && verified.actual.verdict === 'release') adversarialMisses += 1;
    oracleEntries.push({
      id: seed.source.id,
      batch: profile,
      kind: seed.source.kind,
      expected: seed.expected as FragmentExpectation,
      result: verified.actual,
    });
  }

  if (legalFalseRejects > 2) throw new Error(`${profile} 合法片段误退 ${legalFalseRejects} 条，超过 2 条`);
  if (adversarialMisses > 0) throw new Error(`${profile} 不可发布片段放行 ${adversarialMisses} 条`);

  const corpusFile: CorpusFile = {
    profile,
    generatedAt,
    baselineCommit: baseline.commit,
    recordId: baseline.recordId,
    count: build.seeds.length,
    fragments: build.seeds.map((seed) => seed.source),
  };
  const corpusJson = `${JSON.stringify(corpusFile, null, 2)}\n`;
  const oracleFile: OracleFile = {
    profile,
    generatedAt,
    count: oracleEntries.length,
    entries: oracleEntries,
  };
  const oracleJson = `${JSON.stringify(oracleFile, null, 2)}\n`;

  mkdirSync(resolve(root, 'public/data'), { recursive: true });
  mkdirSync(resolve(root, 'data/corpus'), { recursive: true });
  mkdirSync(resolve(root, 'data/oracle'), { recursive: true });
  mkdirSync(resolve(root, 'artifacts'), { recursive: true });
  writeFileSync(resolve(root, `public/data/fragments-${profile}.json`), corpusJson, 'utf8');
  writeFileSync(resolve(root, `data/corpus/fragments-${profile}.json`), corpusJson, 'utf8');
  writeFileSync(resolve(root, `data/oracle/fragments-${profile}.oracle.json`), oracleJson, 'utf8');

  console.log(`[generate] ${profile}: total=${build.seeds.length} counts=${JSON.stringify(counts)} categories=${JSON.stringify(categories)} legalFalseRejects=${legalFalseRejects}`);

  return {
    total: build.seeds.length,
    counts,
    categories,
    legalFalseRejects,
    adversarialMisses,
    runtime: `public/data/fragments-${profile}.json`,
    corpus: `data/corpus/fragments-${profile}.json`,
    oracle: `data/oracle/fragments-${profile}.oracle.json`,
    runtimeSha256: sha256(corpusJson),
    oracleSha256: sha256(oracleJson),
  };
}

const baseline = workspace();
const baseSummary = generateProfile('base', baseline);
const tripleSummary = generateProfile('triple', baseline);

const manifest = {
  generatedAt,
  baseline,
  files: {
    base: baseSummary,
    triple: tripleSummary,
  },
};
writeFileSync(resolve(root, 'artifacts/corpus-manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
writeFileSync(resolve(root, 'data/manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
writeFileSync(
  resolve(root, 'public/data/build-manifest.json'),
  `${JSON.stringify({
    generatedAt,
    baselineCommit: baseline.commit,
    recordId: baseline.recordId,
    profiles: {
      base: (baseSummary as { total: number }).total,
      triple: (tripleSummary as { total: number }).total,
    },
  }, null, 2)}\n`,
  'utf8',
);
console.log('[generate] wrote public/data and data/oracle');
