import { execFile } from "node:child_process";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

export async function findChromiumRootPid(executablePath) {
  for (let attempt = 0; attempt < 20; attempt += 1) {
    try {
      const { stdout } = await execFileAsync("ps", ["-eo", "pid=,ppid=,args="], {
        maxBuffer: 8 * 1024 * 1024,
      });
      const candidates = [];
      for (const line of stdout.split("\n")) {
        const match = line.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/);
        if (!match) continue;
        const pid = Number(match[1]);
        const args = match[3];
        if (
          args.includes(executablePath) &&
          !args.includes("--type=") &&
          args.includes("--remote-debugging-pipe")
        ) {
          candidates.push(pid);
        }
      }
      if (candidates.length) return Math.max(...candidates);
    } catch {
      // retry process discovery
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return null;
}

export class ProcessTreeMemoryMonitor {
  constructor(rootPid, intervalMs = 250) {
    this.rootPid = rootPid;
    this.intervalMs = intervalMs;
    this.samples = [];
    this.timer = null;
    this.startedAt = null;
    this.peakBytes = 0;
    this.peakSample = null;
  }

  start() {
    this.startedAt = Date.now();
    this.timer = setInterval(() => {
      void this.sample();
    }, this.intervalMs);
    if (this.timer.unref) this.timer.unref();
  }

  async sample() {
    try {
      const { stdout } = await execFileAsync("ps", ["-eo", "pid=,ppid=,rss=,args="], {
        maxBuffer: 8 * 1024 * 1024,
      });
      const rows = [];
      for (const line of stdout.split("\n")) {
        const match = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
        if (!match) continue;
        rows.push({
          pid: Number(match[1]),
          ppid: Number(match[2]),
          rssKb: Number(match[3]),
          args: match[4],
        });
      }
      const childrenByParent = new Map();
      for (const row of rows) {
        const list = childrenByParent.get(row.ppid) ?? [];
        list.push(row);
        childrenByParent.set(row.ppid, list);
      }
      const descendants = new Set([this.rootPid]);
      const queue = [this.rootPid];
      while (queue.length) {
        const pid = queue.shift();
        for (const child of childrenByParent.get(pid) ?? []) {
          if (!descendants.has(child.pid)) {
            descendants.add(child.pid);
            queue.push(child.pid);
          }
        }
      }
      const processes = rows.filter((row) => descendants.has(row.pid));
      const rssBytes = processes.reduce((sum, row) => sum + row.rssKb * 1024, 0);
      const sample = {
        elapsedMs: Date.now() - this.startedAt,
        rssBytes,
        processCount: processes.length,
        largestProcessBytes: processes.reduce((max, row) => Math.max(max, row.rssKb * 1024), 0),
      };
      this.samples.push(sample);
      if (rssBytes > this.peakBytes) {
        this.peakBytes = rssBytes;
        this.peakSample = sample;
      }
    } catch {
      // A transient ps failure must not fail the release audit; final peak is still bounded by sampled evidence.
    }
  }

  async stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    await this.sample();
    return {
      rootPid: this.rootPid,
      sampleCount: this.samples.length,
      peakBytes: this.peakBytes,
      peakRssMiB: Number((this.peakBytes / 1024 / 1024).toFixed(2)),
      peakSample: this.peakSample,
      samples: this.samples,
    };
  }
}
