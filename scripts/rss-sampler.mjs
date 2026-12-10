// 采样本次验收启动的真实 Chromium（ms-playwright/chromium-1255）进程常驻内存（Linux /proc）。
// rendererRssMiB：renderer 进程峰值；treeRssMiB：全部 Chromium 进程 RSS 之和峰值。
// 顺序执行两个浏览器场景，采样窗口内的 chromium-1255 进程均归属于当前场景。

import { readdirSync, readFileSync } from 'node:fs';

function listProcesses() {
  const processes = new Map();
  for (const name of readdirSync('/proc')) {
    if (!/^\d+$/.test(name)) continue;
    const pid = Number(name);
    try {
      const stat = readFileSync(`/proc/${pid}/stat`, 'utf8');
      const closeParen = stat.lastIndexOf(')');
      const rest = stat.slice(closeParen + 2).split(' ');
      const ppid = Number(rest[1]); // state 后第一个字段为 ppid
      let rssKb = 0;
      try {
        const status = readFileSync(`/proc/${pid}/status`, 'utf8');
        const match = status.match(/^VmRSS:\s+(\d+)\s+kB/m);
        if (match) rssKb = Number(match[1]);
      } catch {
        // 进程可能已退出
      }
      let cmd = '';
      try {
        cmd = readFileSync(`/proc/${pid}/cmdline`, 'utf8').replaceAll('\0', ' ');
      } catch {
        // ignore
      }
      processes.set(pid, { pid, ppid, rssKb, cmd });
    } catch {
      // 跳过无法读取的进程
    }
  }
  return processes;
}

export class RssSampler {
  // marker：本次浏览器唯一的 --user-data-dir 路径，用于在共享机器上
  // 精确圈定本验收启动的 Chromium 进程树（排除其他并发任务的浏览器）。
  constructor(marker = null, intervalMs = 400) {
    this.marker = marker;
    this.intervalMs = intervalMs;
    this.timer = null;
    this.peaks = {};
    this.scenario = 'default';
  }

  start(scenario) {
    this.scenario = scenario;
    this.peaks[scenario] = { treeRssMiB: 0, rendererRssMiB: 0, rendererPid: null };
    this.sample();
    this.timer = setInterval(() => this.sample(), this.intervalMs);
    if (this.timer.unref) this.timer.unref();
  }

  sample() {
    const processes = listProcesses();
    let rootPid = null;
    const isBrowserMain = (cmd) =>
      !cmd.includes('chrome_crashpad_handler') &&
      /\/(?:chrome|chrome-headless-shell)(?:\s|$)/.test(cmd.slice(0, 260));
    if (this.marker) {
      for (const process of processes.values()) {
        if (process.cmd.includes(this.marker) && !process.cmd.includes('--type=') && isBrowserMain(process.cmd)) {
          rootPid = process.pid;
          break;
        }
      }
    } else {
      for (const process of processes.values()) {
        if (process.cmd.includes('ms-playwright') && /-1255\//.test(process.cmd) && !process.cmd.includes('--type=') && isBrowserMain(process.cmd)) {
          rootPid = process.pid;
          break;
        }
      }
    }
    if (!rootPid) return;

    const descendants = new Set([rootPid]);
    let changed = true;
    while (changed) {
      changed = false;
      for (const process of processes.values()) {
        if (process.ppid && descendants.has(process.ppid) && !descendants.has(process.pid)) {
          descendants.add(process.pid);
          changed = true;
        }
      }
    }
    let treeRssKb = 0;
    let rendererRssKb = 0;
    let rendererPid = null;
    let chromeProcessCount = 0;
    for (const pid of descendants) {
      const process = processes.get(pid);
      if (!process) continue;
      // 根进程由唯一 profile 标记（或本运行时缓存路径）圈定，其后代均为本浏览器进程；
      // 同时兼容完整 Chromium（chromium-1255/chrome-linux64）与 headless shell
      // （chromium_headless_shell-1255/chrome-headless-shell-linux64）。
      chromeProcessCount += 1;
      treeRssKb += process.rssKb;
      if (process.cmd.includes('--type=renderer') && process.rssKb > rendererRssKb) {
        rendererRssKb = process.rssKb;
        rendererPid = process.pid;
      }
    }
    const peak = this.peaks[this.scenario] ??= { treeRssMiB: 0, rendererRssMiB: 0, rendererPid: null };
    peak.treeRssMiB = Math.max(peak.treeRssMiB, treeRssKb / 1024);
    peak.rendererRssMiB = Math.max(peak.rendererRssMiB, rendererRssKb / 1024);
    if (rendererPid) peak.rendererPid = rendererPid;
    peak.chromeProcessCount = Math.max(peak.chromeProcessCount ?? 0, chromeProcessCount);
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    this.sample();
    return this.peaks;
  }
}
