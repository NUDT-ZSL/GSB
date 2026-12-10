import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { createBoundaryCases, createCorpusCase, createStressCase, type CorpusCase } from '../src/core/corpus-generator.js';
import { writeCorpusCase } from '../src/core/corpus-writer.js';
import { normalizeManifest } from '../src/core/normalize.js';
import { orchestrate, type ArtifactInfo, type OrchestrationOutput } from '../src/core/orchestrator.js';
import { publishManifest, loadManifestFile } from '../src/core/publisher.js';
import { buildStepPlan } from '../src/core/plan.js';
import { canonicalJson, sha256Hex } from '../src/core/hash-utils.js';

function artifactsFromCase(corpusCase: CorpusCase): Map<string, ArtifactInfo> {
  const filesByRelativePath = new Map(corpusCase.files.map((file) => [file.relativePath, file.bytes]));
  const artifacts = new Map<string, ArtifactInfo>();
  for (const resource of corpusCase.manifest.resources) {
    const relativePath = resource.path?.replace(/^\.\//, '') ?? `resources/${resource.id}.gfr`;
    const bytes = filesByRelativePath.get(relativePath);
    assert.ok(bytes, `缺少语料文件 ${relativePath}`);
    artifacts.set(resource.id, {
      resourceId: resource.id,
      buffer: bytes,
      digest: sha256Hex(bytes),
      bytes: bytes.length,
      sourcePath: relativePath,
    });
  }
  return artifacts;
}

function orchestrateCase(corpusCase: CorpusCase): OrchestrationOutput {
  const normalized = normalizeManifest(corpusCase.manifest);
  return orchestrate(normalized, artifactsFromCase(corpusCase));
}

test('400 资源 / 12 代压力清单映射唯一、冲突与待裁定数量受控', () => {
  const stress = createStressCase();
  assert.equal(stress.manifest.resources.length, 400);
  assert.equal(stress.manifest.generations?.length, 12);

  const output = orchestrateCase(stress);
  assert.equal(output.mappings.length, 400);
  assert.equal(output.checks.mappingCount, 400);
  assert.equal(output.checks.uniqueArtifactNames, 400);
  assert.equal(output.checks.duplicateArtifactNameOwners, 0);
  assert.deepEqual(output.checks.duplicateArtifactNameEntries, []);

  assert.equal(output.conflicts.length, 8);
  assert.ok(output.conflicts.length <= 400 * 0.02);
  assert.equal(output.pendingAdjudication.length, 4);
  assert.equal(output.checks.pendingWithCompleteDependencies, 0);
  for (const pending of output.pendingAdjudication) {
    assert.equal(pending.dependencyComplete, false);
    assert.equal(pending.status, 'pending-adjudication');
    assert.equal(pending.conflictClassification, 'cross-generation-dependency');
  }

  assert.ok(output.checks.crossGenerationEdgeCount >= 100);
  assert.equal(output.checks.rewrittenCrossGenerationEdgeCount, output.checks.crossGenerationEdgeCount);
  assert.equal(output.checks.unresolvedDependencyCount, 4);

  const targetMapped = output.mappings.filter((mapping) => mapping.generation.index === 12 && mapping.status === 'mapped');
  assert.equal(targetMapped.length, 44);
  assert.equal(targetMapped.filter((mapping) => mapping.kind === 'glyph-volume').length, 18);
  assert.equal(targetMapped.filter((mapping) => mapping.kind === 'coverage-list').length, 13);

  const rewrites = output.mappings.flatMap((mapping) => mapping.dependencyTraces).filter((trace) => trace.rewrite);
  assert.ok(rewrites.length > 0);
  for (const trace of rewrites) {
    assert.equal(trace.relation, 'cross-generation-rewritten');
    assert.notEqual(trace.dependencyId, trace.resolvedResourceId);
    assert.ok(trace.resolvedGenerationIndex !== undefined);
  }
});

test('重复编排的逐资源映射与 ReleaseKey 完全一致', () => {
  const stress = createStressCase();
  const first = orchestrateCase(stress);
  const second = orchestrateCase(stress);
  assert.equal(first.releaseKey, second.releaseKey);
  assert.equal(canonicalJson(first.mappings), canonicalJson(second.mappings));
  assert.equal(canonicalJson(first.conclusions), canonicalJson(second.conclusions));

  const sameDigest = createBoundaryCases()[2]!;
  const firstSame = orchestrateCase(sameDigest);
  const secondSame = orchestrateCase(sameDigest);
  assert.equal(firstSame.releaseKey, secondSame.releaseKey);
  assert.equal(canonicalJson(firstSame.mappings), canonicalJson(secondSame.mappings));
});

test('空清单、单资源与全部同摘要边界均给出确定结论且不丢资源', () => {
  const [emptyCase, singleCase, sameDigestCase] = createBoundaryCases();

  const empty = orchestrateCase(emptyCase);
  assert.equal(empty.mappings.length, 0);
  assert.equal(empty.conflicts.length, 0);
  assert.equal(empty.checks.duplicateArtifactNameOwners, 0);

  const single = orchestrateCase(singleCase);
  assert.equal(single.mappings.length, 1);
  assert.equal(single.mappings[0]?.resourceId, 'single-coverage');
  assert.equal(single.mappings[0]?.generation.index, 1);
  assert.match(single.mappings[0]?.artifactName ?? '', /^single-coverage-[a-f0-9]{12}\.gfr$/);
  assert.equal(single.checks.duplicateArtifactNameOwners, 0);

  const sameDigest = orchestrateCase(sameDigestCase);
  assert.equal(sameDigest.mappings.length, 6);
  assert.equal(new Set(sameDigest.mappings.map((mapping) => mapping.digest)).size, 1);
  assert.equal(new Set(sameDigest.mappings.map((mapping) => mapping.artifactName)).size, 6);
  assert.equal(sameDigest.checks.duplicateArtifactNameOwners, 0);
  assert.equal(sameDigest.conflicts.length, 6);
  assert.ok(sameDigest.mappings.every((mapping) => mapping.conflictClassification === 'digest-collision'));
});

test('40 资源 / 12 代的每一代都包含三类核心资源', () => {
  const compact = createCorpusCase('test-scale-40-g12', { resources: 40, generations: 12 });
  const output = orchestrateCase(compact);
  for (let generation = 1; generation <= 12; generation += 1) {
    const kinds = new Set(output.mappings.filter((mapping) => mapping.generation.index === generation).map((mapping) => mapping.kind));
    assert.ok(kinds.has('glyph-volume'), `第 ${generation} 代缺少字形卷`);
    assert.ok(kinds.has('weight-file'), `第 ${generation} 代缺少字重文件`);
    assert.ok(kinds.has('coverage-list'), `第 ${generation} 代缺少码点覆盖清单`);
  }
});

test('步进计划只选择目标代已映射资源并保留待裁定清单', () => {
  const stress = createStressCase();
  const output = orchestrateCase(stress);
  const plan = buildStepPlan({
    manifestId: stress.manifest.manifestId,
    manifestFingerprint: output.manifestFingerprint,
    releaseKey: output.releaseKey,
    mappings: output.mappings,
    targetGenerationIndex: 12,
    fromGenerationIndex: 11,
  });
  assert.equal(plan.requests.length, 44);
  assert.ok(plan.requests.every((request) => request.generationIndex === 12));
  assert.equal(plan.pending.length, 4);
  assert.equal(plan.rewrites.length, output.mappings.filter((mapping) => mapping.generation.index === 12).flatMap((mapping) => mapping.dependencyTraces).filter((trace) => trace.rewrite).length);
  assert.ok(plan.totalBytes > 0);
});

test('发布器落盘产物、重复发布和逐文件哈希一致', async () => {
  const singleCase = createBoundaryCases()[1]!;
  const testTempRoot = path.join(process.cwd(), '.tmp', 'test');
  mkdirSync(testTempRoot, { recursive: true });
  const temporaryRoot = mkdtempSync(path.join(testTempRoot, 'font-release-'));
  const corpusDirectory = path.join(temporaryRoot, 'corpus');
  const manifestPath = await writeCorpusCase(singleCase, corpusDirectory);
  const loaded = await loadManifestFile(manifestPath);
  const releaseRoot = path.join(temporaryRoot, 'releases');

  const first = await publishManifest(loaded, { releaseRoot });
  const second = await publishManifest(loaded, { releaseRoot });
  assert.equal(first.releaseKey, second.releaseKey);
  assert.equal(canonicalJson(first.mappings), canonicalJson(second.mappings));

  for (const mapping of first.mappings) {
    const artifactPath = path.join(first.releaseDir, mapping.artifactPath);
    const bytes = readFileSync(artifactPath);
    assert.equal(sha256Hex(bytes), mapping.digest);
  }

  const releaseDescriptor = JSON.parse(readFileSync(path.join(first.releaseDir, 'release.json'), 'utf8'));
  assert.equal(releaseDescriptor.manifestId, first.manifestId);
  assert.equal(releaseDescriptor.releaseKey, first.releaseKey);
  assert.equal(releaseDescriptor.targetGeneration.index, 1);
});
