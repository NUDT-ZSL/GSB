import { execFileSync } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { resolve } from "node:path";
import { chromium, type Browser } from "playwright";
import { ROOT } from "../util.js";

export function findChromiumExecutable(): string | undefined {
  const explicit = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
  if (explicit && existsSync(explicit)) {
    return explicit;
  }
  const homeCandidates = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    "/home/liang/.cache/ms-playwright",
    resolve(homedir(), ".cache/ms-playwright"),
    "/root/.cache/ms-playwright",
  ].filter((candidate): candidate is string => Boolean(candidate));

  for (const root of homeCandidates) {
    if (!existsSync(root)) {
      continue;
    }
    const directories = readdirSync(root)
      .filter((name) => name.startsWith("chromium-"))
      .sort()
      .reverse();
    for (const directory of directories) {
      const executable = resolve(root, directory, "chrome-linux64/chrome");
      if (existsSync(executable)) {
        return executable;
      }
    }
  }
  return undefined;
}

export function ensureChromiumLibraries(): string {
  const localLibraryPath = resolve(ROOT, "runtime/chromium-libs/usr/lib/x86_64-linux-gnu");
  const fallbackLibraryPath =
    "/home/liang/feedback/uid42a8691e-default-1237/runtime/chromium-libs/usr/lib/x86_64-linux-gnu";
  const libraryPath = existsSync(localLibraryPath) ? localLibraryPath : fallbackLibraryPath;
  if (existsSync(libraryPath)) {
    process.env.LD_LIBRARY_PATH = [libraryPath, process.env.LD_LIBRARY_PATH]
      .filter(Boolean)
      .join(":");
  }
  return libraryPath;
}

export interface LaunchedBrowser {
  browser: Browser;
  executablePath: string;
  librariesPath: string;
  version: string;
  rootPid?: number;
}

function findChromeRootPid(parentPid = process.pid): number | undefined {
  try {
    const output = execFileSync("ps", ["-eo", "pid=,ppid=,comm="], {
      encoding: "utf8",
      maxBuffer: 4 * 1024 * 1024,
    });
    const candidates: number[] = [];
    for (const line of output.split("\n")) {
      const match = line.trim().match(/^(\d+)\s+(\d+)\s+(.+)$/);
      if (!match) {
        continue;
      }
      const pid = Number(match[1]);
      const ppid = Number(match[2]);
      const comm = match[3]!.trim();
      if (ppid === parentPid && comm === "chrome") {
        candidates.push(pid);
      }
    }
    return candidates.sort((a, b) => a - b)[0];
  } catch {
    return undefined;
  }
}

export async function launchChromium(): Promise<LaunchedBrowser> {
  const librariesPath = ensureChromiumLibraries();
  const executablePath = findChromiumExecutable();
  if (!process.env.XDG_DATA_HOME && existsSync("/home/liang/.local/share/fonts")) {
    process.env.XDG_DATA_HOME = "/home/liang/.local/share";
  }
  const browser = await chromium.launch({
    headless: true,
    chromiumSandbox: false,
    ...(executablePath ? { executablePath } : {}),
    ignoreDefaultArgs: ["--disable-back-forward-cache"],
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--disable-background-networking",
      "--enable-back-forward-cache",
    ],
  });
  return {
    browser,
    executablePath: executablePath ?? "playwright-default",
    librariesPath,
    version: browser.version(),
    rootPid: findChromeRootPid(),
  };
}

interface ProcessInfo {
  pid: number;
  ppid: number;
  rssKb: number;
  comm: string;
}

function readProcessTable(): ProcessInfo[] {
  try {
    const output = execFileSync("ps", ["-eo", "pid=,ppid=,rss=,comm="], {
      encoding: "utf8",
      maxBuffer: 8 * 1024 * 1024,
    });
    return output
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => {
        const match = line.match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.+)$/);
        if (!match) {
          return null;
        }
        return {
          pid: Number(match[1]),
          ppid: Number(match[2]),
          rssKb: Number(match[3]),
          comm: match[4]!.trim(),
        };
      })
      .filter((process): process is ProcessInfo => process !== null);
  } catch {
    return [];
  }
}

export class ProcessTreeMemorySampler {
  private timer: NodeJS.Timeout | null = null;
  private samples: number[] = [];
  private peakRssKb = 0;

  constructor(private readonly rootPid?: number) {}

  start(intervalMs = 500): void {
    this.sample();
    this.timer = setInterval(() => this.sample(), intervalMs);
    this.timer.unref?.();
  }

  sample(): number {
    const processes = readProcessTable();
    const byPid = new Map(processes.map((process) => [process.pid, process]));
    const included = new Set<number>();
    const roots = this.rootPid ? [this.rootPid] : processes.filter((process) => /chrome|chromium|headless/i.test(process.comm)).map((process) => process.pid);
    const visit = (pid: number): void => {
      if (included.has(pid)) {
        return;
      }
      included.add(pid);
      for (const process of processes) {
        if (process.ppid === pid) {
          visit(process.pid);
        }
      }
    };
    for (const root of roots) {
      visit(root);
    }
    let totalRssKb = 0;
    for (const pid of included) {
      totalRssKb += byPid.get(pid)?.rssKb ?? 0;
    }
    this.samples.push(totalRssKb);
    this.peakRssKb = Math.max(this.peakRssKb, totalRssKb);
    return totalRssKb;
  }

  async stop(): Promise<{ peakRssMb: number; finalRssMb: number; sampleCount: number; samplesMb: number[] }> {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
    const finalRssKb = this.sample();
    return {
      peakRssMb: Number((this.peakRssKb / 1024).toFixed(2)),
      finalRssMb: Number((finalRssKb / 1024).toFixed(2)),
      sampleCount: this.samples.length,
      samplesMb: this.samples.map((rssKb) => Number((rssKb / 1024).toFixed(2))),
    };
  }
}
