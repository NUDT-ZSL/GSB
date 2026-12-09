import { resolve } from "node:path";
import { auditCorpus, compareDecisions } from "../src/audit-core.js";
import { ensurePreviewServer, launchChromium } from "../src/browser.js";
import { readCorpusManifest } from "../src/corpus.js";
import type { CorpusManifest, FragmentDecision } from "../src/types.js";
import {
  readJsonl,
  round,
  sha256,
  writeJson,
} from "../src/util.js";

function shuffleManifest(
  manifest: CorpusManifest,
  seedText: string,
): CorpusManifest {
  const seed = parseInt(sha256(seedText).slice(0, 8), 16) || 1;
  let state = seed >>> 0;
  function next(): number {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    state >>>= 0;
    return state / 0x1_0000_0000;
  }
  const fragments = [...manifest.fragments];
  for (let index = fragments.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(next() * (index + 1));
    const temporary = fragments[index]!;
    fragments[index] = fragments[swapIndex]!;
    fragments[swapIndex] = temporary;
  }
  return { ...manifest, fragments };
}

function decisionHash(decisions: FragmentDecision[]): string {
  return sha256(
    decisions
      .map((decision) => JSON.stringify(decision))
      .sort()
      .join("\n"),
  );
}

async function main(): Promise<void> {
  const baselineDecisions = await readJsonl<FragmentDecision>(
    resolve(process.cwd(), "artifacts/adjudication.jsonl"),
  );
  const manifest = await readCorpusManifest("baseline");
  const server = await ensurePreviewServer();
  const launched = await launchChromium();
  try {
    const concurrency = Math.min(
      8,
      Math.max(4, Math.ceil(manifest.fragments.length / 12)),
    );
    const repeat = await auditCorpus({
      manifest,
      fixtureRoot: resolve(process.cwd(), "fixtures"),
      distDir: resolve(process.cwd(), "dist"),
      baseUrl: server.baseUrl,
      browser: launched.browser,
      concurrency,
      runKind: "repeat",
      probeRaw: false,
      skipPageAudit: true,
      executablePath: launched.executablePath,
      librariesPath: launched.librariesPath,
    });
    const shuffled = await auditCorpus({
      manifest: shuffleManifest(manifest, "facility-poster-shuffle-v1"),
      fixtureRoot: resolve(process.cwd(), "fixtures"),
      distDir: resolve(process.cwd(), "dist"),
      baseUrl: server.baseUrl,
      browser: launched.browser,
      concurrency,
      runKind: "shuffled",
      probeRaw: false,
      skipPageAudit: true,
      executablePath: launched.executablePath,
      librariesPath: launched.librariesPath,
    });
    const repeatVsBaseline = compareDecisions(
      baselineDecisions,
      repeat.decisions,
    );
    const shuffleVsBaseline = compareDecisions(
      baselineDecisions,
      shuffled.decisions,
    );
    const repeatVsShuffle = compareDecisions(
      repeat.decisions,
      shuffled.decisions,
    );
    const times = [repeat.elapsedMs, shuffled.elapsedMs];
    const timeVariance =
      Math.max(...times) / Math.max(1, Math.min(...times)) - 1;
    const outOfBounds = [
      ...repeat.outOfBounds,
      ...shuffled.outOfBounds,
    ];
    const result = {
      schemaVersion: 1,
      runIds: {
        repeat: repeat.runId,
        shuffled: shuffled.runId,
      },
      baselineDecisionHash: decisionHash(baselineDecisions),
      repeatDecisionHash: decisionHash(repeat.decisions),
      shuffledDecisionHash: decisionHash(shuffled.decisions),
      repeatVsBaseline,
      shuffleVsBaseline,
      repeatVsShuffle,
      outOfBoundsConsistent:
        JSON.stringify(repeat.outOfBounds) ===
        JSON.stringify(shuffled.outOfBounds),
      outOfBounds,
      timings: {
        repeatMs: repeat.elapsedMs,
        shuffledMs: shuffled.elapsedMs,
        variance: round(timeVariance, 4),
        limit: 0.15,
      },
      metricsNotFlipped:
        repeatVsBaseline.identical &&
        shuffleVsBaseline.identical &&
        repeatVsShuffle.identical,
      pass:
        repeatVsBaseline.identical &&
        shuffleVsBaseline.identical &&
        repeatVsShuffle.identical &&
        timeVariance <= 0.15,
    };
    await writeJson(
      resolve(process.cwd(), "artifacts/repeatability.json"),
      result,
    );
    console.log(
      `repeatability: identical=${result.pass} variance=${(timeVariance * 100).toFixed(2)}% repeatMs=${repeat.elapsedMs} shuffledMs=${shuffled.elapsedMs}`,
    );
    if (!result.pass) {
      process.exitCode = 1;
    }
  } finally {
    await launched.browser.close();
    await server.close();
  }
}

await main();
