import { createHash, createHmac } from "node:crypto";
import { readFile, stat } from "node:fs/promises";
import type { PublicFileManifest } from "./types.js";

export function sha256(value: string | Buffer): string {
  return createHash("sha256").update(value).digest("hex");
}

export function hmacToken(secret: string, value: string, length = 14): string {
  return createHmac("sha256", secret).update(value).digest("hex").slice(0, length);
}

export function stableJson(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return `[${value.map(stableJson).join(",")}]`;
  }
  const record = value as Record<string, unknown>;
  return `{${Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`)
    .join(",")}}`;
}

export async function readJsonl<T>(path: string): Promise<T[]> {
  const text = await readFile(path, "utf8");
  return text
    .split("\n")
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line) as T);
}

export async function fileManifest(path: string): Promise<{
  sha256: string;
  bytes: number;
}> {
  const data = await readFile(path);
  const metadata = await stat(path);
  return { sha256: sha256(data), bytes: metadata.size };
}

export function normalizeLocation(location: string): string {
  return location.trim().replace(/^#/, "");
}

export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function compareStrings(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

export async function pathExists(path: string): Promise<boolean> {
  try {
    await stat(path);
    return true;
  } catch {
    return false;
  }
}

export function publicUrlForPath(path: string): string {
  const normalized = path.replace(/\\/g, "/").replace(/^dist\//, "");
  return `/${normalized}`;
}

export function sortPublicManifest(
  files: PublicFileManifest[],
): PublicFileManifest[] {
  return [...files].sort((left, right) =>
    compareStrings(left.url, right.url),
  );
}

export function percentile(values: number[], ratio: number): number {
  if (values.length === 0) {
    return 0;
  }
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.ceil(ratio * sorted.length) - 1),
  );
  return sorted[index] ?? 0;
}

export function round(value: number, digits = 3): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}
