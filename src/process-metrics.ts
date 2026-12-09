import { readFileSync, readdirSync } from "node:fs";

interface ProcessInfo {
  pid: number;
  ppid: number;
  rssBytes: number;
  commandLine: string;
}

function readProcesses(): ProcessInfo[] {
  const result: ProcessInfo[] = [];
  for (const entry of readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) {
      continue;
    }
    const pid = Number.parseInt(entry, 10);
    try {
      const status = readFileSync(`/proc/${pid}/status`, "utf8");
      const commandLine = readFileSync(`/proc/${pid}/cmdline`, "utf8").replaceAll("\u0000", " ");
      const rssLine = status.split("\n").find((line) => line.startsWith("VmRSS:"));
      const ppidLine = status.split("\n").find((line) => line.startsWith("PPid:"));
      const rssKb = rssLine ? Number.parseInt(rssLine.replace(/[^\d]/g, ""), 10) : 0;
      const ppid = ppidLine ? Number.parseInt(ppidLine.replace(/[^\d]/g, ""), 10) : 0;
      if (!Number.isFinite(rssKb) || !Number.isFinite(ppid)) {
        continue;
      }
      result.push({ pid, ppid, rssBytes: rssKb * 1024, commandLine });
    } catch {
      continue;
    }
  }
  return result;
}

function isChromiumProcess(processInfo: ProcessInfo): boolean {
  return /chrome|chromium/i.test(processInfo.commandLine) &&
    !processInfo.commandLine.includes("--version");
}

export function chromiumPidBaseline(): Set<number> {
  return new Set(readProcesses().filter(isChromiumProcess).map((entry) => entry.pid));
}

export class BrowserMemorySampler {
  private readonly baselinePids: Set<number>;
  private timer: NodeJS.Timeout | null = null;
  private peakBytes = 0;
  private rootPid: number | null = null;

  constructor(baselinePids: Set<number>) {
    this.baselinePids = baselinePids;
  }

  start(): void {
    this.sample();
    this.timer = setInterval(() => this.sample(), 200);
    this.timer.unref();
  }

  stop(): number {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
    this.sample();
    return this.peakBytes / (1024 * 1024);
  }

  private sample(): void {
    const processes = readProcesses();
    const newChromium = processes.filter(
      (entry) => isChromiumProcess(entry) && !this.baselinePids.has(entry.pid),
    );
    if (this.rootPid === null) {
      const root = newChromium.find(
        (entry) =>
          (entry.commandLine.includes("--remote-debugging-pipe") ||
            entry.commandLine.includes("--remote-debugging-port")) &&
          !entry.commandLine.includes("--type="),
      );
      this.rootPid = root?.pid ?? null;
    }

    let tracked = newChromium;
    if (this.rootPid !== null) {
      const children = new Map<number, number[]>();
      for (const entry of processes) {
        const existing = children.get(entry.ppid) ?? [];
        existing.push(entry.pid);
        children.set(entry.ppid, existing);
      }
      const descendantPids = new Set<number>([this.rootPid]);
      let cursor = [this.rootPid];
      while (cursor.length > 0) {
        cursor = cursor.flatMap((pid) => children.get(pid) ?? []).filter((pid) => !descendantPids.has(pid));
        for (const pid of cursor) {
          descendantPids.add(pid);
        }
      }
      tracked = processes.filter((entry) => descendantPids.has(entry.pid));
    }

    const rss = tracked.reduce((total, entry) => total + entry.rssBytes, 0);
    this.peakBytes = Math.max(this.peakBytes, rss);
  }
}
