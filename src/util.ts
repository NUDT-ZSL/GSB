import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import {
  mkdir,
  readFile,
  readdir,
  stat,
  writeFile,
} from "node:fs/promises";
import { resolve } from "node:path";

export const ROOT = process.cwd();

export function sha256(value: string | Buffer): string {
  return createHash("sha256").update(value).digest("hex");
}

export function stableStringify(value: unknown): string {
  return JSON.stringify(sortValue(value), null, 2);
}

function sortValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(sortValue);
  }
  if (value && typeof value === "object") {
    const object = value as Record<string, unknown>;
    return Object.fromEntries(
      Object.keys(object)
        .sort()
        .map((key) => [key, sortValue(object[key])]),
    );
  }
  return value;
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function round(value: number, digits = 4): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

export function percentile(values: number[], p: number): number {
  if (values.length === 0) {
    return 0;
  }
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.ceil((p / 100) * sorted.length) - 1),
  );
  return sorted[index] ?? 0;
}

export async function ensureDir(path: string): Promise<void> {
  await mkdir(path, { recursive: true });
}

export async function readJson<T>(path: string): Promise<T> {
  return JSON.parse(await readFile(path, "utf8")) as T;
}

export async function writeJson(path: string, value: unknown): Promise<void> {
  await ensureDir(resolve(path, ".."));
  await writeFile(path, `${stableStringify(value)}\n`, "utf8");
}

export async function writeJsonl(path: string, rows: unknown[]): Promise<void> {
  await ensureDir(resolve(path, ".."));
  await writeFile(
    path,
    rows.map((row) => JSON.stringify(row)).join("\n") + (rows.length ? "\n" : ""),
    "utf8",
  );
}

export async function readJsonl<T>(path: string): Promise<T[]> {
  const text = await readFile(path, "utf8");
  return text
    .split("\n")
    .filter((line) => line.trim().length > 0)
    .map((line) => JSON.parse(line) as T);
}

export async function hashFile(path: string): Promise<string> {
  return sha256(await readFile(path));
}

export async function fileInfo(path: string): Promise<{
  path: string;
  bytes: number;
  sha256: string;
}> {
  const info = await stat(path);
  return {
    path,
    bytes: info.size,
    sha256: await hashFile(path),
  };
}

export async function listFilesRecursive(path: string): Promise<string[]> {
  const result: string[] = [];
  async function visit(directory: string): Promise<void> {
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      const child = resolve(directory, entry.name);
      if (entry.isDirectory()) {
        await visit(child);
      } else if (entry.isFile()) {
        result.push(child);
      }
    }
  }
  if (existsSync(path)) {
    await visit(path);
  }
  return result.sort();
}

export function isExternalUrl(url: string, baseUrl: string): boolean {
  try {
    const parsed = new URL(url, baseUrl);
    const base = new URL(baseUrl);
    if (
      !["http:", "https:"].includes(parsed.protocol) ||
      !["http:", "https:"].includes(base.protocol)
    ) {
      return false;
    }
    return parsed.host !== base.host;
  } catch {
    return false;
  }
}

export function sanitizeId(value: string): string {
  return value.replace(/[^a-zA-Z0-9_-]/g, "-");
}

export function shortHash(value: string, length = 6): string {
  return sha256(value).slice(0, length);
}

export function nowIso(): string {
  return new Date().toISOString();
}

export function createRunId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function formatBytes(bytes: number): string {
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${round(value, 2)} ${units[unit]}`;
}

export function ratio(a: number, b: number): number {
  if (b === 0) {
    return a === 0 ? 1 : Infinity;
  }
  return a / b;
}

export async function waitForUrl(
  url: string,
  timeoutMs = 15_000,
): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, {
        cache: "no-store",
        signal: AbortSignal.timeout(1_000),
      });
      if (response.ok) {
        return true;
      }
    } catch {
      // Retry until the deadline.
    }
    await new Promise((resolvePromise) =>
      setTimeout(resolvePromise, 200),
    );
  }
  return false;
}

export async function readText(path: string): Promise<string> {
  return readFile(path, "utf8");
}

export async function writeText(path: string, text: string): Promise<void> {
  await ensureDir(resolve(path, ".."));
  await writeFile(path, text, "utf8");
}

export function escapeXml(value: string): string {
  return escapeHtml(value);
}

export function sleep(ms: number): Promise<void> {
  return new Promise((resolvePromise) => setTimeout(resolvePromise, ms));
}
