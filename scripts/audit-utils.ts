import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { writeFile, mkdir } from "node:fs/promises";

export const projectRoot = process.cwd();
export const acceptanceDir = path.join(projectRoot, "artifacts", "acceptance");

export const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

export function findChromiumLibraryPath(): string | null {
  const candidates = [
    process.env.CHROMIUM_LD_LIBRARY_PATH,
    "/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu",
    path.join(projectRoot, "runtime", "chromium-libs", "usr", "lib", "x86_64-linux-gnu"),
    "/home/liang/feedback/uid42a8691e-default-1239/runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
    "/home/liang/feedback/uid42a8691e-default-1245/runtime/chromium-libs/usr/lib/x86_64-linux-gnu"
  ].filter((value): value is string => Boolean(value));
  return candidates.find((candidate) => existsSync(path.join(candidate, "libnss3.so"))) ?? null;
}

export async function prepareChromiumFontConfig(): Promise<string | null> {
  const fontDir = path.join(projectRoot, "runtime", "fonts");
  if (!existsSync(path.join(fontDir, "wqy-microhei.ttc"))) return null;
  const configPath = path.join(acceptanceDir, "fontconfig.conf");
  const cacheDir = path.join(acceptanceDir, "fontconfig-cache");
  await mkdir(cacheDir, { recursive: true });
  const config = `<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>${fontDir}</dir>
  <dir>/usr/share/fonts</dir>
  <dir>/usr/local/share/fonts</dir>
  <dir>/home/liang/.local/share/fonts</dir>
  <cachedir>${cacheDir}</cachedir>
  <config></config>
</fontconfig>
`;
  await writeFile(configPath, config, "utf8");
  return configPath;
}

export function canonicalResource(url: string): string {
  try {
    const parsed = new URL(url);
    return parsed.pathname;
  } catch {
    return url.split("?")[0] ?? url;
  }
}

export function classifyResource(url: string, resourceType?: string): string {
  const pathname = canonicalResource(url);
  if (pathname.startsWith("/api/dock-status")) return "api-dock-refresh";
  if (pathname.startsWith("/api/")) return "api";
  if (pathname.startsWith("/data/traces/")) return "trajectory-result";
  if (pathname === "/data/batches.core.json") return "shared-batch-core";
  if (pathname.toLowerCase().includes("chart")) return "shared-chart-resource";
  if (pathname === "/" || pathname === "/index.html" || resourceType === "document") return "document";
  if (pathname.endsWith(".css") || resourceType === "stylesheet") return "stylesheet";
  if (pathname.startsWith("/assets/") && pathname.endsWith(".js")) return "app-script";
  if (pathname.endsWith(".json") || resourceType === "fetch" || resourceType === "xhr") return "json-data";
  return "other";
}

export interface ProcessInfo {
  pid: number;
  ppid: number;
  rssBytes: number;
  command: string;
}

export function readProcessTree(rootPid: number): ProcessInfo[] {
  const processes = new Map<number, ProcessInfo>();
  for (const entry of readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) continue;
    const pid = Number(entry);
    try {
      const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
      const rightParen = stat.lastIndexOf(")");
      const afterComm = stat.slice(rightParen + 2).split(" ");
      const ppid = Number(afterComm[1]);
      const rssPages = Number(afterComm[21]);
      const cmdline = readFileSync(`/proc/${pid}/cmdline`, "utf8").replaceAll("\0", " ").trim();
      processes.set(pid, {
        pid,
        ppid,
        rssBytes: Number.isFinite(rssPages) ? rssPages * 4096 : 0,
        command: cmdline || `pid-${pid}`
      });
    } catch {
      // Process may exit while sampling.
    }
  }

  const included = new Set<number>([rootPid]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const process of processes.values()) {
      if (included.has(process.ppid) && !included.has(process.pid)) {
        included.add(process.pid);
        changed = true;
      }
    }
  }
  return [...processes.values()].filter((process) => included.has(process.pid));
}

export interface MemoryRound {
  round: number;
  peakRssBytes: number;
  peakRssMiB: number;
  afterCloseRssBytes: number;
  afterCloseRssMiB: number;
  samples: number;
  peakProcessCount: number;
  peakTopProcesses: Array<{ pid: number; rssMiB: number; command: string }>;
}

export class BrowserMemorySampler {
  private timer: ReturnType<typeof setInterval> | null = null;
  private currentRound: number | null = null;
  private roundPeakBytes = 0;
  private roundSampleCount = 0;
  private roundPeakProcesses: ProcessInfo[] = [];
  readonly rounds: MemoryRound[] = [];

  constructor(private readonly browserProcessPid: () => number | null) {}

  start(intervalMs = 150): void {
    this.timer = setInterval(() => {
      void this.sampleCurrent();
    }, intervalMs);
  }

  stop(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  beginRound(round: number): void {
    this.currentRound = round;
    this.roundPeakBytes = 0;
    this.roundSampleCount = 0;
    this.roundPeakProcesses = [];
    void this.sampleCurrent();
  }

  async endRound(): Promise<MemoryRound | null> {
    await this.sampleCurrent();
    const pid = this.browserProcessPid();
    const processes = pid ? readProcessTree(pid) : [];
    const afterCloseBytes = processes.reduce((sum, process) => sum + process.rssBytes, 0);
    const round: MemoryRound = {
      round: this.currentRound ?? this.rounds.length + 1,
      peakRssBytes: this.roundPeakBytes,
      peakRssMiB: this.roundPeakBytes / (1024 * 1024),
      afterCloseRssBytes: afterCloseBytes,
      afterCloseRssMiB: afterCloseBytes / (1024 * 1024),
      samples: this.roundSampleCount,
      peakProcessCount: this.roundPeakProcesses.length,
      peakTopProcesses: [...this.roundPeakProcesses]
        .sort((a, b) => b.rssBytes - a.rssBytes)
        .slice(0, 8)
        .map((process) => ({ pid: process.pid, rssMiB: process.rssBytes / (1024 * 1024), command: process.command.slice(0, 220) }))
    };
    this.rounds.push(round);
    this.currentRound = null;
    return round;
  }

  private async sampleCurrent(): Promise<void> {
    if (this.currentRound === null) return;
    const pid = this.browserProcessPid();
    if (!pid) return;
    const processes = readProcessTree(pid);
    const total = processes.reduce((sum, process) => sum + process.rssBytes, 0);
    this.roundSampleCount += 1;
    if (total > this.roundPeakBytes) {
      this.roundPeakBytes = total;
      this.roundPeakProcesses = processes;
    }
  }
}

export async function writeJsonl(filePath: string, records: unknown[]): Promise<void> {
  await mkdir(path.dirname(filePath), { recursive: true });
  const content = records.map((record) => JSON.stringify(record)).join("\n") + "\n";
  await writeFile(filePath, content, "utf8");
}

export async function writeJson(filePath: string, value: unknown): Promise<void> {
  await mkdir(path.dirname(filePath), { recursive: true });
  await writeFile(filePath, JSON.stringify(value, null, 2), "utf8");
}

export function quantile(values: number[], ratio: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * ratio) - 1);
  return sorted[Math.max(0, index)];
}
