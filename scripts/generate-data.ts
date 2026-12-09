import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createDataset, DATA_SEED } from "../src/data/fixture";
import { sortTraceEvents } from "../src/data/model";
import type { CoreDataset } from "../src/types";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const outputRoot = path.join(projectRoot, "public", "data");

export async function writeGeneratedData(root: string = outputRoot): Promise<{
  corePath: string;
  traceFiles: number;
  dataset: ReturnType<typeof createDataset>;
}> {
  const dataset = createDataset(DATA_SEED);
  await mkdir(path.join(root, "traces"), { recursive: true });

  const core: CoreDataset = {
    schema: "sorting-batch-core/v1",
    seed: dataset.seed,
    generatedAt: dataset.generatedAt,
    centers: dataset.centers,
    zones: dataset.zones,
    packages: dataset.packages,
    batches: dataset.batches,
    boundaries: dataset.boundaries,
    counts: dataset.counts
  };

  await writeFile(path.join(root, "batches.core.json"), JSON.stringify(core, null, 2), "utf8");
  await writeFile(
    path.join(root, "dataset-expectations.json"),
    JSON.stringify(
      {
        schema: "sorting-expectations/v1",
        seed: dataset.seed,
        boundaries: dataset.boundaries,
        counts: dataset.counts,
        packageIds: Object.keys(dataset.packages)
      },
      null,
      2
    ),
    "utf8"
  );

  let traceFiles = 0;
  for (const [packageId, events] of Object.entries(dataset.traces)) {
    const safeId = packageId.replaceAll("/", "_");
    const payload = {
      schema: "sorting-trace-result/v1",
      packageId,
      eventCount: events.length,
      events: sortTraceEvents(events)
    };
    await writeFile(path.join(root, "traces", `${safeId}.json`), JSON.stringify(payload, null, 2), "utf8");
    traceFiles += 1;
  }

  return { corePath: path.join(root, "batches.core.json"), traceFiles, dataset };
}

async function main(): Promise<void> {
  const result = await writeGeneratedData();
  console.log(
    JSON.stringify(
      {
        ok: true,
        seed: DATA_SEED,
        core: path.relative(projectRoot, result.corePath),
        traceFiles: result.traceFiles,
        counts: result.dataset.counts,
        boundaries: result.dataset.boundaries
      },
      null,
      2
    )
  );
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((error: unknown) => {
    console.error(error);
    process.exitCode = 1;
  });
}
