import { createCorpus, createEvaluationFile, MATRIX_PROFILES } from "../src/core/corpus.js";
import { ensureDir, pathFromRoot, writeJson } from "../src/util.js";

const corpus = createCorpus();
const evaluation = createEvaluationFile();

ensureDir(pathFromRoot("data"));
ensureDir(pathFromRoot("reference"));

writeJson(pathFromRoot("data/corpus.json"), corpus);
writeJson(pathFromRoot("data/evaluation.json"), evaluation);
writeJson(pathFromRoot("data/matrix.json"), {
  schemaVersion: 1,
  generatedBy: "scripts/generate-corpus.ts",
  profiles: MATRIX_PROFILES,
});
writeJson(pathFromRoot("data/declared-targets.json"), {
  schemaVersion: 1,
  authorizedScope: corpus.authorizedScope,
  batches: corpus.batches,
  declarations: corpus.fragments.map((fragment) => ({
    fragmentId: fragment.id,
    sourceBatchId: fragment.batchId,
    placeName: fragment.placeName,
    sheetNo: fragment.sheetNo,
    declaredPath: fragment.declaredPath,
    expectedDecision: fragment.expectation.decision,
    expectedScope: fragment.expectation.scope,
    encodingDepth: fragment.encoding.depth,
    encoded: fragment.encoding.encoded,
  })),
});

const encoded = corpus.fragments.filter((fragment) => fragment.encoding.encoded).length;
const depthThree = corpus.fragments.filter((fragment) => fragment.encoding.depth === 3).length;
const releases = corpus.fragments.filter((fragment) => fragment.expectation.decision === "release").length;
console.log(
  `corpus: ${corpus.fragments.length} fragments, ${encoded} encoded (${(encoded / corpus.fragments.length * 100).toFixed(1)}%), depth3=${depthThree}, expected release=${releases}, quarantine=${corpus.fragments.length - releases}`,
);
for (const scenario of evaluation.scenarios) {
  const scenarioEncoded = scenario.fragments.filter((fragment) => fragment.encoding.encoded).length;
  const scenarioDepth3 = scenario.fragments.filter((fragment) => fragment.encoding.depth === 3).length;
  console.log(
    `${scenario.id}: ${scenario.fragments.length} cases, encoded=${scenarioEncoded} (${(scenarioEncoded / scenario.fragments.length * 100).toFixed(1)}%), depth3=${scenarioDepth3}`,
  );
}
