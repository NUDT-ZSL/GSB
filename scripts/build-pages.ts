import { resolve } from "node:path";
import { buildSite } from "../src/build.js";
import { readCorpusManifest } from "../src/corpus.js";
import { sha256 } from "../src/util.js";

async function main(): Promise<void> {
  const requested = process.argv.find((arg) => arg.startsWith("--corpus="));
  const corpusId = (requested?.split("=")[1] ?? "baseline") as
    | "baseline"
    | "scale3";
  const outputArg = process.argv.find((arg) => arg.startsWith("--out="));
  const distDir = outputArg
    ? resolve(process.cwd(), outputArg.split("=")[1]!)
    : resolve(process.cwd(), "dist");
  const manifest = await readCorpusManifest(corpusId);
  const releaseSalt = sha256("facility-poster-release-v1").slice(0, 12);
  const built = await buildSite(
    {
      distDir,
      fixtureRoot: resolve(process.cwd(), "fixtures"),
      releaseSalt,
    },
    manifest,
  );
  console.log(
    `built ${corpusId}: fragments=${manifest.fragments.length} files=${built.files.length} dist=${distDir}`,
  );
}

await main();
