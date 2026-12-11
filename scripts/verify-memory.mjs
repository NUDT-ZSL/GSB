import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const executablePath =
  process.env.CHROMIUM_PATH ||
  "/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome";
const baseUrl = process.env.ARCHIVE_URL || "http://127.0.0.1:4173/";

function processSnapshot() {
  const output = execFileSync("ps", ["-eo", "pid=,ppid=,rss=,args="], {
    encoding: "utf8",
  });
  return output
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const match = line.match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
      if (!match) return null;
      return {
        pid: Number(match[1]),
        parentPid: Number(match[2]),
        rssMiB: Number(match[3]) / 1024,
        command: match[4],
      };
    })
    .filter(Boolean);
}

async function measure(label, suffix, scrollAll) {
  const userDataDir = mkdtempSync(join(tmpdir(), `archive-memory-${label}-`));
  const context = await chromium.launchPersistentContext(userDataDir, {
    executablePath,
    headless: true,
    viewport: { width: 1440, height: 1000 },
  });
  const page = context.pages()[0] ?? (await context.newPage());
  await page.goto(`${baseUrl}${suffix}`, { waitUntil: "networkidle" });
  await page.waitForFunction(
    () => document.documentElement.dataset.archiveReady === "true",
  );
  await page.waitForTimeout(250);

  let peak = 0;
  let peakProcesses = [];
  const browserProcess = processSnapshot().find(
    (entry) =>
      entry.command.includes(userDataDir) && !entry.command.includes("--type="),
  );

  const browserDescendants = () => {
    if (!browserProcess) return [];
    const children = new Map();
    for (const entry of processSnapshot()) {
      const existing = children.get(entry.parentPid) ?? [];
      existing.push(entry);
      children.set(entry.parentPid, existing);
    }
    const result = [];
    const queue = [browserProcess.pid];
    while (queue.length > 0) {
      const parent = queue.shift();
      for (const child of children.get(parent) ?? []) {
        result.push(child);
        queue.push(child.pid);
      }
    }
    return result;
  };

  const sample = async () => {
    const processes = browserDescendants()
      .filter((entry) => entry.command.includes("--type=renderer"))
      .sort((left, right) => right.rssMiB - left.rssMiB);
    const total = processes.reduce((sum, entry) => sum + entry.rssMiB, 0);
    if (total > peak) {
      peak = total;
      peakProcesses = processes;
    }
    await page.waitForTimeout(60);
  };

  await sample();
  if (scrollAll) {
    const height = await page.evaluate(() => document.documentElement.scrollHeight);
    for (let y = 0; y < height; y += 700) {
      await page.evaluate((top) => window.scrollTo(0, top), y);
      await sample();
    }
  } else {
    await page.evaluate(() => window.scrollTo(0, innerHeight * 2.2));
    await sample();
  }

  const pageMetrics = await page.evaluate(() => {
    const cards = [...document.querySelectorAll(".sample-card")];
    return {
      cards: cards.length,
      domNodes: document.getElementsByTagName("*").length,
      documentHeight: document.documentElement.scrollHeight,
      archiveReady: document.documentElement.dataset.archiveReady,
      images: document.querySelectorAll(".field-media img").length,
      missingImages: document.querySelectorAll(".field-media.is-missing").length,
    };
  });

  await context.close();
  rmSync(userDataDir, { recursive: true, force: true });
  return {
    label,
    peakRendererMiB: Number(peak.toFixed(1)),
    peakProcesses: peakProcesses.map((entry) => ({
      pid: entry.pid,
      rssMiB: Number(entry.rssMiB.toFixed(1)),
    })),
    ...pageMetrics,
  };
}

const base = await measure("base", "", true);
const triple = await measure("triple", "?scale=3", false);

console.log(JSON.stringify({ base, triple }, null, 2));
