import {
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { basename, join } from "node:path";
import { stableStringify } from "./canonical.js";
import type { AuditArchive } from "./types.js";

export const MAX_ARCHIVE_RUNS = 5;
export const MAX_ARCHIVE_BYTES = 4 * 1024 * 1024;

export function writeBoundedArchive(
  archiveDir: string,
  archive: AuditArchive,
): { path: string; bytes: number } {
  mkdirSync(archiveDir, { recursive: true });
  const filename = `${archive.buildId.slice(0, 16)}.json`;
  const path = join(archiveDir, filename);
  const text = `${stableStringify(archive)}\n`;
  const bytes = Buffer.byteLength(text);
  if (bytes > MAX_ARCHIVE_BYTES) {
    throw new Error(`Archive ${filename} exceeds ${MAX_ARCHIVE_BYTES} bytes`);
  }
  writeFileSync(path, text, "utf8");

  pruneArchives(archiveDir, path);
  const latestPath = join(archiveDir, "latest.json");
  if (existsSync(latestPath) || isSymlink(latestPath)) {
    rmSync(latestPath, { force: true });
  }
  symlinkSync(basename(path), latestPath);
  return { path, bytes };
}

export function readArchive(path: string): AuditArchive {
  return JSON.parse(readFileSync(path, "utf8")) as AuditArchive;
}

function pruneArchives(archiveDir: string, currentPath: string): void {
  const entries = readdirSync(archiveDir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => join(archiveDir, name))
    .filter((path) => statSync(path).isFile())
    .sort((left, right) => statSync(right).mtimeMs - statSync(left).mtimeMs);
  let totalBytes = entries.reduce((total, path) => total + statSync(path).size, 0);
  for (const path of entries.slice(MAX_ARCHIVE_RUNS)) {
    if (path !== currentPath) {
      totalBytes -= statSync(path).size;
      rmSync(path, { force: true });
    }
  }
  let remaining = readdirSync(archiveDir)
    .filter((name) => name.endsWith(".json"))
    .map((name) => join(archiveDir, name))
    .filter((path) => statSync(path).isFile())
    .sort((left, right) => statSync(left).mtimeMs - statSync(right).mtimeMs);
  while (totalBytes > MAX_ARCHIVE_BYTES && remaining.length > 1) {
    const candidate = remaining.find((path) => path !== currentPath) ?? remaining[0];
    if (!candidate || candidate === currentPath) {
      break;
    }
    totalBytes -= statSync(candidate).size;
    rmSync(candidate, { force: true });
    remaining = remaining.filter((path) => path !== candidate);
  }
}

function isSymlink(path: string): boolean {
  try {
    return lstatSync(path).isSymbolicLink();
  } catch {
    return false;
  }
}
