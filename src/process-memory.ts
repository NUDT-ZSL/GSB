import { execFileSync } from "node:child_process";

export interface PeakMemoryMonitor {
  stop: () => { nodePeakRssBytes: number; treePeakRssBytes: number };
}

function treeRssBytes(rootPid: number): number {
  try {
    const output = execFileSync(
      "ps",
      ["-eo", "pid=,ppid=,rss=", "--no-headers"],
      { encoding: "utf8", timeout: 2_000 },
    );
    const processes = output
      .trim()
      .split("\n")
      .map((line) => line.trim().split(/\s+/).map(Number))
      .filter(
        (row): row is [number, number, number] =>
          row.length === 3 &&
          Number.isFinite(row[0]) &&
          Number.isFinite(row[1]) &&
          Number.isFinite(row[2]),
      );
    const children = new Map<number, number[]>();
    const rss = new Map<number, number>();
    for (const [pid, parent, memory] of processes) {
      rss.set(pid, memory * 1024);
      const list = children.get(parent) ?? [];
      list.push(pid);
      children.set(parent, list);
    }
    const stack = [rootPid];
    const seen = new Set<number>();
    let total = 0;
    while (stack.length > 0) {
      const pid = stack.pop()!;
      if (seen.has(pid)) {
        continue;
      }
      seen.add(pid);
      total += rss.get(pid) ?? 0;
      for (const child of children.get(pid) ?? []) {
        stack.push(child);
      }
    }
    return total;
  } catch {
    return 0;
  }
}

export function startPeakMemoryMonitor(
  intervalMs = 100,
): PeakMemoryMonitor {
  let nodePeakRssBytes = process.memoryUsage().rss;
  let treePeakRssBytes = treeRssBytes(process.pid);
  const timer = setInterval(() => {
    nodePeakRssBytes = Math.max(
      nodePeakRssBytes,
      process.memoryUsage().rss,
    );
    treePeakRssBytes = Math.max(
      treePeakRssBytes,
      treeRssBytes(process.pid),
    );
  }, intervalMs);
  timer.unref();
  return {
    stop: () => {
      clearInterval(timer);
      nodePeakRssBytes = Math.max(
        nodePeakRssBytes,
        process.memoryUsage().rss,
      );
      treePeakRssBytes = Math.max(
        treePeakRssBytes,
        treeRssBytes(process.pid),
      );
      return { nodePeakRssBytes, treePeakRssBytes };
    },
  };
}
