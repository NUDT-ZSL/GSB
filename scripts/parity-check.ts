import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import {
  judgeConfigAttribute,
  judgeMediaFragment,
  judgeMediaManifest,
  judgeSandboxMarkup,
  type JudgeResult,
} from "../src/core/judge";
import type { AdversarialCase } from "../src/core/corpus-types";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const lines = readFileSync(resolve(ROOT, "artifacts/corpus-adversarial.jsonl"), "utf8").trim().split("\n");
const cases = lines.map((line) => JSON.parse(line) as AdversarialCase);

function runProduction(c: AdversarialCase): JudgeResult {
  switch (c.target) {
    case "config.attribute":
      return judgeConfigAttribute(c.input);
    case "media.fragment":
      return judgeMediaFragment(c.input);
    case "media.manifest":
      return judgeMediaManifest(c.input);
    case "kiosk.sandbox":
      return judgeSandboxMarkup(c.input);
  }
}

let verdictMismatches = 0;
let reasonMismatches = 0;
const details: string[] = [];
for (const c of cases) {
  const result = runProduction(c);
  const gotReasons = [...result.reasons].sort();
  const wantReasons = [...c.expectedReasons].sort();
  if (result.verdict !== c.expectedVerdict) {
    verdictMismatches += 1;
    if (details.length < 25) {
      details.push(`[VERDICT] ${c.id} ${c.target} want=${c.expectedVerdict} got=${result.verdict} wantR=${wantReasons.join("|")} gotR=${gotReasons.join("|")} input=${c.input.slice(0, 120).replaceAll("\n", "\\n")}`);
    }
  } else if (gotReasons.join("|") !== wantReasons.join("|")) {
    reasonMismatches += 1;
    if (details.length < 25) {
      details.push(`[REASONS] ${c.id} ${c.target} verdict=${result.verdict} want=${wantReasons.join("|")} got=${gotReasons.join("|")} input=${c.input.slice(0, 100).replaceAll("\n", "\\n")}`);
    }
  }
}
console.log(`parity cases=${cases.length} verdictMismatches=${verdictMismatches} reasonMismatches=${reasonMismatches}`);
if (details.length) console.log(details.join("\n"));
if (verdictMismatches > 0) process.exit(1);
