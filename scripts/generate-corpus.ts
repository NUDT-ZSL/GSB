import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildCorpus, type Seed } from './corpus-content.js';
import { adjudicateFragment } from '../src/core/security.js';
import type {
  CorpusFile,
  FragmentExpectation,
  OracleEntry,
  OracleFile,
  Scale,
  Verdict,
} from '../src/core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const generatedAt = '2026-12-11T00:00:00.000Z';

function readBaseline(): { commit: string; recordId: string } {
  try {
    const workspace = JSON.parse(readFileSync(resolve(root, 'artifacts/workspace.json'), 'utf8')) as {
      sha?: string;
      uploadRecordId?: string;
    };
    return {
      commit: workspace.sha ?? 'aceb8547decc1c9f0265f1a70c9505dbcfee8536',
      recordId: workspace.uploadRecordId ?? 'reczz28jriwXoPSc',
    };
  } catch {
    return { commit: 'aceb8547decc1c9f0265f1a70c9505dbcfee8536', recordId: 'reczz28jriwXoPSc' };
  }
}

function sha256(content: string): string {
  return createHash('sha256').update(content).digest('hex');
}

function expectationFor(seed: Seed, result: ReturnType<typeof adjudicateFragment>): FragmentExpectation {
  return {
    verdict: seed.verdict,
    categories: seed.categories,
    formula: seed.fidelity
      ? result.document.mathRoots.map((mathRoot) => ({
          mathIndex: mathRoot.index,
          display: mathRoot.display,
          visibleText: mathRoot.visibleText,
          shape: mathRoot.shape,
          fractionCount: mathRoot.fractionCount,
          superscriptCount: mathRoot.superscriptCount,
          subscriptCount: mathRoot.subscriptCount,
          outsideTrailingText: [],
        }))
      : [],
    ownership: {
      mathCount: result.document.mathRoots.length,
      svgCount: result.document.svgRoots.length,
      htmlParagraphCount: result.document.paragraphCount,
      outsideMathTexts: [],
      forbiddenTags: ['script', 'iframe', 'object', 'embed', 'foreignobject'],
      forbiddenAttributes: ['onclick', 'onload', 'onerror', 'onmouseover', 'onpointerdown'],
      externalUrls: result.issues
        .filter((issue) => issue.category === 'link-writing' && issue.severity === 'reject')
        .map((issue) => issue.location.token)
        .filter((token) => /^https?:|^\/\//.test(token)),
    },
    countsFormulaFidelity: seed.fidelity,
    duplicateGroup: seed.duplicateGroup,
  };
}

interface ProfileSummary {
  total: number;
  counts: Record<Verdict, number>;
  categoryCounts: Record<string, number>;
  formulaFidelityDenominator: number;
  boundaryCounts: Record<string, number>;
  issueCount: number;
}

function generateProfile(profile: Scale, baseline: { commit: string; recordId: string }): ProfileSummary {
  const build = buildCorpus(profile);
  const oracleEntries: OracleEntry[] = [];
  const counts: Record<Verdict, number> = { public: 0, rewrite: 0, reject: 0 };
  const categoryCounts: Record<string, number> = {};
  const boundaryCounts: Record<string, number> = {};
  let formulaFidelityDenominator = 0;
  let issueCount = 0;

  for (const fragment of build.fragments) {
    const seed = build.seedByFragmentId.get(fragment.id);
    if (!seed) throw new Error(`缺少种子映射：${fragment.id}`);
    const result = adjudicateFragment(fragment);
    if (result.verdict !== seed.verdict) {
      throw new Error(`${fragment.id} 裁定翻转：期望 ${seed.verdict}，实际 ${result.verdict}`);
    }
    const actualCategories = new Set(result.issues.map((issue) => issue.category));
    for (const expectedCategory of seed.categories) {
      if (!actualCategories.has(expectedCategory)) {
        throw new Error(`${fragment.id} 缺少期望类别 ${expectedCategory}；实际 ${[...actualCategories].join(',')}`);
      }
    }

    counts[result.verdict] += 1;
    boundaryCounts[fragment.kind] = (boundaryCounts[fragment.kind] ?? 0) + 1;
    if (seed.fidelity) formulaFidelityDenominator += 1;
    issueCount += result.issues.length;
    for (const issue of result.issues) {
      categoryCounts[issue.category] = (categoryCounts[issue.category] ?? 0) + 1;
    }

    oracleEntries.push({
      id: fragment.id,
      batch: profile,
      carrier: fragment.carrier,
      kind: fragment.kind,
      verdict: seed.verdict,
      expected: expectationFor(seed, result),
      result: {
        verdict: result.verdict,
        issues: result.issues,
        document: result.document,
        fingerprint: result.fingerprint,
      },
    });
  }

  const corpusFile: CorpusFile = {
    profile,
    generatedAt,
    baselineCommit: baseline.commit,
    recordId: baseline.recordId,
    count: build.fragments.length,
    fragments: build.fragments,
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
  mkdirSync(resolve(root, 'data/oracle'), { recursive: true });
  mkdirSync(resolve(root, 'artifacts'), { recursive: true });
  writeFileSync(resolve(root, `public/data/fragments-${profile}.json`), corpusJson, 'utf8');
  writeFileSync(resolve(root, `data/oracle/fragments-${profile}.oracle.json`), oracleJson, 'utf8');

  return {
    total: build.fragments.length,
    counts,
    categoryCounts,
    formulaFidelityDenominator,
    boundaryCounts,
    issueCount,
  };
}

const baseline = readBaseline();
const baseSummary = generateProfile('base', baseline);
const tripleSummary = generateProfile('triple', baseline);

const manifest = {
  generatedAt,
  baseline,
  files: {
    base: {
      runtime: 'public/data/fragments-base.json',
      oracle: 'data/oracle/fragments-base.oracle.json',
      runtimeSha256: sha256(readFileSync(resolve(root, 'public/data/fragments-base.json'), 'utf8')),
      oracleSha256: sha256(readFileSync(resolve(root, 'data/oracle/fragments-base.oracle.json'), 'utf8')),
      ...baseSummary,
    },
    triple: {
      runtime: 'public/data/fragments-triple.json',
      oracle: 'data/oracle/fragments-triple.oracle.json',
      runtimeSha256: sha256(readFileSync(resolve(root, 'public/data/fragments-triple.json'), 'utf8')),
      oracleSha256: sha256(readFileSync(resolve(root, 'data/oracle/fragments-triple.oracle.json'), 'utf8')),
      ...tripleSummary,
    },
  },
};
writeFileSync(resolve(root, 'artifacts/corpus-manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
writeFileSync(
  resolve(root, 'public/data/build-manifest.json'),
  `${JSON.stringify({ generatedAt, ...baseline, profiles: { base: baseSummary.total, triple: tripleSummary.total } }, null, 2)}\n`,
  'utf8',
);
writeFileSync(resolve(root, 'artifacts/generator-selfcheck.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');

console.log(`[generate] base=${baseSummary.total} verdicts=${JSON.stringify(baseSummary.counts)} fidelityDenominator=${baseSummary.formulaFidelityDenominator}`);
console.log(`[generate] triple=${tripleSummary.total} verdicts=${JSON.stringify(tripleSummary.counts)} fidelityDenominator=${tripleSummary.formulaFidelityDenominator}`);
console.log('[generate] artifacts/corpus-manifest.json');
