import { statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { rmSync, mkdirSync } from "node:fs";
import { reduceExpectations, writeJson } from "./generator-utils.mjs";
import { buildCoreScenarios } from "./scenarios-core.mjs";
import { buildScaleScenarios } from "./scenarios-scale.mjs";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const projectRoot = resolve(scriptDir, "..");
const dataRoot = join(projectRoot, "public", "data");

rmSync(dataRoot, { recursive: true, force: true });
mkdirSync(dataRoot, { recursive: true });

const payloads = [...buildCoreScenarios(), ...buildScaleScenarios()];
const scenarioManifests = payloads.map((payload) => {
  const bundle = {
    ...payload.recovery,
    expectations: reduceExpectations(payload.overview, payload.recovery, [5_000, 30_000, 180_000])
  };
  writeJson(dataRoot, `${payload.id}/overview.json`, payload.overview);
  writeJson(dataRoot, `${payload.id}/details.json`, { scenarioId: payload.id, details: payload.details ?? [] });
  writeJson(dataRoot, `${payload.id}/recovery.json`, bundle);
  const overviewBytes = statSync(join(dataRoot, payload.id, "overview.json")).size;
  const detailsBytes = statSync(join(dataRoot, payload.id, "details.json")).size;
  const recoveryBytes = statSync(join(dataRoot, payload.id, "recovery.json")).size;
  return {
    id: payload.id,
    label: payload.label,
    overviewUrl: `data/${payload.id}/overview.json`,
    detailsUrl: `data/${payload.id}/details.json`,
    recoveryUrl: `data/${payload.id}/recovery.json`,
    trailCount: payload.overview.trails.length,
    liftCount: payload.overview.lifts.length,
    initialAlertCount: payload.overview.alerts.length,
    recoveryAlertDeliveryCount: payload.recovery.alertDeliveries.length,
    recoveryEventCount: payload.recovery.trailEvents.length + payload.recovery.liftEvents.length,
    bytes: { overview: overviewBytes, details: detailsBytes, recovery: recoveryBytes }
  };
});

const manifest = {
  schemaVersion: 1,
  generatedAt: "2026-12-11T08:00:00.000Z",
  baseLocalTime: "2026-12-11T08:00:00+08:00",
  generator: "scripts/generate-data.mjs",
  scenarios: scenarioManifests,
  acceptance: {
    durationsMs: [5_000, 30_000, 180_000],
    viewports: {
      handheld: { width: 390, height: 844 },
      desktop: { width: 1440, height: 900 }
    },
    links: {
      normal: { latencyMs: 8, downloadBytesPerSecond: 4_000_000, uploadBytesPerSecond: 1_000_000 },
      restricted: { latencyMs: 150, downloadBytesPerSecond: 220_000, uploadBytesPerSecond: 90_000 }
    },
    thresholds: {
      strictBytesMiB: 1.2,
      relaxedBytesMiB: 1.5,
      normalReadyStrictMs: 2_400,
      normalReadyRelaxedMs: 1_900,
      restrictedReadyMs: 4_600,
      recoveryInteractiveMs: 2_500,
      filterP95StrictMs: 180,
      filterP95RelaxedMs: 240,
      interactionMaxMs: 800,
      baseRssStrictMiB: 420,
      baseRssRelaxedMiB: 280,
      largeRssMiB: 640,
      logMaxEntries: 2000,
      logMaxBytes: 8 * 1024 * 1024
    }
  }
};
writeJson(dataRoot, "manifest.json", manifest);

console.log(JSON.stringify({ dataRoot, scenarios: scenarioManifests }, null, 2));
