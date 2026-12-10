import { mkdir, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { buildDataset } from "../src/core/samples.ts";
import { SAMPLE_PROFILES } from "../src/core/types.ts";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const publicDataDir = resolve(root, "public", "data", "roast-samples");
const artifactDir = resolve(root, "artifacts");

await mkdir(publicDataDir, { recursive: true });
await mkdir(artifactDir, { recursive: true });

const manifest: Array<Record<string, unknown>> = [];
for (const profile of SAMPLE_PROFILES) {
  const dataset = buildDataset(profile);
  const json = JSON.stringify(dataset);
  const file = resolve(publicDataDir, `${profile}.json`);
  await writeFile(file, `${json}\n`, "utf8");
  const checksum = createHash("sha256").update(json).digest("hex");
  manifest.push({
    profile,
    seed: dataset.seed,
    count: dataset.count,
    longNoteCount: dataset.longNoteCount,
    dateCount: dataset.dates.length,
    beanOptionCount: dataset.beanOptions.length,
    processOptionCount: dataset.processOptions.length,
    firstBatchId: dataset.batches[0]?.id ?? null,
    lastBatchId: dataset.batches.at(-1)?.id ?? null,
    minNoteLength: Math.min(...dataset.batches.map((batch) => batch.note.length), 0),
    maxNoteLength: Math.max(...dataset.batches.map((batch) => batch.note.length), 0),
    bytes: Buffer.byteLength(json, "utf8"),
    sha256: checksum,
    file: `public/data/roast-samples/${profile}.json`,
  });
}

await writeFile(resolve(artifactDir, "sample-manifest.json"), `${JSON.stringify({ generatedAt: new Date().toISOString(), manifest }, null, 2)}\n`, "utf8");
console.table(manifest.map((item) => ({ profile: item.profile, count: item.count, long: item.longNoteCount, maxNote: item.maxNoteLength, KiB: Math.round(Number(item.bytes) / 1024) })));
