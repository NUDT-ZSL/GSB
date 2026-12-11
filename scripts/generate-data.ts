import { mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import {
  countsForScenario,
  dataSummary,
  groupByZone,
  rowsForScenario,
  STATUS_ORDER,
  type Scenario,
  ZONE_CATALOG
} from "../src/data";

const root = resolve(import.meta.dirname, "..");
const scenarios: Scenario[] = ["empty", "single", "base", "scale3x"];
const outputDirectory = resolve(root, "public/data/scenarios");

await mkdir(outputDirectory, { recursive: true });

const manifest = {
  schema: "gantry-yard-workbench/v1",
  generatedFrom: "data/workspace.json",
  fontBytesSource: "public/assets/gantry-var.woff2",
  scenarios: [] as Array<Record<string, unknown>>
};

for (const scenario of scenarios) {
  const rows = rowsForScenario(scenario);
  const counts = countsForScenario(scenario);
  const zones = groupByZone(rows);
  const payload = {
    schema: "gantry-yard-workbench/v1",
    scenario,
    counts: {
      total: rows.length,
      byZone: Object.fromEntries(ZONE_CATALOG.map((zone, index) => [zone.id, counts[index]])),
      byStatus: Object.fromEntries(
        STATUS_ORDER.map((status) => [status, rows.filter((row) => row.status === status).length])
      )
    },
    zones,
    rows
  };
  await writeFile(resolve(outputDirectory, `${scenario}.json`), JSON.stringify(payload));
  manifest.scenarios.push({
    scenario,
    total: rows.length,
    counts,
    summary: dataSummary(rows).statuses
  });
}

await writeFile(resolve(root, "public/data/manifest.json"), JSON.stringify(manifest));
console.log(`generated ${scenarios.length} scenarios`);
