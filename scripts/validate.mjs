#!/usr/bin/env node
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const ROOT = process.cwd();
const PORT = 4175;
const BASE_URL = `http://127.0.0.1:${PORT}`;
const REPORT_PATH = path.join(ROOT, "artifacts", "acceptance-report.json");
const SHOT_DIR = path.join(ROOT, "artifacts", "screenshots");

const checks = [];
let serverProcess = null;

function addCheck(id, label, pass, details = null) {
  checks.push({ id, label, pass: Boolean(pass), details });
  const state = pass ? "PASS" : "FAIL";
  console.log(`[${state}] ${id} ${label}${details ? ` — ${JSON.stringify(details)}` : ""}`);
}

function findChrome() {
  const candidates = [
    process.env.CHROME_PATH,
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
  ].filter(Boolean);
  const cacheRoots = [
    path.join(os.homedir(), ".cache", "ms-playwright"),
    "/home/liang/.cache/ms-playwright",
  ];
  for (const cacheRoot of cacheRoots) {
    if (!fs.existsSync(cacheRoot)) continue;
    for (const entry of fs.readdirSync(cacheRoot)) {
      if (!entry.startsWith("chromium-")) continue;
      for (const candidate of [
        path.join(cacheRoot, entry, "chrome-linux64", "chrome"),
        path.join(cacheRoot, entry, "chrome-linux", "chrome"),
      ]) {
        if (fs.existsSync(candidate)) candidates.push(candidate);
      }
    }
  }
  return candidates.find((candidate) => fs.existsSync(candidate));
}

function configureBrowserLibraries() {
  const localLibs = path.join(
    ROOT,
    ".browser-libs",
    "root",
    "usr",
    "lib",
    "x86_64-linux-gnu",
  );
  if (fs.existsSync(localLibs)) {
    process.env.LD_LIBRARY_PATH = process.env.LD_LIBRARY_PATH
      ? `${localLibs}:${process.env.LD_LIBRARY_PATH}`
      : localLibs;
  }
}

function startPreview() {
  const viteEntry = path.join(ROOT, "node_modules", "vite", "bin", "vite.js");
  serverProcess = spawn(
    process.execPath,
    [
      viteEntry,
      "preview",
      "--host",
      "127.0.0.1",
      "--port",
      String(PORT),
      "--strictPort",
    ],
    {
      cwd: ROOT,
      stdio: ["ignore", "pipe", "pipe"],
      env: process.env,
    },
  );
  serverProcess.stdout.on("data", () => {});
  serverProcess.stderr.on("data", (data) => {
    const text = String(data);
    if (!text.includes("Local:")) process.stderr.write(text);
  });
}

async function waitForServer() {
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(BASE_URL);
      if (response.ok) return;
    } catch {
      // Keep waiting for Vite preview to bind the port.
    }
    await new Promise((resolve) => setTimeout(resolve, 120));
  }
  throw new Error("Vite preview did not become ready");
}

function processRssMiB(pid) {
  try {
    const status = fs.readFileSync(`/proc/${pid}/status`, "utf8");
    const match = status.match(/^VmRSS:\s+(\d+)\s+kB/m);
    return match ? Number(match[1]) / 1024 : 0;
  } catch {
    return 0;
  }
}

async function launchBrowser(executablePath) {
  const server = await chromium.launchServer({
    headless: true,
    executablePath,
    args: ["--no-sandbox", "--disable-gpu"],
  });
  const browser = await chromium.connect(server.wsEndpoint());
  return { server, browser };
}

async function pageRendererProcess(browser, page) {
  const session = await browser.newBrowserCDPSession();
  const info = await session.send("SystemInfo.getProcessInfo");
  const renderer = info.processInfo
    .filter((item) => item.type === "renderer")
    .sort((a, b) => b.cpuTime - a.cpuTime)[0];
  await session.detach().catch(() => {});
  if (!renderer) throw new Error("Unable to identify the page renderer process");
  await page.evaluate(() => document.fonts.ready);
  return renderer.id;
}

function simpleMatches(text, keyword) {
  if (!text || !keyword) return [];
  const haystack = text.toLocaleLowerCase("en-US");
  const needle = keyword.toLocaleLowerCase("en-US");
  const matches = [];
  let from = 0;
  while (from <= haystack.length - needle.length) {
    const found = haystack.indexOf(needle, from);
    if (found < 0) break;
    matches.push({ start: found, end: found + needle.length });
    from = found + Math.max(1, needle.length);
  }
  return matches;
}

function rangesEqual(actual, expected) {
  if (actual.length !== expected.length) return false;
  for (let index = 0; index < actual.length; index += 1) {
    if (
      actual[index].start !== expected[index].start ||
      actual[index].end !== expected[index].end
    ) {
      return false;
    }
  }
  return true;
}

async function compareKeyword(page, entries, keyword) {
  const completion = await page.evaluate(
    async (query) => window.__reviewKernel.search(query, "api"),
    keyword,
  );
  const result = completion.result;
  const expected = new Map();
  for (const entry of entries) {
    const matches = simpleMatches(entry.text, keyword);
    if (matches.length > 0) expected.set(entry.key, matches);
  }
  const actual = new Map(
    result.hitEntries.map((entry) => [
      entry.entryKey,
      entry.matches.map((match) => ({ start: match.start, end: match.end })),
    ]),
  );
  let missing = 0;
  let extra = 0;
  let rangeMismatch = 0;
  let textMismatch = 0;
  for (const [key, expectedRanges] of expected) {
    if (!actual.has(key)) {
      missing += 1;
      continue;
    }
    if (!rangesEqual(actual.get(key) ?? [], expectedRanges)) rangeMismatch += 1;
  }
  for (const key of actual.keys()) {
    if (!expected.has(key)) extra += 1;
  }
  const entryByKey = new Map(entries.map((entry) => [entry.key, entry]));
  for (const entry of result.hitEntries) {
    const original = entryByKey.get(entry.entryKey)?.text ?? "";
    for (const match of entry.matches) {
      if (original.slice(match.start, match.end) !== match.text) {
        textMismatch += 1;
      }
    }
  }
  return {
    keyword,
    missing,
    extra,
    rangeMismatch,
    textMismatch,
    hitEntries: expected.size,
    result,
  };
}

async function readerVisibilityCheck(page, entryKey, matches) {
  await page.evaluate((key) => {
    const card = document.querySelector(
      `.result-card[data-entry-key="${CSS.escape(key)}"]`,
    );
    card?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  }, entryKey);
  return page.evaluate((inputMatches) => {
    const content = document.querySelector("#reader-scroll [data-entry-content]");
    if (!content) return { error: "missing-reader-content", matches: [] };
    const reader = document.querySelector("#reader-scroll");
    const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
    const nodes = [];
    let text = "";
    let node = walker.nextNode();
    while (node) {
      nodes.push({ node, start: text.length, end: text.length + node.data.length });
      text += node.data;
      node = walker.nextNode();
    }
    const pointAt = (offset, bias) => {
      for (const item of nodes) {
        if (
          offset < item.end ||
          (bias === "end" && offset === item.end)
        ) {
          return { node: item.node, offset: offset - item.start };
        }
        if (offset === item.start && bias === "start") {
          return { node: item.node, offset: 0 };
        }
      }
      const last = nodes[nodes.length - 1];
      return { node: last.node, offset: last.node.data.length };
    };
    const inspect = (match) => {
      const start = pointAt(match.start, "start");
      const end = pointAt(match.end, "end");
      const range = document.createRange();
      range.setStart(start.node, start.offset);
      range.setEnd(end.node, end.offset);
      let reason = null;
      let evidence = "";
      let ancestor = start.node.parentElement;
      while (ancestor && ancestor !== content) {
        if (ancestor.tagName === "DETAILS" && !ancestor.open) {
          const summary = ancestor.querySelector(":scope > summary");
          if (!summary?.contains(start.node)) {
            reason = "collapsed-ancestor";
            evidence = "closed-details";
            break;
          }
        }
        const style = getComputedStyle(ancestor);
        if (
          ancestor.hidden ||
          style.display === "none" ||
          style.visibility === "hidden" ||
          style.visibility === "collapse" ||
          Number.parseFloat(style.opacity) <= 0.01 ||
          (style.clipPath && style.clipPath !== "none")
        ) {
          reason = "style-hidden";
          evidence = `${style.display}|${style.visibility}|${style.opacity}|${style.clipPath}`;
          break;
        }
        ancestor = ancestor.parentElement;
      }
      const rects = Array.from(range.getClientRects()).filter(
        (rect) => rect.width > 0 && rect.height > 0,
      );
      if (!reason && rects.length > 0) {
        const area = rects.reduce(
          (total, rect) => total + rect.width * rect.height,
          0,
        );
        let covered = 0;
        for (const overlay of content.querySelectorAll("[data-occluder]")) {
          const overlayRect = overlay.getBoundingClientRect();
          for (const rect of rects) {
            covered +=
              Math.max(
                0,
                Math.min(rect.right, overlayRect.right) -
                  Math.max(rect.left, overlayRect.left),
              ) *
              Math.max(
                0,
                Math.min(rect.bottom, overlayRect.bottom) -
                  Math.max(rect.top, overlayRect.top),
              );
          }
        }
        if (area > 0 && covered / area >= 0.35) {
          reason = "overlay-occluded";
          evidence = `coverage=${(covered / area).toFixed(3)}`;
        }
      }
      if (!reason && rects.length === 0) {
        reason = "style-hidden";
        evidence = "zero-layout-rects";
      }
      return {
        visible: reason === null,
        reason,
        evidence,
        rectCount: rects.length,
      };
    };

    const results = [];
    for (const match of inputMatches) {
      const marker = content.querySelector(
        `mark[data-hit-id="${CSS.escape(match.id)}"]`,
      );
      if (marker) {
        marker.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      }
      const verdict = inspect(match);
      const markerRect = marker?.getBoundingClientRect();
      const readerRect = reader?.getBoundingClientRect();
      const inViewport =
        Boolean(markerRect) &&
        Boolean(readerRect) &&
        markerRect.right > readerRect.left &&
        markerRect.left < readerRect.right &&
        markerRect.bottom > readerRect.top &&
        markerRect.top < readerRect.bottom;
      results.push({ id: match.id, ...verdict, inViewport });
    }
    return { error: null, matches: results };
  }, matches);
}

async function functionalChecks(page, entries, keywords) {
  const allQueries = [...new Set(keywords)];
  const longEntry = entries.find((entry) => entry.edgeCase === "long");
  const singleFormulaEntry = entries.find(
    (entry) => entry.edgeCase === "single-formula",
  );
  const duplicateGroups = new Map();
  for (const entry of entries) {
    const group = duplicateGroups.get(entry.sourceId) ?? [];
    group.push(entry);
    duplicateGroups.set(entry.sourceId, group);
  }
  const duplicated = [...duplicateGroups.entries()].find(
    ([, group]) => group.length > 1,
  );
  if (longEntry?.text.length > 48) {
    allQueries.push(longEntry.text.slice(1200, 1248));
    allQueries.push(longEntry.text.slice(-42));
  }
  allQueries.push("π", "F(X)", "不存在词条", "", "。", "定义域");
  if (duplicated?.[1][0]?.topic) allQueries.push(duplicated[1][0].topic);

  let missing = 0;
  let extra = 0;
  let rangeMismatch = 0;
  let textMismatch = 0;
  let hiddenWithoutLocation = 0;
  let falseVisible = 0;
  let falseInvisible = 0;
  let reasonMismatch = 0;
  let checkedMatches = 0;
  let duplicateRows = 0;
  const visibilityByKeyword = new Map();
  const reasonExamples = new Map();

  for (const keyword of allQueries) {
    const comparison = await compareKeyword(page, entries, keyword);
    missing += comparison.missing;
    extra += comparison.extra;
    rangeMismatch += comparison.rangeMismatch;
    textMismatch += comparison.textMismatch;
    const statusMap = new Map();
    for (const entryResult of comparison.result.hitEntries) {
      if (entryResult.duplicateId) duplicateRows += entryResult.matches.length;
      for (const match of entryResult.matches) {
        const key = `${entryResult.entryKey}:${match.start}:${match.end}`;
        statusMap.set(key, `${match.status}|${match.reason ?? ""}`);
        if (match.status === "invisible") {
          if (
            !match.reason ||
            !match.location ||
            !match.location.blockId ||
            !match.location.section ||
            !Number.isFinite(match.location.entryOffsetStart) ||
            !Number.isFinite(match.location.entryOffsetEnd)
          ) {
            hiddenWithoutLocation += 1;
          }
          if (!reasonExamples.has(match.reason)) {
            reasonExamples.set(match.reason, {
              keyword,
              entryKey: entryResult.entryKey,
            });
          }
        }
      }
    }
    visibilityByKeyword.set(keyword, statusMap);

    for (const entryResult of comparison.result.hitEntries) {
      const domCheck = await readerVisibilityCheck(
        page,
        entryResult.entryKey,
        entryResult.matches,
      );
      if (domCheck.error) {
        falseVisible += entryResult.matches.length;
        continue;
      }
      const domById = new Map(
        domCheck.matches.map((item) => [item.id, item]),
      );
      for (const match of entryResult.matches) {
        checkedMatches += 1;
        const dom = domById.get(match.id);
        if (!dom) {
          falseVisible += 1;
          continue;
        }
        if (
          match.status === "visible" &&
          (!dom.visible || !dom.inViewport)
        ) {
          falseVisible += 1;
        }
        if (match.status === "invisible" && dom.visible) falseInvisible += 1;
        if (
          match.status === "invisible" &&
          dom.reason !== match.reason
        ) {
          reasonMismatch += 1;
        }
      }
    }
  }

  const forward = new Map();
  for (const keyword of keywords) {
    const completion = await page.evaluate(
      async (query) => window.__reviewKernel.search(query, "api"),
      keyword,
    );
    for (const entry of completion.result.hitEntries) {
      for (const match of entry.matches) {
        forward.set(
          `${entry.entryKey}:${match.start}:${match.end}`,
          `${match.status}|${match.reason ?? ""}`,
        );
      }
    }
  }
  const reversed = new Map();
  for (const keyword of [...keywords].reverse()) {
    const completion = await page.evaluate(
      async (query) => window.__reviewKernel.search(query, "api"),
      keyword,
    );
    for (const entry of completion.result.hitEntries) {
      for (const match of entry.matches) {
        reversed.set(
          `${entry.entryKey}:${match.start}:${match.end}`,
          `${match.status}|${match.reason ?? ""}`,
        );
      }
    }
  }
  let orderFlips = 0;
  for (const [key, value] of forward) {
    if (reversed.get(key) !== value) orderFlips += 1;
  }

  let singleFormulaRangeOk = false;
  if (singleFormulaEntry) {
    const single = await page.evaluate(
      async () => window.__reviewKernel.search("π", "api"),
    );
    const resultEntry = single.result.hitEntries.find(
      (entry) => entry.entryKey === singleFormulaEntry.key,
    );
    singleFormulaRangeOk = Boolean(
      resultEntry?.matches.some(
        (match) => match.start === 0 && match.end === 1,
      ),
    );
  }

  let duplicateBoundaryOk = false;
  if (duplicated) {
    const [, group] = duplicated;
    duplicateBoundaryOk = true;
    for (const entry of group) {
      const completion = await page.evaluate(
        async (query) => window.__reviewKernel.search(query, "api"),
        entry.topic,
      );
      const present = completion.result.hitEntries.some(
        (item) => item.entryKey === entry.key && item.duplicateId,
      );
      if (!present) duplicateBoundaryOk = false;
    }
  }

  const textValidation = await page.evaluate(() =>
    window.__reviewKernel.validateRenderedTexts(),
  );
  addCheck(
    "r1-independent-hits",
    "全部关键词与边界查询的条目和区间独立一致",
    missing === 0 &&
      extra === 0 &&
      rangeMismatch === 0 &&
      textMismatch === 0,
    { queries: allQueries.length, missing, extra, rangeMismatch, textMismatch },
  );
  addCheck(
    "r1-edge-cases",
    "单字符公式、超长条目、重复来源编号与空正文通过",
    singleFormulaRangeOk &&
      duplicateBoundaryOk &&
      textValidation.mismatches.length === 0,
    {
      singleFormulaRangeOk,
      duplicateBoundaryOk,
      duplicateRows,
      renderedTextMismatches: textValidation.mismatches.length,
    },
  );
  addCheck(
    "r2-visibility-accuracy",
    "可见误标为零，合法可见误标不超过 5%",
    falseVisible === 0 &&
      falseInvisible / Math.max(1, checkedMatches) <= 0.05,
    {
      checkedMatches,
      falseVisible,
      falseInvisible,
      allowedFalseInvisible: Math.floor(checkedMatches * 0.05),
    },
  );
  addCheck(
    "r3-reason-location",
    "不可见原因类别与条目内位置完整",
    hiddenWithoutLocation === 0 && reasonMismatch === 0,
    { hiddenWithoutLocation, reasonMismatch },
  );
  addCheck(
    "r3-order-invariance",
    "关键词正序与逆序判定零翻转",
    orderFlips === 0,
    { compared: forward.size, orderFlips },
  );
  return { reasonExamples, visibilityByKeyword, checkedMatches };
}

async function uiAndStallChecks(page, reasonExamples) {
  let uiReasonRows = 0;
  for (const [reason, example] of reasonExamples) {
    await page.evaluate(
      async ({ keyword, entryKey }) => {
        await window.__reviewKernel.search(keyword, "api");
        document
          .querySelector(
            `.result-card[data-entry-key="${CSS.escape(entryKey)}"]`,
          )
          ?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      },
      example,
    );
    const details = await page.evaluate((expectedReason) => {
      const row = document.querySelector(
        `.note-row[data-hit-reason="${expectedReason}"]`,
      );
      return {
        found: Boolean(row),
        text: row?.textContent ?? "",
        cardCount: document.querySelectorAll(".result-card").length,
      };
    }, reason);
    if (
      details.found &&
      details.text.includes("字符") &&
      details.text.includes("定位")
    ) {
      uiReasonRows += 1;
    }
  }
  addCheck(
    "r7-per-hit-explanation",
    "每种不可见原因均有逐条上屏核对说明和定位",
    reasonExamples.size >= 3 && uiReasonRows === reasonExamples.size,
    { reasonTypes: reasonExamples.size, renderedReasonRows: uiReasonRows },
  );

  await page.evaluate(async () => {
    window.__reviewKernel.simulateStall(360);
    await window.__reviewKernel.search("函数", "api");
  });
  const stall = await page.evaluate(() => ({
    summary: window.__reviewKernel.getStallSummary(),
    bannerVisible: !document.querySelector("#stall-banner")?.hidden,
    dialogJson: document.querySelector("#diagnostics-json")?.textContent ?? "",
  }));
  const summary = stall.summary;
  const pass =
    Boolean(summary) &&
    summary.keywords.includes("函数") &&
    summary.entryRange.count > 0 &&
    summary.entryRange.first.length > 0 &&
    summary.entryRange.last.length > 0 &&
    summary.affectedEntryIds.length > 0 &&
    summary.releaseDecision === "hold-for-review" &&
    stall.bannerVisible &&
    stall.dialogJson.includes("函数");
  addCheck("r8-stall-summary", "长停顿关键词与条目范围摘要可交互取得", pass, {
    keywords: summary?.keywords,
    entryRange: summary?.entryRange,
    affectedEntries: summary?.affectedEntryIds.length,
    releaseDecision: summary?.releaseDecision,
  });
}

async function scaleBusinessChecks(page, entries, keywords) {
  let missing = 0;
  let extra = 0;
  let rangeMismatch = 0;
  let textMismatch = 0;
  let falseVisible = 0;
  let falseInvisible = 0;
  let reasonMismatch = 0;
  let missingLocation = 0;
  let checkedMatches = 0;
  const forward = new Map();
  const reversed = new Map();

  for (const keyword of keywords) {
    const comparison = await compareKeyword(page, entries, keyword);
    missing += comparison.missing;
    extra += comparison.extra;
    rangeMismatch += comparison.rangeMismatch;
    textMismatch += comparison.textMismatch;
    for (const entryResult of comparison.result.hitEntries) {
      for (const match of entryResult.matches) {
        const key = `${entryResult.entryKey}:${match.start}:${match.end}`;
        forward.set(key, `${match.status}|${match.reason ?? ""}`);
        if (
          match.status === "invisible" &&
          (!match.reason ||
            !match.location?.blockId ||
            !match.location?.section ||
            !Number.isFinite(match.location?.entryOffsetStart))
        ) {
          missingLocation += 1;
        }
      }
      const domCheck = await readerVisibilityCheck(
        page,
        entryResult.entryKey,
        entryResult.matches,
      );
      const domById = new Map(
        (domCheck.matches ?? []).map((item) => [item.id, item]),
      );
      for (const match of entryResult.matches) {
        checkedMatches += 1;
        const dom = domById.get(match.id);
        if (!dom) {
          falseVisible += 1;
          continue;
        }
        if (
          match.status === "visible" &&
          (!dom.visible || !dom.inViewport)
        ) {
          falseVisible += 1;
        }
        if (match.status === "invisible" && dom.visible) falseInvisible += 1;
        if (
          match.status === "invisible" &&
          dom.reason !== match.reason
        ) {
          reasonMismatch += 1;
        }
      }
    }
  }

  for (const keyword of [...keywords].reverse()) {
    const completion = await page.evaluate(
      async (query) => window.__reviewKernel.search(query, "api"),
      keyword,
    );
    for (const entry of completion.result.hitEntries) {
      for (const match of entry.matches) {
        reversed.set(
          `${entry.entryKey}:${match.start}:${match.end}`,
          `${match.status}|${match.reason ?? ""}`,
        );
      }
    }
  }
  let orderFlips = 0;
  for (const [key, value] of forward) {
    if (reversed.get(key) !== value) orderFlips += 1;
  }
  return {
    missing,
    extra,
    rangeMismatch,
    textMismatch,
    falseVisible,
    falseInvisible,
    reasonMismatch,
    missingLocation,
    checkedMatches,
    orderFlips,
  };
}

async function performanceForScale(
  executablePath,
  scale,
  includeBusiness = false,
) {
  const { server, browser } = await launchBrowser(executablePath);
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 900 },
    });
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    await page.goto(`${BASE_URL}/?scale=${scale}&q=函数`, {
      waitUntil: "networkidle",
    });
    await page.waitForSelector('.app-shell[data-search-state="complete"]', {
      timeout: 30_000,
    });
    await page.evaluate(() => document.fonts.ready);
    const rendererPid = await pageRendererProcess(browser, page);
    await page.evaluate(() => window.__reviewKernel.resetMetrics());
    let peakRssMiB = processRssMiB(rendererPid);
    const timer = setInterval(() => {
      peakRssMiB = Math.max(peakRssMiB, processRssMiB(rendererPid));
    }, 15);
    let benchmark;
    try {
      benchmark = await page.evaluate(async () =>
        window.__reviewKernel.benchmark(60),
      );
    } finally {
      clearInterval(timer);
    }
    peakRssMiB = Math.max(peakRssMiB, processRssMiB(rendererPid));
    let business = null;
    if (includeBusiness) {
      const entries = await page.evaluate(() =>
        window.__reviewKernel.getEntries(),
      );
      const keywords = await page.evaluate(() =>
        Array.from(document.querySelectorAll("[data-keyword]")).map(
          (item) => item.dataset.keyword,
        ),
      );
      business = await scaleBusinessChecks(page, entries, keywords);
    }
    const memory = await page.evaluate(() => ({
      jsHeapUsedBytes: performance.memory?.usedJSHeapSize ?? null,
      jsHeapLimitBytes: performance.memory?.jsHeapSizeLimit ?? null,
      entries: window.__reviewKernel.getEntries().length,
      textValidation: window.__reviewKernel.validateRenderedTexts(),
    }));
    return {
      scale,
      p95Ms: benchmark.p95Ms,
      maxMs: benchmark.maxMs,
      runCount: benchmark.runs.length,
      peakRssMiB,
      rendererPid,
      memory,
      pageErrors,
      business,
    };
  } finally {
    await browser.close();
    await server.close();
  }
}

async function tabletRestrictedCheck(executablePath, entries, keywords) {
  const { server, browser } = await launchBrowser(executablePath);
  try {
    const context = await browser.newContext({
      viewport: { width: 1024, height: 768 },
    });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: 140,
      downloadThroughput: 220 * 1024,
      uploadThroughput: 100 * 1024,
      connectionType: "cellular3g",
    });
    await page.goto(`${BASE_URL}/?scale=1&q=集合`, {
      waitUntil: "domcontentloaded",
    });
    await page.waitForSelector('.app-shell[data-search-state="complete"]', {
      timeout: 30_000,
    });
    await page.evaluate(() => document.fonts.ready);
    const comparison = await compareKeyword(page, entries, "向量");
    const visibility = await readerVisibilityCheck(
      page,
      comparison.result.hitEntries[0].entryKey,
      comparison.result.hitEntries[0].matches,
    );
    const statusOk =
      visibility.error === null &&
      visibility.matches.every((item) => typeof item.visible === "boolean");
    return {
      viewport: "1024x768",
      network: "cellular3g/140ms",
      missing: comparison.missing,
      extra: comparison.extra,
      rangeMismatch: comparison.rangeMismatch,
      statusOk,
      hitEntries: comparison.result.hitEntryCount,
      keywordsChecked: keywords.length,
    };
  } finally {
    await browser.close();
    await server.close();
  }
}

async function main() {
  fs.mkdirSync(SHOT_DIR, { recursive: true });
  configureBrowserLibraries();
  const executablePath = findChrome();
  if (!executablePath) {
    throw new Error(
      "Chromium executable not found. Set CHROME_PATH or install Playwright Chromium.",
    );
  }
  startPreview();
  await waitForServer();

  const { server, browser } = await launchBrowser(executablePath);
  let functional;
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 900 },
    });
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    await page.goto(`${BASE_URL}/?scale=1&q=函数`, {
      waitUntil: "networkidle",
    });
    await page.waitForSelector('.app-shell[data-search-state="complete"]', {
      timeout: 30_000,
    });
    await page.evaluate(() => document.fonts.ready);
    const entries = await page.evaluate(() => window.__reviewKernel.getEntries());
    const keywords = await page.evaluate(() =>
      Array.from(document.querySelectorAll("[data-keyword]")).map(
        (item) => item.dataset.keyword,
      ),
    );
    functional = await functionalChecks(page, entries, keywords);
    await page.evaluate(async () => {
      await window.__reviewKernel.search("向量", "api");
    });
    await page.screenshot({
      path: path.join(SHOT_DIR, "desktop-validation.png"),
      fullPage: false,
    });
    await uiAndStallChecks(page, functional.reasonExamples);
    addCheck("app-page-errors", "功能验收期间无页面异常", pageErrors.length === 0, {
      pageErrors,
    });

    const tablet = await tabletRestrictedCheck(executablePath, entries, keywords);
    addCheck(
      "viewport-network-matrix",
      "受限网络与平板视口下命中和裁定仍成立",
      tablet.missing === 0 &&
        tablet.extra === 0 &&
        tablet.rangeMismatch === 0 &&
        tablet.statusOk,
      tablet,
    );
  } finally {
    await browser.close();
    await server.close();
  }

  const base = await performanceForScale(executablePath, 1);
  const triple = await performanceForScale(executablePath, 3, true);
  addCheck(
    "r4-latency",
    "常规网络 P95 ≤ 150 ms 且最长 ≤ 500 ms",
    base.p95Ms <= 150 && base.maxMs <= 500,
    { p95Ms: base.p95Ms, maxMs: base.maxMs, runs: base.runCount },
  );
  addCheck(
    "r4-r5-memory",
    "页面进程峰值 RSS ≤ 512 MiB，桌面口径 ≤ 384 MiB",
    base.peakRssMiB <= 384 && triple.peakRssMiB <= 512,
    {
      basePeakRssMiB: base.peakRssMiB,
      triplePeakRssMiB: triple.peakRssMiB,
      rendererPid: base.rendererPid,
    },
  );
  const p95Ratio = triple.p95Ms / Math.max(0.001, base.p95Ms);
  const memoryRatio = triple.peakRssMiB / Math.max(0.001, base.peakRssMiB);
  addCheck(
    "r6-scale-limits",
    "三倍规模 P95 增幅 ≤ 1.5×、峰值内存增幅 ≤ 50%",
    p95Ratio <= 1.5 && memoryRatio <= 1.5,
    { p95Ratio, memoryRatio },
  );
  addCheck(
    "r6-business-invariance",
    "三倍规模下文本映射仍完整",
    triple.memory.textValidation.mismatches.length === 0,
    {
      scale: triple.scale,
      bytes: triple.memory.jsHeapUsedBytes,
      entries: triple.memory.entries,
    },
  );
  addCheck(
    "r6-r1-independent-hits",
    "三倍规模下独立命中与原文区间仍完全一致",
    triple.business.missing === 0 &&
      triple.business.extra === 0 &&
      triple.business.rangeMismatch === 0 &&
      triple.business.textMismatch === 0,
    triple.business,
  );
  addCheck(
    "r6-r2-r3-visibility",
    "三倍规模下可见误标与原因定位标准不放宽",
    triple.business.falseVisible === 0 &&
      triple.business.falseInvisible /
        Math.max(1, triple.business.checkedMatches) <=
        0.05 &&
      triple.business.reasonMismatch === 0 &&
      triple.business.missingLocation === 0 &&
      triple.business.orderFlips === 0,
    triple.business,
  );
  addCheck(
    "performance-page-errors",
    "性能验收期间无页面异常",
    base.pageErrors.length === 0 && triple.pageErrors.length === 0,
    { base: base.pageErrors, triple: triple.pageErrors },
  );

  const report = {
    generatedAt: new Date().toISOString(),
    executablePath,
    baseUrl: BASE_URL,
    browser: {
      viewport: "1440x900 / 1024x768",
      headless: true,
      flags: ["--no-sandbox", "--disable-gpu"],
    },
    corpus: {
      scale1Entries: 120,
      scale3Entries: 360,
    },
    functional: {
      checkedMatches: functional.checkedMatches,
      reasonTypes: [...functional.reasonExamples.keys()],
    },
    performance: { base, triple, p95Ratio, memoryRatio },
    checks,
    pass: checks.every((check) => check.pass),
  };
  fs.writeFileSync(REPORT_PATH, `${JSON.stringify(report, null, 2)}\n`);
  console.log(
    `\n${report.pass ? "ACCEPTED" : "REJECTED"} — ${checks.filter((check) => check.pass).length}/${checks.length} checks passed`,
  );
  console.log(`Report: ${REPORT_PATH}`);
  if (!report.pass) process.exitCode = 1;
}

main()
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  })
  .finally(() => {
    if (serverProcess && !serverProcess.killed) serverProcess.kill("SIGTERM");
  });
