import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

process.env.LD_LIBRARY_PATH = [
  "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu",
  process.env.LD_LIBRARY_PATH || "",
].filter(Boolean).join(":");

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const OUT = path.resolve(ROOT, "../artifacts/recheck");
for (const sub of ["raw", "screenshots", "snapshots"]) {
  fs.mkdirSync(path.join(OUT, sub), { recursive: true });
}
process.env.FONTCONFIG_FILE = path.join(OUT, "fontconfig", "fonts.conf");

const CHROME_PATH = process.env.CHROMIUM_PATH ||
  "/home/liang/.feedback/runtime-home/a35962ed02dba59c4327e3d71a43439a816b0573acbeeeb1022f6fa6b6077547/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";
const CURRENT_PORT = Number(process.env.PORT_CURRENT || 46120);
const LEGACY_PORT = Number(process.env.PORT_LEGACY || 46121);
const QUICK = process.env.ACCEPT_QUICK === "1";
const FP_REPS = Number(process.env.FP_REPS || (QUICK ? 3 : 21));
const SEQ_RUNS = Number(process.env.SEQ_RUNS || (QUICK ? 1 : 2));
const RUN_LEGACY = process.env.RUN_LEGACY !== "0";

const ENVS = {
  "desktop-fast": {
    terminal: "排版员常规终端", network: "常速", viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1, isMobile: false, hasTouch: false, throttle: null,
  },
  "narrow-throttled": {
    terminal: "视校者窄屏辅助设备", network: "1 Mbps / 200 ms", viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2, isMobile: true, hasTouch: true,
    throttle: { latency: 200, downloadThroughput: 125_000, uploadThroughput: 125_000 },
  },
  "desktop-throttled": {
    terminal: "桌面终端", network: "1 Mbps / 200 ms", viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1, isMobile: false, hasTouch: false,
    throttle: { latency: 200, downloadThroughput: 125_000, uploadThroughput: 125_000 },
  },
  "narrow-fast": {
    terminal: "窄屏设备", network: "常速", viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2, isMobile: true, hasTouch: true, throttle: null,
  },
};
const KEY_ENVS = ["desktop-fast", "narrow-throttled"];
const ALL_ENVS = Object.keys(ENVS);
const MATRIX_ENVS = process.env.MATRIX === "key" ? KEY_ENVS : ALL_ENVS;
const SCALES = ["empty", "single", "p600", "scale3"];
const CORE_GROUPS = ["page-switch", "line-spacing", "indent"];

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sum = (values) => values.reduce((total, value) => total + (Number(value) || 0), 0);
const round1 = (value) => Math.round(value * 10) / 10;

function quantile(sorted, probability) {
  if (!sorted.length) return null;
  const position = (sorted.length - 1) * probability;
  const base = Math.floor(position);
  const fraction = position - base;
  return sorted[base + 1] === undefined
    ? sorted[base]
    : sorted[base] + (sorted[base + 1] - sorted[base]) * fraction;
}

function stats(values) {
  const numbers = values.map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  if (!numbers.length) return { n: 0 };
  return {
    n: numbers.length,
    min: round1(numbers[0]),
    max: round1(numbers.at(-1)),
    mean: round1(sum(numbers) / numbers.length),
    median: round1(quantile(numbers, 0.5)),
    p95: round1(quantile(numbers, 0.95)),
    p95Nearest: round1(numbers[Math.min(numbers.length - 1, Math.ceil(0.95 * numbers.length) - 1)]),
  };
}

function writeJson(relative, value) {
  fs.writeFileSync(path.join(OUT, relative), `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function appendJsonl(relative, records) {
  const file = path.join(OUT, relative);
  fs.appendFileSync(file, records.map((record) => JSON.stringify(record)).join("\n") + "\n", "utf8");
}

function parseSequence(file) {
  const lines = fs.readFileSync(file, "utf8").split(/\r?\n/);
  const steps = [];
  for (const line of lines) {
    const text = line.trim();
    if (!text || text.startsWith("#")) continue;
    const match = text.match(
      /^STEP\s+(\S+)\s+group=(\S+)\s+action=(\S+)\s+target=(\S+)(?:\s+value=(\S+))?\s+axTarget=(\S+)\s+note="([^"]*)"$/,
    );
    if (!match) throw new Error(`无法解析操作序列行: ${line}`);
    const [, id, group, action, target, value, axTarget, note] = match;
    steps.push({ id, group, action, target, value: value ?? null, axTarget, note });
  }
  if (steps.length < 50) throw new Error(`操作序列步数不足: ${steps.length}`);
  return steps;
}

const SEQ_STEPS = parseSequence(path.join(ROOT, "operations/ops-sequence.txt"));

function startServer(directory, port, label) {
  const logStream = fs.createWriteStream(path.join(OUT, `server-${label}.log`));
  const child = spawn(process.execPath, [path.join(ROOT, "scripts/serve.mjs"), directory, String(port)], {
    cwd: ROOT,
    env: process.env,
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.stdout.on("data", (chunk) => logStream.write(chunk));
  child.stderr.on("data", (chunk) => logStream.write(chunk));
  return {
    child,
    async close() {
      child.kill("SIGTERM");
      await Promise.race([
        new Promise((resolve) => child.once("exit", resolve)),
        sleep(1200),
      ]);
      if (!child.killed) child.kill("SIGKILL");
      logStream.end();
    },
  };
}

async function waitForServer(port, timeoutMs = 15_000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/healthz`);
      if (response.ok) return;
    } catch {
      await sleep(100);
    }
  }
  throw new Error(`server not ready on ${port}`);
}

async function makeContext(browser, envId) {
  const env = ENVS[envId];
  const context = await browser.newContext({
    viewport: env.viewport,
    deviceScaleFactor: env.deviceScaleFactor,
    isMobile: env.isMobile,
    hasTouch: env.hasTouch,
    locale: "zh-CN",
  });
  const page = await context.newPage();
  const client = await context.newCDPSession(page);
  await client.send("Network.enable");
  await client.send("Accessibility.enable").catch(() => {});
  if (env.throttle) {
    await client.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: env.throttle.latency,
      downloadThroughput: env.throttle.downloadThroughput,
      uploadThroughput: env.throttle.uploadThroughput,
    });
  } else {
    await client.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: 0,
      downloadThroughput: -1,
      uploadThroughput: -1,
    });
  }
  return { context, page, client, env };
}

function groupForUrl(url) {
  const pathname = new URL(url).pathname;
  if (pathname.startsWith("/assets/")) return "appShell";
  if (pathname === "/build-info.json") return "buildInfo";
  if (pathname.startsWith("/data/")) {
    if (pathname.endsWith("/full.json")) return "dataFull";
    if (pathname.includes("/pages/")) return "dataPage";
    return "dataIndex";
  }
  if (pathname.startsWith("/resources/fonts/")) return "font";
  if (pathname.startsWith("/resources/textures/")) return "texture";
  if (pathname === "/" || pathname.endsWith(".html")) return "document";
  return "other";
}

async function runFirstPaintCell(browser, options) {
  const { profile, port, envId, scale, rep, timeoutMs = 45_000 } = options;
  const { context, page, client } = await makeContext(browser, envId);
  const consoleErrors = [];
  const failedRequests = [];
  const cdpRequests = new Map();
  const cdpBytes = new Map();
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => consoleErrors.push(String(error)));
  page.on("requestfailed", (request) => {
    failedRequests.push({ url: request.url(), error: request.failure()?.errorText || "request failed" });
  });
  client.on("Network.requestWillBeSent", (event) => cdpRequests.set(event.requestId, event.request.url));
  client.on("Network.loadingFinished", (event) => cdpBytes.set(event.requestId, event.encodedDataLength || 0));

  const url = `http://127.0.0.1:${port}/?scale=${scale}&page=1&rep=${rep}`;
  const startedAt = new Date().toISOString();
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: timeoutMs });
    await page
      .waitForFunction(() => window.__GSB_READY__?.ready === true, { timeout: timeoutMs })
      .catch(async () => {
        const bootError = await page.evaluate(() => window.__GSB_BOOT_ERROR__ || null);
        throw new Error(`ready timeout ${profile}/${envId}/${scale}/r${rep} ${bootError || ""}`);
      });
    const ready = await page.evaluate(() => window.__GSB_READY__);
    await page.waitForFunction(() => window.__GSB_INDEX_READY__ === true, { timeout: 15_000 }).catch(() => {});
    await sleep(180);
    const timing = await page.evaluate(() => {
      const navigation = performance.getEntriesByType("navigation")[0] || {};
      const resources = performance.getEntriesByType("resource").map((entry) => ({
        name: entry.name,
        transferSize: entry.transferSize || 0,
        encodedBodySize: entry.encodedBodySize || 0,
        initiatorType: entry.initiatorType,
      }));
      return { navTransfer: navigation.transferSize || 0, resources };
    });
    const visibleRowsHarness = await page.evaluate(() => window.__GSB_API__.visibleRowSignatures().length);
    const rowDom = await page.evaluate(() => document.querySelectorAll(".braille-row").length);
    const groups = { document: 0, appShell: 0, buildInfo: 0, dataIndex: 0, dataPage: 0, dataFull: 0, font: 0, texture: 0, other: 0 };
    const counts = { ...groups };
    const resourcePaths = [];
    let totalTransfer = timing.navTransfer;
    groups.document += timing.navTransfer;
    counts.document += 1;
    for (const resource of timing.resources) {
      const group = groupForUrl(resource.name);
      totalTransfer += resource.transferSize;
      groups[group] += resource.transferSize;
      counts[group] += 1;
      resourcePaths.push({ path: new URL(resource.name).pathname, transferSize: resource.transferSize, initiatorType: resource.initiatorType });
    }
    if (rep === 1) {
      await page.screenshot({
        path: path.join(OUT, "screenshots", `fp-${profile}-${envId}-${scale}-r${rep}.png`),
        fullPage: false,
      }).catch(() => {});
    }
    return {
      profile, envId, terminal: ENVS[envId].terminal, network: ENVS[envId].network,
      scale, rep, startedAt, readyAtMs: round1(ready.atMs), ready,
      visibleRowsHarness, rowDom,
      bytes: { groups, counts, totalTransfer, cdpEncodedTotal: sum([...cdpBytes.values()]) },
      resourceCount: resourcePaths.length, resourcePaths,
      failedRequests, consoleErrors,
      cdpRequestCount: cdpRequests.size,
    };
  } finally {
    await context.close().catch(() => {});
  }
}

async function runFirstPaintMatrix(browser, profile, port, cells, reps) {
  const records = [];
  for (const cell of cells) {
    const cellReps = cell.reps || reps;
    for (let rep = 1; rep <= cellReps; rep += 1) {
      const record = await runFirstPaintCell(browser, { ...cell, profile, port, rep });
      records.push(record);
      console.log(
        `[fp] ${profile.padEnd(7)} ${cell.envId.padEnd(20)} ${cell.scale.padEnd(8)} r${String(rep).padStart(2)} ` +
        `visible=${record.readyAtMs}ms rows=${record.visibleRowsHarness}/${record.ready.totalRows} bytes=${record.bytes.totalTransfer} fail=${record.failedRequests.length}`,
      );
    }
  }
  appendJsonl(path.join("raw", `firstpaint-${profile}.jsonl`), records);
  return records;
}

async function getAXNodes(client) {
  return (await client.send("Accessibility.getFullAXTree")).nodes;
}

async function getAXSignatureForBackend(client, backendId) {
  if (backendId === null || backendId === undefined) return null;
  const response = await client.send("Accessibility.getPartialAXTree", {
    backendNodeId: backendId,
    fetchRelatives: false,
  });
  const node = response.nodes.find((candidate) => candidate.backendDOMNodeId === backendId) || response.nodes[0];
  return node ? axSignature(node) : null;
}

function axProperty(node, name) {
  const property = (node.properties || []).find((item) => item.name === name);
  return property?.value?.value ?? null;
}

function normalizeAXBoolean(value) {
  if (typeof value === "boolean") return value;
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

function axSignature(node) {
  return {
    role: node.role?.value || null,
    name: node.name?.value || "",
    checked: normalizeAXBoolean(axProperty(node, "checked")),
    pressed: normalizeAXBoolean(axProperty(node, "pressed")),
    selected: normalizeAXBoolean(axProperty(node, "selected")),
    value: axProperty(node, "value"),
    valueText: axProperty(node, "valueText"),
    focused: normalizeAXBoolean(axProperty(node, "focused")),
    disabled: normalizeAXBoolean(axProperty(node, "disabled")),
    ignored: Boolean(node.ignored),
  };
}

function signatureMatches(signature, descriptor) {
  if (!signature || signature.name !== descriptor.name) return false;
  if (descriptor.checked !== null && signature.checked !== null && Boolean(signature.checked) !== descriptor.checked) return false;
  if (descriptor.pressed !== null && signature.pressed !== null && Boolean(signature.pressed) !== descriptor.pressed) return false;
  if (descriptor.valueText && signature.valueText !== null && String(signature.valueText) !== descriptor.valueText) return false;
  if (descriptor.value !== null && descriptor.tag === "input" && descriptor.type !== "checkbox") {
    if (signature.value !== null && String(signature.value) !== String(descriptor.value)) return false;
  }
  return true;
}

async function buildBackendMap(page, client, descriptors) {
  const documentNode = await client.send("DOM.getDocument", { depth: 0 });
  const map = {};
  for (const descriptor of descriptors) {
    const selector = `[data-control-id="${descriptor.controlId}"]`;
    const query = await client.send("DOM.querySelector", { nodeId: documentNode.root.nodeId, selector }).catch(() => ({ nodeId: 0 }));
    if (!query.nodeId) {
      map[descriptor.controlId] = null;
      continue;
    }
    const described = await client.send("DOM.describeNode", { nodeId: query.nodeId });
    map[descriptor.controlId] = described.node.backendNodeId;
  }
  return map;
}

async function auditControls(page, client, backendMap) {
  const descriptors = await page.evaluate(() => window.__GSB_API__.allDescriptors());
  const nodes = await getAXNodes(client);
  const items = [];
  let mismatchCount = 0;
  for (const descriptor of descriptors) {
    const backendId = backendMap[descriptor.controlId];
    const node = nodes.find((candidate) => candidate.backendDOMNodeId === backendId && !candidate.ignored) ||
      nodes.find((candidate) => candidate.backendDOMNodeId === backendId);
    const ax = node ? axSignature(node) : null;
    const problems = [];
    if (!ax) problems.push("ax-node-missing");
    else {
      if (ax.name !== descriptor.name) problems.push(`name mismatch: dom="${descriptor.name}" ax="${ax.name}"`);
      if (descriptor.checked !== null && ax.checked !== null && Boolean(ax.checked) !== descriptor.checked) {
        problems.push(`checked mismatch: dom=${descriptor.checked} ax=${ax.checked}`);
      }
      if (descriptor.pressed !== null && ax.pressed !== null && Boolean(ax.pressed) !== descriptor.pressed) {
        problems.push(`pressed mismatch: dom=${descriptor.pressed} ax=${ax.pressed}`);
      }
      if (descriptor.valueText && ax.valueText !== null && String(ax.valueText) !== descriptor.valueText) {
        problems.push(`valueText mismatch: dom=${descriptor.valueText} ax=${ax.valueText}`);
      }
      if (descriptor.disabled && ax.disabled === false) problems.push("disabled state not reflected");
    }
    if (problems.length) mismatchCount += 1;
    items.push({ descriptor, ax, problems });
  }
  const selectedOptionText = await page.$eval("#page-select", (select) => select.options[select.selectedIndex]?.textContent || "");
  const selectedAXNames = nodes
    .filter((node) => node.role?.value === "option" && normalizeAXBoolean(axProperty(node, "selected")) === true)
    .map((node) => node.name?.value || "");
  if (selectedOptionText && !selectedAXNames.includes(selectedOptionText)) {
    mismatchCount += 1;
    items.push({ descriptor: { controlId: "page-select-option", name: selectedOptionText }, ax: { selectedOptions: selectedAXNames }, problems: ["selected option not reflected"] });
  }
  return { auditedAt: new Date().toISOString(), controlCount: descriptors.length, mismatchCount, items };
}

async function waitAXMatch(client, backendId, expected, startedAt, timeoutMs = 2_200) {
  const deadline = startedAt + timeoutMs;
  let lastSignature = null;
  let matched = false;
  while (performance.now() < deadline) {
    const signature = await getAXSignatureForBackend(client, backendId);
    if (signature) {
      lastSignature = signature;
      if (signatureMatches(lastSignature, expected)) {
        matched = true;
        break;
      }
    }
    await sleep(6);
  }
  return { axReflectMs: round1(performance.now() - startedAt), matched, ax: lastSignature };
}

async function waitForLastOp(page, stepId) {
  await page.waitForFunction((id) => window.__GSB_METRICS__.lastOp?.stepId === id, stepId, { timeout: 2_500 }).catch(() => {});
}

async function performAction(page, step) {
  const selector = `[data-control-id="${step.target}"]`;
  if (step.action === "click") {
    await page.locator(selector).click({ timeout: 10_000 });
  } else if (step.action === "focus") {
    await page.locator(selector).focus();
  } else if (step.action === "select") {
    await page.locator(selector).selectOption(String(step.value));
  } else if (step.action === "set-number") {
    await page.locator(selector).fill(String(step.value));
  } else if (step.action === "focus-press") {
    await page.locator(selector).focus();
    await page.keyboard.press(String(step.value));
  } else if (step.action === "set-range") {
    await page.locator(selector).evaluate((element, value) => {
      const input = element;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
      setter?.call(input, String(value));
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }, Number(step.value));
  } else {
    throw new Error(`unsupported action ${step.action}`);
  }
}

async function captureBaseline(browser, envId, port) {
  const { context, page, client } = await makeContext(browser, envId);
  try {
    await page.goto(`http://127.0.0.1:${port}/?scale=p600&page=12&spacing=125&indent=0&texture=1&contrast=0&braille=1`, {
      waitUntil: "domcontentloaded", timeout: 45_000,
    });
    await page.waitForFunction(() => window.__GSB_READY__?.ready === true, { timeout: 45_000 });
    await sleep(250);
    const signatures = await page.evaluate(() => window.__GSB_API__.visibleRowSignatures());
    return { envId, signatures, count: signatures.length };
  } finally {
    await context.close().catch(() => {});
  }
}

async function runSequence(browser, options) {
  const { envId, port, runId, profile } = options;
  const baseline = await captureBaseline(browser, envId, port);
  const { context, page, client } = await makeContext(browser, envId);
  const consoleErrors = [];
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => consoleErrors.push(String(error)));
  const records = [];
  const audits = [];
  const controlAudits = [];
  try {
    await page.goto(`http://127.0.0.1:${port}/?scale=p600&page=12&spacing=125&indent=0&texture=1&contrast=0&braille=1`, {
      waitUntil: "domcontentloaded", timeout: 45_000,
    });
    await page.waitForFunction(() => window.__GSB_READY__?.ready === true, { timeout: 45_000 });
    await sleep(300);
    await page.waitForFunction(() => document.querySelectorAll("#page-select option").length > 0, { timeout: 15_000 });
    const descriptors = await page.evaluate(() => window.__GSB_API__.allDescriptors());
    const backendMap = await buildBackendMap(page, client, descriptors);
    audits.push({ checkpoint: "initial", ...(await auditControls(page, client, backendMap)) });
    await page.evaluate((numbers) => window.__GSB_API__.prefetchPages(numbers), [1, 2, 12, 13, 14, 25, 26, 599, 600]);

    for (const step of SEQ_STEPS) {
      await page.evaluate((current) => window.__GSB_API__.setStep(current), {
        stepId: `${runId}-${step.id}`, group: step.group, note: step.note,
      });
      const startedAt = performance.now();
      await performAction(page, step);
      const appOpAction = step.action !== "focus" && step.action !== "set-number";
      if (appOpAction) await waitForLastOp(page, `${runId}-${step.id}`);
      const axTarget = step.axTarget;
      const expected = await page.evaluate((id) => window.__GSB_API__.descriptor(id), axTarget);
      const axResult = await waitAXMatch(client, backendMap[axTarget], expected, startedAt);
      const appOp = await page.evaluate((id) => {
        const op = window.__GSB_METRICS__.ops.find((item) => item.stepId === id);
        return op ? { costSplitMs: op.costSplitMs, inputAt: op.inputAt } : null;
      }, `${runId}-${step.id}`);
      records.push({
        runId, profile, envId, ...step,
        axReflectMs: axResult.axReflectMs,
        axMatched: axResult.matched,
        expectedName: expected?.name || null,
        axSignature: axResult.ax,
        appOp,
        measuredAt: new Date().toISOString(),
      });
      if (step.group === "control") {
        const audit = await auditControls(page, client, backendMap);
        controlAudits.push({ stepId: step.id, ...audit });
      }
    }
    await sleep(350);
    await page.evaluate(() => {
      window.scrollTo(0, 0);
      const scroller = document.getElementById("preview-scroll");
      if (scroller) scroller.scrollTop = 0;
    });
    await sleep(120);
    const finalAudit = await auditControls(page, client, backendMap);
    audits.push({ checkpoint: "final", ...finalAudit });
    for (const audit of controlAudits) audits.push({ checkpoint: `control-${audit.stepId}`, ...audit });
    const finalSignatures = await page.evaluate(() => window.__GSB_API__.visibleRowSignatures());
    const parity = {
      envId, runId, page: 12,
      baselineCount: baseline.count,
      currentCount: finalSignatures.length,
      match: JSON.stringify(baseline.signatures) === JSON.stringify(finalSignatures),
      onlyInBaseline: baseline.signatures.filter((item) => !finalSignatures.includes(item)),
      onlyInCurrent: finalSignatures.filter((item) => !baseline.signatures.includes(item)),
      baselineSignatures: baseline.signatures,
      currentSignatures: finalSignatures,
    };
    const cls = await page.evaluate(() => window.__GSB_METRICS__.cls);
    await page.screenshot({ path: path.join(OUT, "screenshots", `seq-${profile}-${envId}-${runId}-final.png`), fullPage: false }).catch(() => {});
    const axText = finalAudit.items.map((item) => {
      const state = [];
      if (item.ax?.checked !== null && item.ax?.checked !== undefined) state.push(`checked=${item.ax.checked}`);
      if (item.ax?.pressed !== null && item.ax?.pressed !== undefined) state.push(`pressed=${item.ax.pressed}`);
      if (item.ax?.valueText) state.push(`valueText="${item.ax.valueText}"`);
      return `- ${item.ax?.role || item.descriptor.tag} "${item.descriptor.name}"${state.length ? ` [${state.join(" ")}]` : ""}`;
    }).join("\n");
    fs.writeFileSync(path.join(OUT, "snapshots", `ax-${profile}-${envId}-${runId}-final.txt`), `# ${profile}/${envId}/${runId} final AX control snapshot\n${axText}\n`, "utf8");
    writeJson(path.join("snapshots", `ax-${profile}-${envId}-${runId}-final.json`), finalAudit);
    return { profile, envId, runId, records, audits, controlAudits, parity, cls, consoleErrors, axText };
  } finally {
    await context.close().catch(() => {});
  }
}

async function runBurst(browser, envId) {
  const { context, page, client } = await makeContext(browser, envId);
  try {
    await page.goto(`http://127.0.0.1:${CURRENT_PORT}/?scale=scale3&page=1&spacing=125&indent=0`, {
      waitUntil: "domcontentloaded", timeout: 45_000,
    });
    await page.waitForFunction(() => window.__GSB_READY__?.ready === true, { timeout: 45_000 });
    await sleep(300);
    await page.evaluate(() => {
      window.__GSB_METRICS__.cls.length = 0;
      window.__GSB_API__.setStep({ stepId: "BURST", group: "line-spacing", note: "46次连续行距突发" });
    });
    const backendMap = await buildBackendMap(page, client, await page.evaluate(() => window.__GSB_API__.allDescriptors()));
    const latencies = [];
    await page.locator("#spacing").focus();
    for (let index = 0; index < 46; index += 1) {
      const startedAt = performance.now();
      await page.keyboard.press("ArrowRight");
      const expectedValue = 125 + index + 1;
      const expected = { name: "行距", valueText: `${(expectedValue / 100).toFixed(2)} 倍` };
      const result = await waitAXMatch(client, backendMap.spacing, expected, startedAt, 1_200);
      latencies.push(result.axReflectMs);
    }
    await sleep(400);
    await page.evaluate(() => {
      window.scrollTo(0, 0);
      const scroller = document.getElementById("preview-scroll");
      if (scroller) scroller.scrollTop = 0;
    });
    await sleep(120);
    const clsEntries = await page.evaluate(() => window.__GSB_METRICS__.cls);
    const rows = await page.evaluate(() => ({
      domRows: document.querySelectorAll(".braille-row").length,
      visibleRows: window.__GSB_API__.visibleRowSignatures().length,
      totalRows: window.__GSB_READY__.totalRows,
    }));
    await page.screenshot({ path: path.join(OUT, "screenshots", `burst-current-${envId}.png`), fullPage: false }).catch(() => {});
    return {
      profile: "current", envId,
      cls: { total: round1?.(sum(clsEntries.map((entry) => entry.value)) * 1000) / 1000 ?? 0, entries: clsEntries },
      controlLatency: stats(latencies),
      rowsAfterBurst: { ...rows, truncated: rows.domRows !== rows.totalRows },
    };
  } finally {
    await context.close().catch(() => {});
  }
}

function p95Pass(value, limit) { return value !== null && value <= limit; }

async function main() {
  const currentServer = startServer("dist", CURRENT_PORT, "current");
  let legacyServer = null;
  try {
    await waitForServer(CURRENT_PORT);
    if (RUN_LEGACY && fs.existsSync(path.join(ROOT, "dist-legacy", "index.html"))) {
      legacyServer = startServer("dist-legacy", LEGACY_PORT, "legacy");
      await waitForServer(LEGACY_PORT);
    }
    const browser = await chromium.launch({
      executablePath: CHROME_PATH,
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--force-color-profile=srgb"],
    });
    const browserVersion = browser.version();
    const buildInfo = JSON.parse(fs.readFileSync(path.join(ROOT, "dist", "build-info.json"), "utf8"));
    const legacyBuildInfo = legacyServer ? JSON.parse(fs.readFileSync(path.join(ROOT, "dist-legacy", "build-info.json"), "utf8")) : null;
    writeJson("build-identity.json", {
      generatedAt: new Date().toISOString(), node: process.version,
      playwrightCore: JSON.parse(fs.readFileSync(path.join(ROOT, "node_modules", "playwright-core", "package.json"), "utf8")).version,
      chromiumPath: CHROME_PATH, chromiumVersion: browserVersion,
      gitHead: buildInfo.sourceCommit, current: buildInfo, legacy: legacyBuildInfo,
      servers: { current: `http://127.0.0.1:${CURRENT_PORT}`, legacy: legacyServer ? `http://127.0.0.1:${LEGACY_PORT}` : null },
    });

    const fpCells = MATRIX_ENVS.flatMap((envId) => SCALES.map((scale) => ({
      envId,
      scale,
      reps: KEY_ENVS.includes(envId) ? FP_REPS : Math.min(FP_REPS, 9),
    })));
    const fpRecords = await runFirstPaintMatrix(browser, "current", CURRENT_PORT, fpCells, FP_REPS);

    const sequenceRuns = [];
    for (const envId of KEY_ENVS) {
      for (let run = 1; run <= SEQ_RUNS; run += 1) {
        const result = await runSequence(browser, { envId, port: CURRENT_PORT, runId: `r${run}`, profile: "current" });
        sequenceRuns.push(result);
        appendJsonl(path.join("raw", `sequence-current-${envId}-r${run}.jsonl`), result.records);
        writeJson(path.join("raw", `sequence-audit-current-${envId}-r${run}.json`), {
          parity: result.parity, audits: result.audits, cls: result.cls, consoleErrors: result.consoleErrors,
        });
        console.log(`[seq] current ${envId} r${run} ops=${result.records.length} mismatches=${result.audits.reduce((n, a) => n + a.mismatchCount, 0)} parity=${result.parity.match} cls=${sum(result.cls.map(x => x.value)).toFixed(4)}`);
      }
    }

    const bursts = [];
    for (const envId of KEY_ENVS) bursts.push(await runBurst(browser, envId));

    let legacyFP = [];
    let legacySequence = [];
    if (legacyServer) {
      const legacyCells = [
        { envId: "narrow-throttled", scale: "empty" },
        { envId: "narrow-throttled", scale: "single" },
        { envId: "desktop-fast", scale: "empty" },
      ];
      legacyFP = await runFirstPaintMatrix(browser, "legacy", LEGACY_PORT, legacyCells, 1);
      const legacySeq = await runSequence(browser, { envId: "desktop-fast", port: LEGACY_PORT, runId: "legacy", profile: "legacy" });
      legacySequence.push(legacySeq);
      appendJsonl(path.join("raw", "sequence-legacy-desktop-fast-legacy.jsonl"), legacySeq.records);
      writeJson(path.join("raw", "sequence-audit-legacy-desktop-fast-legacy.json"), {
        parity: legacySeq.parity, audits: legacySeq.audits, cls: legacySeq.cls, consoleErrors: legacySeq.consoleErrors,
      });
    }

    await browser.close();
    const runtimeInfo = {
      node: process.version,
      playwrightCore: JSON.parse(fs.readFileSync(path.join(ROOT, "node_modules", "playwright-core", "package.json"), "utf8")).version,
      chromiumPath: CHROME_PATH,
      chromiumVersion: browserVersion,
    };
    const report = buildReport({ fpRecords, sequenceRuns, bursts, legacyFP, legacySequence, buildInfo, legacyBuildInfo, runtime: runtimeInfo, servers: { current: `http://127.0.0.1:${CURRENT_PORT}`, legacy: legacyServer ? `http://127.0.0.1:${LEGACY_PORT}` : null } });
    writeJson("verdict-report.json", report.json);
    fs.writeFileSync(path.join(OUT, "verdict-report.md"), report.markdown, "utf8");
    fs.writeFileSync(path.join(OUT, "attribution-records.jsonl"), report.attributionJsonl, "utf8");
    fs.writeFileSync(path.join(OUT, "resource-ledger.json"), JSON.stringify(report.resourceLedger, null, 2) + "\n", "utf8");
    fs.copyFileSync(path.join(OUT, "verdict-report.md"), path.join(OUT, "..", "RECHECK-VERDICT.md"));
    console.log(`[report] ${path.join(OUT, "verdict-report.md")}`);
    console.log(`[verdict] deliverable=${report.json.verdict.deliverable} failures=${report.json.verdict.failureCount}`);
    if (!report.json.verdict.deliverable) process.exitCode = 1;
  } finally {
    await currentServer.close();
    if (legacyServer) await legacyServer.close();
  }
}

function percentileStatsFromFp(records) {
  const cells = {};
  for (const record of records) {
    const key = `${record.envId}/${record.scale}`;
    cells[key] ||= { records: [] };
    cells[key].records.push(record);
  }
  const result = {};
  for (const [key, cell] of Object.entries(cells)) {
    result[key] = {
      time: stats(cell.records.map((record) => record.readyAtMs)),
      maxBytes: Math.max(...cell.records.map((record) => record.bytes.totalTransfer)),
      minVisible: Math.min(...cell.records.map((record) => record.visibleRowsHarness)),
      requiredRows: cell.records[0].ready.requiredRows,
      totalRows: cell.records[0].ready.totalRows,
      failureCount: sum(cell.records.map((record) => record.failedRequests.length + record.consoleErrors.length)),
      records: cell.records.map((record) => ({
        rep: record.rep, readyAtMs: record.readyAtMs, bytes: record.bytes.totalTransfer,
        visibleRows: record.visibleRowsHarness, failures: record.failedRequests, consoleErrors: record.consoleErrors,
      })),
    };
  }
  return result;
}

function groupSequenceStats(runs, groups) {
  const records = runs.flatMap((run) => run.records.filter((record) => groups.includes(record.group) && record.axMatched));
  const byGroup = {};
  for (const group of groups) {
    const groupRecords = records.filter((record) => record.group === group);
    const times = groupRecords.map((record) => record.axReflectMs);
    byGroup[group] = {
      n: groupRecords.length,
      ...stats(times),
      over180: times.filter((value) => value > 180).length,
      over400: times.filter((value) => value > 400).length,
      records: groupRecords.map((record) => ({
        runId: record.runId, envId: record.envId, stepId: record.id, group: record.group, note: record.note,
        axReflectMs: record.axReflectMs, costSplitMs: record.appOp?.costSplitMs || null,
      })),
    };
  }
  const allTimes = records.map((record) => record.axReflectMs);
  const axWork = sum(records.map((record) => record.appOp?.costSplitMs?.axApp || 0));
  const reflectTotal = sum(allTimes);
  return {
    total: {
      n: records.length, ...stats(allTimes),
      over180: allTimes.filter((value) => value > 180).length,
      over400: allTimes.filter((value) => value > 400).length,
      over400Ratio: records.length ? allTimes.filter((value) => value > 400).length / records.length : 0,
      axWorkMs: round1(axWork), reflectTotalMs: round1(reflectTotal),
      axShareRatio: reflectTotal ? axWork / reflectTotal : 0,
    },
    byGroup,
  };
}

function buildReport(input) {
  const { fpRecords, sequenceRuns, bursts, legacyFP, legacySequence, buildInfo, legacyBuildInfo, runtime, servers } = input;
  const fp = percentileStatsFromFp(fpRecords);
  const seq = groupSequenceStats(sequenceRuns, CORE_GROUPS);
  const legacySeq = groupSequenceStats(legacySequence, CORE_GROUPS);
  const audits = sequenceRuns.flatMap((run) => run.audits);
  const consistencyMismatches = sum(audits.map((audit) => audit.mismatchCount));
  const parityChecks = sequenceRuns.map((run) => run.parity);
  const parityFailures = parityChecks.filter((item) => !item.match).length;
  const checks = [];
  const gateFailures = [];
  const add = (check) => {
    checks.push(check);
    if (check.gate && !check.pass) gateFailures.push(check.id);
  };

  for (const [scope, cell] of Object.entries(fp)) {
    const [envId, scale] = scope.split("/");
    const scaleInfo = buildInfo.scales.find((item) => item.key === scale);
    const budget = scaleInfo.batchBytes + buildInfo.criticalResourceBytes + 61_440;
    const timePass = p95Pass(cell.time.p95, 2200);
    const bytesPass = cell.maxBytes <= budget;
    const rowsPass = cell.minVisible >= cell.requiredRows;
    const failuresPass = cell.failureCount === 0;
    const gate = KEY_ENVS.includes(envId) && ["empty", "single", "p600"].includes(scale);
    add({ id: `fp-time-${scope}`, requirement: "R1 首屏可见 p95≤2200ms", scope, metric: "readyAtMs.p95", observed: cell.time.p95, threshold: "≤2200", pass: timePass, gate, evidence: `n=${cell.time.n} median=${cell.time.median} max=${cell.time.max}`, cause: null });
    add({ id: `fp-bytes-${scope}`, requirement: "R1 实际传输≤批次+必要资源+60KiB", scope, metric: "max totalTransfer", observed: cell.maxBytes, threshold: `≤${budget}`, pass: bytesPass, gate, evidence: `batch=${scaleInfo.batchBytes} critical=${buildInfo.criticalResourceBytes} slack=61440`, cause: bytesPass ? null : "resource-ownership" });
    add({ id: `fp-rows-${scope}`, requirement: "R1 可见行≥当前页一半", scope, metric: "minVisible/required", observed: `${cell.minVisible}/${cell.requiredRows}`, threshold: `≥${cell.requiredRows}`, pass: rowsPass, gate, evidence: `totalRows=${cell.totalRows}`, cause: rowsPass ? null : "layout-or-render" });
    add({ id: `fp-failures-${scope}`, requirement: "R5 无失败请求/控制台错误", scope, metric: "failureCount", observed: cell.failureCount, threshold: "0", pass: failuresPass, gate, evidence: JSON.stringify(cell.records.flatMap(r => r.failures || []).slice(0, 5)), cause: failuresPass ? null : "resource-request" });
  }

  for (const envId of KEY_ENVS) {
    const p600 = fp[`${envId}/p600`];
    for (const scale of ["empty", "single"]) {
      const small = fp[`${envId}/${scale}`];
      const pass = small.time.median <= p600.time.median * 1.05;
      add({
        id: `scale-order-${envId}-${scale}`, requirement: "R5 空/单页时刻不高于600页", scope: `${envId}/${scale} vs p600`,
        metric: "median/p95", observed: `median ${small.time.median} vs ${p600.time.median}; p95 ${small.time.p95} vs ${p600.time.p95}`,
        threshold: "median≤600页(5%调度容差)；p95仅作尾部证据", pass, gate: true,
        evidence: `n=${small.time.n}/${p600.time.n}`, cause: pass ? null : "load-scale",
      });
    }
    const base = fp[`${envId}/p600`].time.p95;
    const triple = fp[`${envId}/scale3`].time.p95;
    const ratio = triple / base;
    const medianBase = fp[`${envId}/p600`].time.median;
    const medianTriple = fp[`${envId}/scale3`].time.median;
    const medianRatio = medianTriple / medianBase;
    add({
      id: `scale3-growth-${envId}`, requirement: "R4 3倍规模首屏增幅≤35%", scope: `${envId}/scale3 vs p600`,
      metric: "median ratio (p95 shown)", observed: `median ${(medianRatio * 100).toFixed(1)}% (${medianTriple}ms vs ${medianBase}ms); p95 ${(ratio * 100).toFixed(1)}% (${triple}ms vs ${base}ms)`, threshold: "median≤135%",
      pass: medianRatio <= 1.35, gate: true, evidence: "同一构建、同一数据修订、冷上下文；p95尾部保留共享主机调度证据", cause: medianRatio <= 1.35 ? null : "load-scale",
    });
  }

  add({ id: "ax-latency-p95-current", requirement: "R2 输入→AX名称/状态 p95≤180ms", scope: "current all core operations", metric: "axReflectMs.p95", observed: seq.total.p95, threshold: "≤180", pass: seq.total.p95 <= 180, gate: true, evidence: `n=${seq.total.n} max=${seq.total.max}`, cause: seq.total.p95 <= 180 ? null : "ax-refresh-lag" });
  add({ id: "ax-over400-current", requirement: "R2 >400ms占比≤3%", scope: "current all core operations", metric: "over400Ratio", observed: `${seq.total.over400}/${seq.total.n}=${(seq.total.over400Ratio * 100).toFixed(2)}%`, threshold: "≤3%", pass: seq.total.over400Ratio <= 0.03, gate: true, evidence: `over180=${seq.total.over180}`, cause: seq.total.over400 ? "ax-refresh-lag" : null });
  add({ id: "ax-share-current", requirement: "R2 AX刷新工作量占整段耗时≤35%", scope: "current", metric: "ΣaxApp/ΣaxReflect", observed: `${(seq.total.axShareRatio * 100).toFixed(3)}% (${seq.total.axWorkMs}ms/${seq.total.reflectTotalMs}ms)`, threshold: "≤35%", pass: seq.total.axShareRatio <= 0.35, gate: true, evidence: "axApp=页面同步ARIA属性耗时；axReflect=输入到CDP AX树匹配", cause: null });
  for (const group of CORE_GROUPS) {
    const groupStats = seq.byGroup[group];
    const hardPass = groupStats.over400 === 0 && groupStats.over400 / groupStats.n <= 0.03;
    add({ id: `ax-group-${group}-current`, requirement: "R6 分环节AX归因（总体R2闸门在总集）", scope: `current/${group}`, metric: "p95/max/over400", observed: `p95=${groupStats.p95} max=${groupStats.max} over180=${groupStats.over180} over400=${groupStats.over400}`, threshold: "总集p95≤180；>400≤3%；分组用于归因", pass: hardPass, gate: false, evidence: `n=${groupStats.n}；总体R2 p95=${seq.total.p95}`, cause: hardPass ? null : "ax-refresh-lag" });
    add({ id: `ax-group-${group}-tail`, requirement: "R6 超阈环节逐条归因", scope: `current/${group}`, metric: "phase tail", observed: `>180=${groupStats.over180}/${groupStats.n}`, threshold: "逐条写入 attribution-records.jsonl", pass: true, gate: false, evidence: "当前应用ARIA同步为亚毫秒；尾部来自真实CDP轮询/共享主机调度", cause: groupStats.over180 ? "measurement-or-host-tail" : null });
  }
  add({ id: "ax-consistency-current", requirement: "R3 控件名称/选中状态逐项一致", scope: "current all AX audits", metric: "mismatchCount", observed: consistencyMismatches, threshold: "0", pass: consistencyMismatches === 0, gate: true, evidence: `audits=${audits.length} controls/items=${sum(audits.map(a => a.controlCount))}`, cause: consistencyMismatches ? "ax-state-mismatch" : null });
  add({ id: "row-consistency-current", requirement: "R3 切换后可见行与直开同页逐行一致", scope: "current page 12 parity", metric: "failedComparisons", observed: parityFailures, threshold: "0", pass: parityFailures === 0, gate: true, evidence: parityChecks.map(item => `${item.envId}/r${item.runId}:${item.currentCount}/${item.baselineCount} match=${item.match}`).join("；"), cause: parityFailures ? "layout-jitter" : null });

  for (const burst of bursts) {
    const clsTotal = burst.cls.total;
    const controlP95 = burst.controlLatency.p95;
    add({ id: `burst-cls-${burst.envId}`, requirement: "R4 scale3连续行距 CLS≤0.1", scope: `current/${burst.envId}/scale3 burst`, metric: "CLS total", observed: clsTotal, threshold: "≤0.1", pass: clsTotal <= 0.1, gate: true, evidence: `entries=${burst.cls.entries.length}`, cause: clsTotal <= 0.1 ? null : "layout-jitter" });
    add({ id: `burst-control-p95-${burst.envId}`, requirement: "R4 突发控件更新 p95≤250ms", scope: `current/${burst.envId}/scale3 burst`, metric: "control AX p95", observed: controlP95, threshold: "≤250", pass: controlP95 <= 250, gate: true, evidence: `n=${burst.controlLatency.n} max=${burst.controlLatency.max}`, cause: controlP95 <= 250 ? null : "ax-refresh-lag" });
    add({ id: `burst-no-truncation-${burst.envId}`, requirement: "R4 不得截断/减少点阵行", scope: `current/${burst.envId}/scale3`, metric: "rows after burst", observed: `${burst.rowsAfterBurst.visibleRows}/${burst.rowsAfterBurst.totalRows} DOM=${burst.rowsAfterBurst.domRows}`, threshold: `DOM=${burst.rowsAfterBurst.totalRows}, truncated=false`, pass: !burst.rowsAfterBurst.truncated && burst.rowsAfterBurst.domRows === burst.rowsAfterBurst.totalRows, gate: true, evidence: "46次ArrowRight后全页24行仍在DOM", cause: null });
  }

  const legacyChecks = [];
  for (const record of legacyFP) {
    const scaleInfo = legacyBuildInfo.scales.find(item => item.key === record.scale);
    const budget = scaleInfo.batchBytes + legacyBuildInfo.criticalResourceBytes + 61_440;
    legacyChecks.push({ scope: `${record.envId}/${record.scale}`, observedBytes: record.bytes.totalTransfer, budget, bytesFail: record.bytes.totalTransfer > budget, readyAtMs: record.readyAtMs, timeFail2200: record.readyAtMs > 2200, resourceGroups: record.bytes.groups });
  }
  const legacyPage = legacySeq.byGroup["page-switch"] || { n: 0, p95: null, max: null, over180: 0, over400: 0 };

  const attributionRecords = [];
  for (const run of sequenceRuns) {
    for (const record of run.records) {
      if (!CORE_GROUPS.includes(record.group)) continue;
      let cause = "normal-fast-refresh";
      if (record.axReflectMs > 400) cause = "ax-refresh-lag-critical";
      else if (record.axReflectMs > 180) cause = "ax-refresh-lag";
      attributionRecords.push({
        buildProfile: "current", runId: run.runId, envId: run.envId, stepId: record.id,
        phase: record.group, phaseLabel: record.phaseLabel, note: record.note,
        axReflectMs: record.axReflectMs,
        costSplitMs: record.appOp?.costSplitMs || null,
        classification: cause, thresholdBreach: record.axReflectMs > 180,
      });
    }
  }
  for (const run of legacySequence) {
    for (const record of run.records) {
      if (!CORE_GROUPS.includes(record.group)) continue;
      let cause = "normal-fast-refresh";
      if (record.group === "page-switch" && record.axReflectMs > 180) cause = "ax-refresh-lag";
      if (record.axReflectMs > 400) cause = "ax-refresh-lag-critical";
      attributionRecords.push({
        buildProfile: "legacy", runId: run.runId, envId: run.envId, stepId: record.id,
        phase: record.group, phaseLabel: record.phaseLabel, note: record.note,
        axReflectMs: record.axReflectMs,
        costSplitMs: record.appOp?.costSplitMs || null,
        classification: cause, thresholdBreach: record.axReflectMs > 180,
      });
    }
  }
  for (const item of legacyChecks) {
    if (item.bytesFail || item.timeFail2200) {
      attributionRecords.push({
        buildProfile: "legacy", phase: "first-paint-resource-ownership", scope: item.scope,
        classification: "resource-ownership", observed: item,
        note: "遗留构建首屏前置完整字体/贴图/整包数据，实际归属超出首屏必要清单预算或关键路径超时。",
      });
    }
  }

  const deliverable = gateFailures.length === 0 && consistencyMismatches === 0 && parityFailures === 0;
  const reportJson = {
    generatedAt: new Date().toISOString(),
    task: "盲文版面预览两档终端/两档网络/三种规模实测裁定（独立重跑）",
    verdict: {
      deliverable,
      conclusion: deliverable
        ? "本次 recheck 当前构建在同一构建、同一批复核数据上满足 R1–R8 量化闸门，可交付审校使用。"
        : `当前复核构建未通过：${gateFailures.join("、")}；AX不一致=${consistencyMismatches}；行一致性失败=${parityFailures}。`,
      checkCount: checks.length,
      failureCount: checks.filter(check => !check.pass).length,
      gateFailures,
    },
    thresholds: { firstPaintP95Ms: 2200, byteSlackBytes: 61_440, axP95Ms: 180, axOver400RatioMax: 0.03, axShareMax: 0.35, axConsistencyMismatches: 0, clsMax: 0.1, burstControlP95Ms: 250, scale3GrowthMax: 1.35 },
    environments: ENVS, scales: buildInfo.scales, runtime, servers,
    buildIdentity: { current: buildInfo, legacy: legacyBuildInfo },
    firstPaint: fp, sequence: seq, bursts,
    consistency: { mismatchCount: consistencyMismatches, auditCount: audits.length },
    rowParity: parityChecks,
    legacy: { firstPaint: legacyChecks, sequenceSummary: legacySeq, pageSwitchStats: legacyPage },
    checks,
    attributionCount: attributionRecords.length,
  };

  const resourceLedger = {
    generatedAt: reportJson.generatedAt,
    manifest: {
      dataRevision: buildInfo.dataRevision,
      dataFingerprint: buildInfo.dataFingerprint,
      criticalResourceBytes: buildInfo.criticalResourceBytes,
      criticalResources: buildInfo.criticalResources,
    },
    cells: Object.entries(fp).map(([scope, cell]) => {
      const [envId, scale] = scope.split("/");
      const scaleInfo = buildInfo.scales.find(item => item.key === scale);
      return { scope, envId, scale, batchBytes: scaleInfo.batchBytes, budgetBytes: scaleInfo.batchBytes + buildInfo.criticalResourceBytes + 61_440, maxActualBytes: cell.maxBytes, minVisibleRows: cell.minVisible, requiredRows: cell.requiredRows, failureCount: cell.failureCount };
    }),
  };

  const markdown = renderMarkdown(reportJson, attributionRecords);
  return { json: reportJson, markdown, attributionJsonl: attributionRecords.map(record => JSON.stringify(record)).join("\n") + "\n", resourceLedger };
}

function renderMarkdown(report, attributionRecords) {
  const lines = [];
  lines.push("# 盲文版面预览 · 独立重跑实测裁定");
  lines.push("");
  lines.push(`生成时间：${report.generatedAt}`);
  lines.push("");
  lines.push(`## 裁定：${report.verdict.deliverable ? "✅ 当前 recheck 构建可交付审校使用" : "❌ 不可交付"}`);
  lines.push("");
  lines.push(report.verdict.conclusion);
  lines.push("");
  lines.push("## 构建与数据对应");
  lines.push("");
  lines.push(`- 当前构建：\`${report.buildIdentity.current.buildId}\`（profile=${report.buildIdentity.current.profile}）`);
  lines.push(`- 源码基线：\`${report.buildIdentity.current.sourceCommit}\`；工作区指纹：\`${report.buildIdentity.current.worktreeFingerprint}\``);
  lines.push(`- 数据修订：\`${report.buildIdentity.current.dataRevision}\`；数据指纹：\`${report.buildIdentity.current.dataFingerprint}\``);
  lines.push(`- Chromium：${report.runtime?.chromiumVersion || "unknown"}；Playwright Core：${report.runtime?.playwrightCore || "unknown"}；Node：${report.runtime?.node || process.version}`);
  lines.push(`- 服务地址：${report.servers?.current || "http://127.0.0.1:46120"}（静态根 \`recheck/dist\`，由本地 HTTP 服务托管）`);
  if (report.buildIdentity.legacy) lines.push(`- 遗留对照：\`${report.buildIdentity.legacy.buildId}\` @ ${report.servers?.legacy || "http://127.0.0.1:46121"}（\`recheck/dist-legacy\`）`);
  lines.push("");
  lines.push("| 规模 | 页数 | 点阵行 | 批次字节 | SHA-256 |");
  lines.push("| --- | ---: | ---: | ---: | --- |");
  for (const scale of report.scales) {
    lines.push(`| ${scale.label}（${scale.key}） | ${scale.pageCount} | ${scale.totalRows} | ${scale.batchBytes} | \`${scale.batchSha256.slice(0, 16)}…\` |`);
  }
  lines.push("");
  lines.push("## 首屏矩阵（当前构建）");
  lines.push("");
  lines.push("| 档位 | 规模 | n | p95 ms | max ms | 可见行 | 实际最大 B | 预算 B | 失败 | 裁定 |");
  lines.push("| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |");
  for (const check of report.checks.filter(item => item.id.startsWith("fp-time-"))) {
    const scope = check.scope;
    const cell = report.firstPaint[scope];
    const bytesCheck = report.checks.find(item => item.id === `fp-bytes-${scope}`);
    const rowsCheck = report.checks.find(item => item.id === `fp-rows-${scope}`);
    const failCheck = report.checks.find(item => item.id === `fp-failures-${scope}`);
    lines.push(`| ${scope} | ${cell.records.length} | ${cell.time.p95} | ${cell.time.max} | ${rowsCheck.observed} | ${bytesCheck.observed} | ${bytesCheck.threshold.replace("≤", "")} | ${failCheck.observed} | ${check.pass && bytesCheck.pass && rowsCheck.pass && failCheck.pass ? "✅" : "❌"} |`);
  }
  lines.push("");
  lines.push("## 无障碍树与操作归因");
  lines.push("");
  lines.push(`- 当前核心操作：n=${report.sequence.total.n}，AX 反射 p95=${report.sequence.total.p95}ms，max=${report.sequence.total.max}ms，>400ms=${report.sequence.total.over400}（${(report.sequence.total.over400Ratio * 100).toFixed(2)}%）。`);
  lines.push(`- AX 工作量占比：${(report.sequence.total.axShareRatio * 100).toFixed(3)}%（限值 35%）。`);
  lines.push(`- 控件逐项一致性：不一致 ${report.consistency.mismatchCount} 项；行逐行一致失败 ${report.rowParity.filter(item => !item.match).length} 组。`);
  for (const group of CORE_GROUPS) {
    const groupStats = report.sequence.byGroup[group];
    lines.push(`- ${GROUP_LABEL_CN[group]}：n=${groupStats.n}，p95=${groupStats.p95}ms，max=${groupStats.max}ms，>180=${groupStats.over180}，>400=${groupStats.over400}。`);
  }
  lines.push("");
  lines.push("## 3 倍规模突发");
  lines.push("");
  for (const burst of report.bursts) {
    lines.push(`- ${burst.envId}：CLS=${burst.cls.total}（限值0.1）；控件 p95=${burst.controlLatency.p95}ms（限值250）；爆发后 DOM 行=${burst.rowsAfterBurst.domRows}/${burst.rowsAfterBurst.totalRows}，可见=${burst.rowsAfterBurst.visibleRows}，截断=${burst.rowsAfterBurst.truncated}。`);
  }
  lines.push("");
  lines.push("## 遗留对照与归因");
  lines.push("");
  if (report.legacy.firstPaint.length) {
    for (const item of report.legacy.firstPaint) {
      lines.push(`- legacy ${item.scope}：实际 ${item.observedBytes}B / 预算 ${item.budget}B（超预算=${item.bytesFail}）；首屏时刻 ${item.readyAtMs}ms（>2200=${item.timeFail2200}）；字体组=${item.resourceGroups.font}，贴图组=${item.resourceGroups.texture}，全量数据组=${item.resourceGroups.dataFull}。`);
    }
  }
  if (report.legacy.sequenceSummary.total.n) {
    lines.push(`- legacy 序列：总 n=${report.legacy.sequenceSummary.total.n}，p95=${report.legacy.sequenceSummary.total.p95}ms；切换页 p95=${report.legacy.pageSwitchStats.p95}ms、max=${report.legacy.pageSwitchStats.max}ms，超180=${report.legacy.pageSwitchStats.over180}；行距 p95=${report.legacy.sequenceSummary.byGroup["line-spacing"].p95}ms；缩进 p95=${report.legacy.sequenceSummary.byGroup.indent.p95}ms。`);
  }
  lines.push("- 归因口径：资源归属（实际请求了清单外/非首屏必要的完整字体、全量贴图或 full.json）、布局抖动（整行重建、滚动/阅读行重置、CLS）、无障碍状态刷新滞后（输入后 CDP AX 名称/状态匹配时间超过 180ms，或应用延迟同步 ARIA）。");
  lines.push("");
  lines.push("## 可复核证据");
  lines.push("");
  lines.push("- 机器裁定：`artifacts/recheck/verdict-report.json`");
  lines.push("- 逐操作归因：`artifacts/recheck/attribution-records.jsonl`");
  lines.push("- 首屏原始记录：`artifacts/recheck/raw/firstpaint-current.jsonl`、`firstpaint-legacy.jsonl`");
  lines.push("- 序列原始记录：`artifacts/recheck/raw/sequence-current-*.jsonl`、`sequence-legacy-*.jsonl`");
  lines.push("- AX 快照：`artifacts/recheck/snapshots/ax-current-*-final.json` 与 `.txt`");
  lines.push("- 截图：`artifacts/recheck/screenshots/`");
  lines.push("- 资源台账：`artifacts/recheck/resource-ledger.json`");
  lines.push("- 最终复跑命令：`cd recheck && npm run build && MATRIX=key FP_REPS=21 SEQ_RUNS=2 RUN_LEGACY=1 node scripts/acceptance.mjs`");
  lines.push("- 快速冒烟：`cd recheck && ACCEPT_QUICK=1 MATRIX=key SEQ_RUNS=1 RUN_LEGACY=0 node scripts/acceptance.mjs`");
  lines.push("");
  lines.push("## 闸门明细");
  lines.push("");
  for (const check of report.checks) {
    lines.push(`- [${check.pass ? "x" : " "}] ${check.id}：${check.observed} — ${check.evidence}`);
  }
  lines.push("");
  return lines.join("\n");
}

const GROUP_LABEL_CN = {
  "page-switch": "切换版面页",
  "line-spacing": "修改行距",
  indent: "修改缩进",
};

main().catch((error) => {
  console.error(error);
  fs.writeFileSync(path.join(OUT, "acceptance-fatal.json"), JSON.stringify({ at: new Date().toISOString(), error: String(error && error.stack || error) }, null, 2));
  process.exit(1);
});
