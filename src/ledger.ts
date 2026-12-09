import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { stableStringify } from "./canonical.js";
import type { ManuscriptDecision } from "./types.js";

export const MAX_LEDGER_ENTRIES = 512;

export interface LedgerEntry {
  manuscriptId: string;
  contentDigest: string;
  disposition: "publish" | "return";
  publicationId: string;
  publicationPath: string;
  recordedAt: string;
}

export interface Ledger {
  schemaVersion: "1";
  entries: Record<string, LedgerEntry>;
}

export function loadLedger(path: string): Ledger {
  if (!existsSync(path)) {
    return { schemaVersion: "1", entries: {} };
  }
  try {
    return JSON.parse(readFileSync(path, "utf8")) as Ledger;
  } catch {
    return { schemaVersion: "1", entries: {} };
  }
}

export function saveLedger(path: string, ledger: Ledger): void {
  const entries = Object.fromEntries(
    Object.entries(ledger.entries)
      .sort((left, right) => right[1].recordedAt.localeCompare(left[1].recordedAt))
      .slice(0, MAX_LEDGER_ENTRIES),
  );
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(
    path,
    `${stableStringify({ schemaVersion: "1", entries })}\n`,
    "utf8",
  );
}

export interface LedgerApplication {
  decisions: ManuscriptDecision[];
  newlyPublishedCount: number;
  duplicateSuppressedCount: number;
}

export function applyLedger(
  decisions: ManuscriptDecision[],
  ledger: Ledger,
  now = new Date().toISOString(),
): LedgerApplication {
  let newlyPublishedCount = 0;
  let duplicateSuppressedCount = 0;
  const nextEntries: Record<string, LedgerEntry> = { ...ledger.entries };

  const nextDecisions = decisions.map((decision) => {
    const key = ledgerKey(decision.manuscriptId, decision.contentDigest);
    const existing = nextEntries[key];
    let disposition = decision.disposition;
    if (existing?.disposition === "return" && decision.disposition === "publish") {
      disposition = "return";
      duplicateSuppressedCount += 1;
    } else if (existing?.disposition === "publish" && decision.disposition === "publish") {
      duplicateSuppressedCount += 1;
    } else if (
      decision.disposition === "publish" &&
      existing === undefined
    ) {
      newlyPublishedCount += 1;
    }
    nextEntries[key] = {
      manuscriptId: decision.manuscriptId,
      contentDigest: decision.contentDigest,
      disposition,
      publicationId: decision.publicationId,
      publicationPath: decision.publicationPath,
      recordedAt: existing?.recordedAt ?? now,
    };
    return { ...decision, disposition };
  });

  ledger.entries = nextEntries;
  return {
    decisions: nextDecisions,
    newlyPublishedCount,
    duplicateSuppressedCount,
  };
}

function ledgerKey(manuscriptId: string, digest: string): string {
  return `${manuscriptId}:${digest}`;
}
