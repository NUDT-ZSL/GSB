// scripts/audit.ts
import { chromium } from "playwright";
import { createHash } from "node:crypto";
import { mkdir as mkdir2, readFile as readFile2 } from "node:fs/promises";
import path3 from "node:path";

// scripts/server.ts
import http from "node:http";
import { randomUUID } from "node:crypto";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";
var projectRoot = process.cwd();
var DEFAULT_SHAPE = { bandwidthMbps: 5, rttMs: 80 };
var MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml; charset=utf-8",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2"
};
var sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
var GlobalTokenBucket = class {
  rateBytesPerSecond;
  tokens;
  lastAt = performance.now();
  constructor(bandwidthMbps) {
    this.rateBytesPerSecond = bandwidthMbps * 1e6 / 8;
    this.tokens = this.capacity();
  }
  capacity() {
    return Math.max(1400, this.rateBytesPerSecond * 0.05);
  }
  setBandwidth(bandwidthMbps) {
    this.rateBytesPerSecond = bandwidthMbps * 1e6 / 8;
    this.tokens = Math.min(this.tokens, this.capacity());
  }
  async acquire(bytes) {
    while (true) {
      const now = performance.now();
      const elapsedSeconds = (now - this.lastAt) / 1e3;
      this.lastAt = now;
      this.tokens = Math.min(this.capacity(), this.tokens + elapsedSeconds * this.rateBytesPerSecond);
      if (this.tokens >= bytes) {
        this.tokens -= bytes;
        return;
      }
      const waitMs = (bytes - this.tokens) / this.rateBytesPerSecond * 1e3;
      await sleep(Math.max(1, waitMs));
    }
  }
};
function classifyPath(pathname) {
  if (pathname.startsWith("/api/dock-status")) return "api-dock-refresh";
  if (pathname.startsWith("/api/")) return "api";
  if (pathname.startsWith("/data/traces/")) return "trajectory-result";
  if (pathname === "/data/batches.core.json") return "shared-batch-core";
  if (pathname.toLowerCase().includes("chart")) return "shared-chart-resource";
  if (pathname.startsWith("/assets/") && pathname.endsWith(".js")) return "entry-or-route-script";
  if (pathname.startsWith("/assets/") && pathname.endsWith(".css")) return "stylesheet";
  if (pathname === "/" || pathname === "/index.html") return "document";
  if (pathname.endsWith(".json")) return "json-data";
  return "static";
}
async function createWorkbenchServer(options = {}) {
  const distRoot = path.resolve(options.distDir ?? path.join(projectRoot, "dist"));
  let shape = { ...DEFAULT_SHAPE, ...options.shape };
  const bucket = new GlobalTokenBucket(shape.bandwidthMbps);
  const logs = [];
  let buildInfoCache = null;
  const getBuildInfo = async () => {
    if (buildInfoCache) return buildInfoCache;
    try {
      buildInfoCache = JSON.parse(await readFile(path.join(distRoot, "build-info.json"), "utf8"));
      return buildInfoCache;
    } catch {
      return null;
    }
  };
  const sendBuffer = async (response, buffer, contentType, cacheControl, status = 200) => {
    response.writeHead(status, {
      "Content-Type": contentType,
      "Content-Length": buffer.length,
      "Cache-Control": cacheControl
    });
    const chunkSize = 8192;
    for (let offset = 0; offset < buffer.length; offset += chunkSize) {
      const chunk = buffer.subarray(offset, Math.min(buffer.length, offset + chunkSize));
      await bucket.acquire(chunk.length);
      if (response.destroyed || response.writableEnded) return buffer.length;
      response.write(chunk);
    }
    response.end();
    return buffer.length;
  };
  const sendJson = async (response, payload, status = 200) => {
    return sendBuffer(response, Buffer.from(JSON.stringify(payload), "utf8"), MIME_TYPES[".json"], "no-store", status);
  };
  const server = http.createServer((request, response) => {
    const requestId = randomUUID();
    const startedAtIso = (/* @__PURE__ */ new Date()).toISOString();
    const startedAt = performance.now();
    const requestUrl = new URL(request.url ?? "/", "http://127.0.0.1");
    const pathname = decodeURIComponent(requestUrl.pathname);
    let status = 200;
    let bodyBytes = 0;
    let kind = classifyPath(pathname);
    const tabIdHeader = typeof request.headers["x-tab-id"] === "string" ? request.headers["x-tab-id"] : null;
    response.on("error", () => void 0);
    void (async () => {
      try {
        await sleep(shape.rttMs);
        const buildInfo = await getBuildInfo();
        response.setHeader("X-Request-Id", requestId);
        response.setHeader("X-Build-Id", String(buildInfo?.buildId ?? "unknown"));
        response.setHeader("Access-Control-Expose-Headers", "X-Request-Id, X-Build-Id");
        if (pathname === "/api/health") {
          bodyBytes = await sendJson(response, {
            ok: true,
            buildId: buildInfo?.buildId ?? null,
            sourceFingerprint: buildInfo?.sourceFingerprint ?? null,
            seed: 20261210,
            shape,
            serverTime: (/* @__PURE__ */ new Date()).toISOString()
          });
          return;
        }
        if (pathname === "/api/build-info") {
          if (!buildInfo) {
            status = 503;
            bodyBytes = await sendJson(response, { ok: false, error: "build-info-missing" }, 503);
            return;
          }
          bodyBytes = await sendJson(response, buildInfo);
          return;
        }
        if (pathname === "/api/dock-status") {
          const batchId = requestUrl.searchParams.get("batchId") ?? "";
          const corePath = path.join(distRoot, "data", "batches.core.json");
          const core = JSON.parse(await readFile(corePath, "utf8"));
          const batch = core.batches.find((candidate) => candidate.batchId === batchId);
          if (!batch) {
            status = 404;
            bodyBytes = await sendJson(response, { ok: false, error: "batch-not-found", batchId }, 404);
            return;
          }
          bodyBytes = await sendJson(response, {
            ok: true,
            schema: "sorting-dock-refresh/v1",
            batchId: batch.batchId,
            dockRevision: batch.dockRevision,
            seed: core.seed,
            refreshedAt: (/* @__PURE__ */ new Date()).toISOString(),
            dockStatus: batch.dockStatus
          });
          return;
        }
        let resolvedPath = path.resolve(distRoot, "." + pathname);
        if (resolvedPath !== distRoot && !resolvedPath.startsWith(distRoot + path.sep)) {
          status = 403;
          bodyBytes = await sendJson(response, { ok: false, error: "forbidden" }, 403);
          return;
        }
        let fileInfo;
        try {
          fileInfo = await stat(resolvedPath);
        } catch {
          status = 404;
          bodyBytes = await sendJson(response, { ok: false, error: "not-found", path: pathname }, 404);
          return;
        }
        if (fileInfo.isDirectory()) resolvedPath = path.join(resolvedPath, "index.html");
        const buffer = await readFile(resolvedPath);
        const extension = path.extname(resolvedPath).toLowerCase();
        const contentType = MIME_TYPES[extension] ?? "application/octet-stream";
        const cacheControl = pathname === "/" || pathname === "/index.html" ? "no-cache" : pathname === "/build-info.json" ? "no-store" : pathname.startsWith("/assets/") ? "public, max-age=31536000, immutable" : pathname.startsWith("/data/") ? "public, max-age=60" : "no-cache";
        status = 200;
        bodyBytes = await sendBuffer(response, buffer, contentType, cacheControl);
      } catch (error) {
        status = 500;
        if (!response.headersSent) {
          bodyBytes = await sendJson(response, { ok: false, error: error instanceof Error ? error.message : String(error) }, 500).catch(() => 0);
        }
      } finally {
        if (!response.writableEnded) response.end();
        logs.push({
          requestId,
          startedAt: startedAtIso,
          durationMs: performance.now() - startedAt,
          method: request.method ?? "GET",
          url: request.url ?? "/",
          pathname,
          status,
          bodyBytes,
          kind,
          tabIdHeader,
          bandwidthMbps: shape.bandwidthMbps,
          rttMs: shape.rttMs
        });
      }
    })();
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(options.port ?? 0, "127.0.0.1", resolve);
  });
  const address = server.address();
  return {
    server,
    port: address.port,
    baseUrl: `http://127.0.0.1:${address.port}`,
    logs,
    setShape(nextShape) {
      shape = { ...nextShape };
      bucket.setBandwidth(shape.bandwidthMbps);
    },
    close: () => new Promise((resolve, reject) => {
      server.close((error) => error ? reject(error) : resolve());
    })
  };
}

// config/observation-profiles.json
var observation_profiles_default = {
  schema: "sorting-observation-profiles/v1",
  seed: 20261210,
  concurrencyTiers: [1, 3, 6],
  memoryRounds: 6,
  repeatRuns: 3,
  thresholds: {
    firstReadableMs: 2500,
    sharedDuplicateRequestRatio: 0.05,
    interactionP95Ms: 800,
    interactionMaxMs: 2e3,
    browserProcessPeakMiB: 900,
    memoryConvergenceGrowthMiB: 64,
    repeatFirstReadableSpreadMs: 300,
    repeatInteractionP95SpreadMs: 150,
    repeatMemoryPeakSpreadMiB: 100
  },
  profiles: [
    {
      id: "weak-station-720p-dpr1",
      label: "\u5F31\u7F51\u503C\u73ED\u5DE5\u4F4D / 1280x720 / DPR 1.0",
      bandwidthMbps: 1.5,
      rttMs: 160,
      deviceScaleFactor: 1,
      viewport: { width: 1280, height: 720 },
      colorScheme: "light",
      networkClass: "weak"
    },
    {
      id: "standard-station-1080p-dpr125",
      label: "\u6807\u51C6\u503C\u73ED\u5DE5\u4F4D / 1920x1080 / DPR 1.25",
      bandwidthMbps: 5,
      rttMs: 80,
      deviceScaleFactor: 1.25,
      viewport: { width: 1920, height: 1080 },
      colorScheme: "light",
      networkClass: "standard"
    },
    {
      id: "hidpi-dispatch-1440p-dpr15",
      label: "\u9AD8\u6E05\u8C03\u5EA6\u5DE5\u4F4D / 1440x900 / DPR 1.5",
      bandwidthMbps: 10,
      rttMs: 40,
      deviceScaleFactor: 1.5,
      viewport: { width: 1440, height: 900 },
      colorScheme: "light",
      networkClass: "high"
    }
  ],
  tabRoles: [
    { role: "dashboard", route: "#/dashboard", label: "\u6279\u6B21\u770B\u677F" },
    { role: "track", route: "#/track", label: "\u5305\u88F9\u8F68\u8FF9" },
    { role: "dock", route: "#/dock", label: "\u88C5\u5378\u533A\u72B6\u6001" }
  ]
};

// src/data/model.ts
function compareTraceEventsDescending(a, b) {
  if (b.epochMs !== a.epochMs) return b.epochMs - a.epochMs;
  return b.seq - a.seq;
}
function sortTraceEvents(events) {
  return [...events].sort(compareTraceEventsDescending);
}
function p95(values) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.ceil(sorted.length * 0.95) - 1;
  return sorted[Math.max(0, index)];
}

// src/data/fixture.ts
var DATA_SEED = 20261210;
function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = state + 1831565813 >>> 0;
    let value = state;
    value = Math.imul(value ^ value >>> 15, value | 1);
    value ^= value + Math.imul(value ^ value >>> 7, value | 61);
    return ((value ^ value >>> 14) >>> 0) / 4294967296;
  };
}
function shanghaiIso(epochMs) {
  return new Date(epochMs + 8 * 60 * 60 * 1e3).toISOString().slice(0, 19) + "+08:00";
}
var CENTERS = [
  { centerId: "SC-PD-01", centerName: "\u4E0A\u6D77\u6D66\u4E1C\u5206\u62E8\u4E2D\u5FC3", regionName: "\u534E\u4E1C\u67A2\u7EBD\u7FA4", code: "PD" },
  { centerId: "SC-HZ-02", centerName: "\u676D\u5DDE\u8427\u5C71\u5206\u62E8\u4E2D\u5FC3", regionName: "\u534E\u4E1C\u67A2\u7EBD\u7FA4", code: "HZ" },
  { centerId: "SC-NJ-03", centerName: "\u5357\u4EAC\u7984\u53E3\u5206\u62E8\u4E2D\u5FC3", regionName: "\u534E\u4E1C\u67A2\u7EBD\u7FA4", code: "NJ" }
];
var DESTINATIONS = [
  { code: "SH-PD", name: "\u4E0A\u6D77\u6D66\u4E1C" },
  { code: "SH-MH", name: "\u4E0A\u6D77\u95F5\u884C" },
  { code: "HZ-XS", name: "\u676D\u5DDE\u8427\u5C71" },
  { code: "HZ-YH", name: "\u676D\u5DDE\u4F59\u676D" },
  { code: "NJ-LK", name: "\u5357\u4EAC\u7984\u53E3" },
  { code: "NJ-JN", name: "\u5357\u4EAC\u6C5F\u5B81" },
  { code: "SZ-GX", name: "\u82CF\u5DDE\u9AD8\u65B0" },
  { code: "NB-BL", name: "\u5B81\u6CE2\u5317\u4ED1" },
  { code: "WX-XS", name: "\u65E0\u9521\u65B0\u5434" },
  { code: "JX-NC", name: "\u5609\u5174\u5357\u6E56" }
];
var CATEGORIES = ["\u6807\u51C6\u4EF6", "\u7535\u5546\u4EF6", "\u670D\u88C5", "\u751F\u9C9C", "\u56FE\u4E66", "\u5BB6\u7535\u914D\u4EF6", "\u533B\u836F\u51B7\u94FE"];
var TEAMS = ["\u5206\u62E3\u4E00\u73ED", "\u5206\u62E3\u4E8C\u73ED", "\u88C5\u5378\u7532\u73ED", "\u88C5\u5378\u4E59\u73ED", "\u591C\u95F4\u590D\u6838\u73ED"];
var SUPERVISORS = ["\u5468\u5C9A", "\u9648\u5C79", "\u6797\u6D32", "\u8D75\u542F\u660E", "\u4F55\u6600"];
var OPERATORS = ["\u738B\u654F", "\u674E\u5F3A", "\u5F20\u5029", "\u5218\u6D0B", "\u9648\u6668", "\u8D75\u78CA"];
var TRACE_STAGES = [
  { eventCode: "ACCEPT", eventName: "\u63FD\u6536\u626B\u63CF", locationCode: "ORIGIN-STATION", locationName: "\u59CB\u53D1\u8425\u4E1A\u7F51\u70B9" },
  { eventCode: "ORIGIN_SORT", eventName: "\u59CB\u53D1\u5206\u62E8\u626B\u63CF", locationCode: "ORIGIN-HUB", locationName: "\u59CB\u53D1\u5206\u62E8\u4E2D\u5FC3" },
  { eventCode: "LINE_DEPART", eventName: "\u5E72\u7EBF\u53D1\u8FD0", locationCode: "LINE-YARD", locationName: "\u5E72\u7EBF\u53D1\u8F66\u573A" },
  { eventCode: "HUB_ARRIVE", eventName: "\u5230\u8FBE\u5206\u62E8", locationCode: "SORT-HUB", locationName: "\u76EE\u7684\u5206\u62E8\u4E2D\u5FC3" },
  { eventCode: "SORT_SCAN", eventName: "\u5206\u62E3\u4E0B\u7EBF\u626B\u63CF", locationCode: "SORT-LINE", locationName: "\u81EA\u52A8\u5206\u62E3\u7EBF" },
  { eventCode: "LOAD_DEPART", eventName: "\u88C5\u8F66\u53D1\u8FD0", locationCode: "DOCK", locationName: "\u88C5\u5378\u6708\u53F0" },
  { eventCode: "STATION_ARRIVE", eventName: "\u5230\u8FBE\u6D3E\u9001\u7F51\u70B9", locationCode: "DEST-STATION", locationName: "\u76EE\u7684\u8425\u4E1A\u7F51\u70B9" },
  { eventCode: "DELIVERED", eventName: "\u5305\u88F9\u7B7E\u6536", locationCode: "DELIVERY-POINT", locationName: "\u6D3E\u9001\u7AD9\u70B9" }
];
var BATCH_SPECS = [
  { date: "2026-12-08", ordinal: 1, centerIndex: 0, itemCount: 14, empty: false, shift: "morning" },
  { date: "2026-12-08", ordinal: 2, centerIndex: 1, itemCount: 12, empty: false, shift: "afternoon" },
  { date: "2026-12-09", ordinal: 3, centerIndex: 2, itemCount: 0, empty: true, shift: "night" },
  { date: "2026-12-09", ordinal: 4, centerIndex: 0, itemCount: 16, empty: false, shift: "morning" },
  { date: "2026-12-09", ordinal: 5, centerIndex: 1, itemCount: 11, empty: false, shift: "afternoon" },
  { date: "2026-12-09", ordinal: 6, centerIndex: 2, itemCount: 15, empty: false, shift: "night" },
  { date: "2026-12-10", ordinal: 7, centerIndex: 0, itemCount: 0, empty: true, shift: "morning" },
  { date: "2026-12-10", ordinal: 8, centerIndex: 1, itemCount: 13, empty: false, shift: "afternoon" },
  { date: "2026-12-10", ordinal: 9, centerIndex: 2, itemCount: 17, empty: false, shift: "night" },
  { date: "2026-12-10", ordinal: 10, centerIndex: 0, itemCount: 10, empty: false, shift: "morning" },
  { date: "2026-12-10", ordinal: 11, centerIndex: 1, itemCount: 14, empty: false, shift: "afternoon" },
  { date: "2026-12-10", ordinal: 12, centerIndex: 2, itemCount: 12, empty: false, shift: "night" }
];
var DUPLICATE_PAIRS = [
  { packageId: "PKG-00007", batchOrdinals: [4, 5] },
  { packageId: "PKG-00012", batchOrdinals: [8, 9] }
];
var TIE_PACKAGE_ID = "PKG-00007";
var TIE_TIMESTAMP = "2026-12-09T08:12:00+08:00";
var DEFAULT_BATCH_ID = "B-20261210-08";
function createPackages() {
  const packages = {};
  for (let index = 1; index <= 120; index += 1) {
    const packageId = `PKG-${String(index).padStart(5, "0")}`;
    const random = mulberry32(DATA_SEED + index * 7919);
    const destination = DESTINATIONS[Math.floor(random() * DESTINATIONS.length)];
    const serviceRoll = random();
    const serviceLevel = serviceRoll < 0.16 ? "fresh" : serviceRoll < 0.42 ? "express" : "standard";
    packages[packageId] = {
      packageId,
      barcode: `69${String(2026121e5 + index).slice(-11)}`,
      destinationCode: destination.code,
      destinationName: destination.name,
      weightKg: Math.round((0.4 + random() * 18.5) * 10) / 10,
      serviceLevel,
      category: CATEGORIES[Math.floor(random() * CATEGORIES.length)]
    };
  }
  return packages;
}
function createDockStatus(spec, centerCode) {
  const zones = [];
  for (let zoneIndex = 0; zoneIndex < 6; zoneIndex += 1) {
    const zoneId = `DOCK-${centerCode}-A0${zoneIndex + 1}`;
    const pattern = (spec.ordinal + zoneIndex) % 5;
    const status = pattern === 4 ? "maintenance" : pattern === 1 || pattern === 3 ? "occupied" : "open";
    const capacity = 20 + zoneIndex * 4;
    const occupancy = status === "maintenance" ? 0 : status === "occupied" ? Math.min(capacity, 14 + (spec.ordinal * 3 + zoneIndex * 5) % 12) : 2 + (spec.ordinal * 2 + zoneIndex * 3) % 10;
    const note = status === "maintenance" ? "\u6708\u53F0\u5377\u5E18\u68C0\u4FEE\uFF0C\u6682\u505C\u88C5\u5378" : status === "occupied" ? "\u5F53\u524D\u6279\u6B21\u88C5\u5378\u4F5C\u4E1A\u4E2D" : "\u6708\u53F0\u7A7A\u95F2\uFF0C\u53EF\u5B89\u6392\u9760\u53F0";
    zones.push({
      zoneId,
      zoneName: `A0${zoneIndex + 1} \u88C5\u5378\u6708\u53F0`,
      status,
      occupancy,
      capacity,
      updatedAt: `${spec.date}T${String(10 + zoneIndex).padStart(2, "0")}:${String((spec.ordinal * 7 + zoneIndex * 11) % 60).padStart(2, "0")}:00+08:00`,
      note
    });
  }
  return zones;
}
function createBatch(spec, packages) {
  const center = CENTERS[spec.centerIndex];
  const compactDate = spec.date.replaceAll("-", "");
  const batchId = `B-${compactDate}-${String(spec.ordinal).padStart(2, "0")}`;
  const random = mulberry32(DATA_SEED + spec.ordinal * 1009);
  const selectedIds = [];
  const forced = DUPLICATE_PAIRS.find((pair) => pair.batchOrdinals.includes(spec.ordinal));
  if (forced) selectedIds.push(forced.packageId);
  while (selectedIds.length < spec.itemCount) {
    const candidate = `PKG-${String(1 + Math.floor(random() * 120)).padStart(5, "0")}`;
    if (!selectedIds.includes(candidate)) selectedIds.push(candidate);
  }
  const items = selectedIds.slice(0, spec.itemCount).map((packageId, itemIndex) => {
    const master = packages[packageId];
    const hour = 6 + (spec.ordinal + itemIndex) % 13;
    const minute = (itemIndex * 17 + spec.ordinal * 11) % 60;
    return {
      itemId: `${batchId}-I${String(itemIndex + 1).padStart(3, "0")}`,
      packageId,
      barcode: master.barcode,
      destinationCode: master.destinationCode,
      destinationName: master.destinationName,
      weightKg: master.weightKg,
      serviceLevel: master.serviceLevel,
      category: master.category,
      sortLineId: `LINE-${String(1 + (spec.ordinal + itemIndex) % 8).padStart(2, "0")}`,
      receivedAt: `${spec.date}T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:00+08:00`
    };
  });
  const status = spec.empty ? "empty" : spec.date === "2026-12-10" && spec.ordinal >= 8 ? "sorting" : "closed";
  return {
    batchId,
    code: `FB${compactDate}${String(spec.ordinal).padStart(2, "0")}`,
    plannedAt: `${spec.date}T${spec.shift === "morning" ? "08:00" : spec.shift === "afternoon" ? "14:00" : "22:00"}:00+08:00`,
    status,
    attribution: {
      centerId: center.centerId,
      centerName: center.centerName,
      regionName: center.regionName,
      routeId: `RT-${center.code}-${String(spec.ordinal % 3 + 1).padStart(2, "0")}`,
      routeName: `${center.centerName.replace("\u5206\u62E8\u4E2D\u5FC3", "")}\u2014${DESTINATIONS[(spec.ordinal + spec.centerIndex) % DESTINATIONS.length].name}\u5E72\u7EBF`,
      shift: spec.shift,
      dutyTeam: TEAMS[spec.ordinal % TEAMS.length],
      supervisor: SUPERVISORS[spec.ordinal % SUPERVISORS.length]
    },
    items,
    dockStatus: createDockStatus(spec, center.code),
    dockRevision: `DOCK-REV-${DATA_SEED}-${String(spec.ordinal).padStart(2, "0")}`
  };
}
function createTraceEvents(packageId, packageIndex) {
  const random = mulberry32(DATA_SEED + packageIndex * 104729);
  const baseEpoch = Date.parse("2026-12-08T01:20:00+08:00") + packageIndex % 12 * 17 * 6e4;
  const events = TRACE_STAGES.map((stage, index) => {
    const seq = index + 1;
    let epochMs = baseEpoch + seq * 38 * 6e4 + Math.floor(random() * 6) * 6e4;
    if (packageId === TIE_PACKAGE_ID && (seq === 4 || seq === 5)) {
      epochMs = Date.parse(TIE_TIMESTAMP);
    }
    return {
      seq,
      packageId,
      epochMs,
      timestamp: shanghaiIso(epochMs),
      locationCode: stage.locationCode,
      locationName: stage.locationName,
      eventCode: stage.eventCode,
      eventName: stage.eventName,
      operator: OPERATORS[(packageIndex + index) % OPERATORS.length]
    };
  });
  return sortTraceEvents(events);
}
function createDataset(seed = DATA_SEED) {
  if (seed !== DATA_SEED) {
    throw new Error("\u672C\u5DE5\u4F5C\u53F0\u9A8C\u6536\u56FA\u5B9A\u4F7F\u7528\u79CD\u5B50 20261210\uFF0C\u4EE5\u4FDD\u8BC1\u8DE8\u8F6E\u7ED3\u679C\u4E00\u81F4");
  }
  const packages = createPackages();
  const batches = BATCH_SPECS.map((spec) => createBatch(spec, packages));
  const traces = {};
  Object.keys(packages).forEach((packageId, index) => {
    traces[packageId] = createTraceEvents(packageId, index + 1);
  });
  const duplicateBatchPairs = DUPLICATE_PAIRS.map((pair) => ({
    packageId: pair.packageId,
    batchIds: [
      batches.find((batch) => batch.code.endsWith(String(pair.batchOrdinals[0]).padStart(2, "0"))).batchId,
      batches.find((batch) => batch.code.endsWith(String(pair.batchOrdinals[1]).padStart(2, "0"))).batchId
    ]
  }));
  const batchItemRefs = batches.reduce((sum, batch) => sum + batch.items.length, 0);
  const traceEvents = Object.values(traces).reduce((sum, events) => sum + events.length, 0);
  return {
    schema: "sorting-batch-dataset/v1",
    seed,
    generatedAt: "2026-12-10T03:00:00+08:00",
    centers: CENTERS.map(({ centerId, centerName, regionName }) => ({ centerId, centerName, regionName })),
    zones: CENTERS.flatMap(
      (center) => Array.from({ length: 6 }, (_, index) => ({
        zoneId: `DOCK-${center.code}-A0${index + 1}`,
        zoneName: `A0${index + 1} \u88C5\u5378\u6708\u53F0`,
        centerId: center.centerId,
        capacity: 20 + index * 4
      }))
    ),
    packages,
    batches,
    traces,
    boundaries: {
      emptyBatchIds: BATCH_SPECS.filter((spec) => spec.empty).map(
        (spec) => `B-${spec.date.replaceAll("-", "")}-${String(spec.ordinal).padStart(2, "0")}`
      ),
      duplicatePackageIds: DUPLICATE_PAIRS.map((pair) => pair.packageId),
      duplicateBatchPairs,
      tieTimestampPackageId: TIE_PACKAGE_ID,
      tieTimestamp: TIE_TIMESTAMP,
      tieEventSeqsDescending: [5, 4],
      defaultBatchId: DEFAULT_BATCH_ID
    },
    counts: {
      batches: batches.length,
      batchItemRefs,
      uniquePackages: Object.keys(packages).length,
      tracePackages: Object.keys(traces).length,
      traceEvents
    }
  };
}

// scripts/audit-utils.ts
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path2 from "node:path";
import { writeFile, mkdir } from "node:fs/promises";
var projectRoot2 = process.cwd();
var acceptanceDir = path2.join(projectRoot2, "artifacts", "acceptance");
var sleep2 = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function findChromiumLibraryPath() {
  const candidates = [
    process.env.CHROMIUM_LD_LIBRARY_PATH,
    "/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu",
    path2.join(projectRoot2, "runtime", "chromium-libs", "usr", "lib", "x86_64-linux-gnu"),
    "/home/liang/feedback/uid42a8691e-default-1239/runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
    "/home/liang/feedback/uid42a8691e-default-1245/runtime/chromium-libs/usr/lib/x86_64-linux-gnu"
  ].filter((value) => Boolean(value));
  return candidates.find((candidate) => existsSync(path2.join(candidate, "libnss3.so"))) ?? null;
}
async function prepareChromiumFontConfig() {
  const fontDir = path2.join(projectRoot2, "runtime", "fonts");
  if (!existsSync(path2.join(fontDir, "wqy-microhei.ttc"))) return null;
  const configPath = path2.join(acceptanceDir, "fontconfig.conf");
  const cacheDir = path2.join(acceptanceDir, "fontconfig-cache");
  await mkdir(cacheDir, { recursive: true });
  const config2 = `<?xml version="1.0"?>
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
  await writeFile(configPath, config2, "utf8");
  return configPath;
}
function canonicalResource(url) {
  try {
    const parsed = new URL(url);
    return parsed.pathname;
  } catch {
    return url.split("?")[0] ?? url;
  }
}
function classifyResource(url, resourceType) {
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
function readProcessTree(rootPid) {
  const processes = /* @__PURE__ */ new Map();
  for (const entry of readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) continue;
    const pid = Number(entry);
    try {
      const stat2 = readFileSync(`/proc/${pid}/stat`, "utf8");
      const rightParen = stat2.lastIndexOf(")");
      const afterComm = stat2.slice(rightParen + 2).split(" ");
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
    }
  }
  const included = /* @__PURE__ */ new Set([rootPid]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const process2 of processes.values()) {
      if (included.has(process2.ppid) && !included.has(process2.pid)) {
        included.add(process2.pid);
        changed = true;
      }
    }
  }
  return [...processes.values()].filter((process2) => included.has(process2.pid));
}
var BrowserMemorySampler = class {
  constructor(browserProcessPid) {
    this.browserProcessPid = browserProcessPid;
  }
  browserProcessPid;
  timer = null;
  currentRound = null;
  roundPeakBytes = 0;
  roundSampleCount = 0;
  roundPeakProcesses = [];
  rounds = [];
  start(intervalMs = 150) {
    this.timer = setInterval(() => {
      void this.sampleCurrent();
    }, intervalMs);
  }
  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }
  beginRound(round) {
    this.currentRound = round;
    this.roundPeakBytes = 0;
    this.roundSampleCount = 0;
    this.roundPeakProcesses = [];
    void this.sampleCurrent();
  }
  async endRound() {
    await this.sampleCurrent();
    const pid = this.browserProcessPid();
    const processes = pid ? readProcessTree(pid) : [];
    const afterCloseBytes = processes.reduce((sum, process2) => sum + process2.rssBytes, 0);
    const round = {
      round: this.currentRound ?? this.rounds.length + 1,
      peakRssBytes: this.roundPeakBytes,
      peakRssMiB: this.roundPeakBytes / (1024 * 1024),
      afterCloseRssBytes: afterCloseBytes,
      afterCloseRssMiB: afterCloseBytes / (1024 * 1024),
      samples: this.roundSampleCount,
      peakProcessCount: this.roundPeakProcesses.length,
      peakTopProcesses: [...this.roundPeakProcesses].sort((a, b) => b.rssBytes - a.rssBytes).slice(0, 8).map((process2) => ({ pid: process2.pid, rssMiB: process2.rssBytes / (1024 * 1024), command: process2.command.slice(0, 220) }))
    };
    this.rounds.push(round);
    this.currentRound = null;
    return round;
  }
  async sampleCurrent() {
    if (this.currentRound === null) return;
    const pid = this.browserProcessPid();
    if (!pid) return;
    const processes = readProcessTree(pid);
    const total = processes.reduce((sum, process2) => sum + process2.rssBytes, 0);
    this.roundSampleCount += 1;
    if (total > this.roundPeakBytes) {
      this.roundPeakBytes = total;
      this.roundPeakProcesses = processes;
    }
  }
};
async function writeJsonl(filePath, records) {
  await mkdir(path2.dirname(filePath), { recursive: true });
  const content = records.map((record) => JSON.stringify(record)).join("\n") + "\n";
  await writeFile(filePath, content, "utf8");
}
async function writeJson(filePath, value) {
  await mkdir(path2.dirname(filePath), { recursive: true });
  await writeFile(filePath, JSON.stringify(value, null, 2), "utf8");
}
function quantile(values, ratio) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * ratio) - 1);
  return sorted[Math.max(0, index)];
}

// scripts/audit.ts
var config = observation_profiles_default;
var dataset = createDataset(config.seed);
var args = process.argv.slice(2);
var quick = args.includes("--quick");
var optionValue = (name) => {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : void 0;
};
var profileFilter = optionValue("--profiles")?.split(",").map((value) => value.trim()).filter(Boolean);
var repeatCount = Number(optionValue("--repeats") ?? (quick ? 1 : config.repeatRuns));
var profiles = config.profiles.filter((profile) => !profileFilter || profileFilter.includes(profile.id));
if (quick && !profileFilter) profiles = config.profiles.slice(0, 1);
var allNetworkRecords = [];
var allTabMetrics = [];
var allSamples = [];
var allMemoryRounds = [];
var buildAttestation = {};
var browserLaunchArgs = [
  "--no-sandbox",
  "--disable-dev-shm-usage",
  "--no-proxy-server",
  "--disable-gpu",
  "--disable-software-rasterizer",
  "--process-per-site",
  "--disable-background-timer-throttling",
  "--disable-renderer-backgrounding",
  "--disable-backgrounding-occluded-windows",
  "--disable-features=BackForwardCache,Translate,OptimizationHints"
];
var ContextNetworkCollector = class {
  constructor(context) {
    this.context = context;
    context.on("request", (request) => this.handleRequest(request));
    context.on("response", (response) => this.handleResponse(response));
    context.on("requestfailed", (request) => this.handleFailed(request));
  }
  context;
  records = [];
  requestRecords = /* @__PURE__ */ new Map();
  activeScenarioId = "";
  metaByPage = /* @__PURE__ */ new Map();
  beginWave(scenarioId, metaByPage) {
    this.activeScenarioId = scenarioId;
    this.metaByPage = metaByPage;
  }
  handleRequest(request) {
    const url = request.url();
    if (!url.startsWith("http")) return;
    const page = request.frame()?.page?.() ?? null;
    const meta = page ? this.metaByPage.get(page) : void 0;
    const pathname = new URL(url).pathname;
    const record = {
      scenarioId: this.activeScenarioId,
      tabId: meta?.tabId ?? null,
      role: meta?.role ?? null,
      method: request.method(),
      url,
      pathname,
      canonical: pathname,
      resourceType: request.resourceType(),
      resourceRole: classifyResource(url, request.resourceType()),
      status: null,
      failed: null,
      responseBytes: null,
      contentLength: null,
      serverRequestId: null,
      startedAt: (/* @__PURE__ */ new Date()).toISOString()
    };
    this.records.push(record);
    allNetworkRecords.push(record);
    this.requestRecords.set(request, record);
  }
  async handleResponse(response) {
    const record = this.requestRecords.get(response.request());
    if (!record) return;
    record.status = response.status();
    const headers = response.headers();
    record.serverRequestId = headers["x-request-id"] ?? null;
    record.contentLength = Number(headers["content-length"] ?? 0) || null;
    try {
      const body = await response.body();
      record.responseBytes = body.length;
    } catch {
    }
  }
  handleFailed(request) {
    const record = this.requestRecords.get(request);
    if (record) record.failed = request.failure()?.errorText ?? "request-failed";
  }
};
async function launchBrowser() {
  const libraryPath = findChromiumLibraryPath();
  const env = { ...process.env };
  if (libraryPath) {
    env.LD_LIBRARY_PATH = `${libraryPath}${path3.delimiter}${process.env.LD_LIBRARY_PATH ?? ""}`;
  }
  const fontConfig = await prepareChromiumFontConfig();
  if (fontConfig) env.FONTCONFIG_FILE = fontConfig;
  return chromium.launch({
    headless: true,
    env,
    args: browserLaunchArgs
  });
}
async function attestBuild(server) {
  const buildInfoPath = path3.join(projectRoot2, "dist", "build-info.json");
  const buildInfo = JSON.parse(await readFile2(buildInfoPath, "utf8"));
  const fileChecks = await Promise.all(
    buildInfo.files.map(async (file) => {
      const buffer = await readFile2(path3.join(projectRoot2, "dist", file.path));
      const sha256 = createHash("sha256").update(buffer).digest("hex");
      return { path: file.path, expectedSha256: file.sha256, actualSha256: sha256, bytes: buffer.length, matches: sha256 === file.sha256 && buffer.length === file.bytes };
    })
  );
  const served = await fetch(`${server.baseUrl}/api/build-info`);
  const servedBuild = await served.json();
  const documentResponse = await fetch(`${server.baseUrl}/`);
  const documentText = await documentResponse.text();
  const servedBuildIdHeader = documentResponse.headers.get("x-build-id");
  const referencedAssets = [...documentText.matchAll(/\/assets\/([^"']+\.(?:js|css))/g)].map((match) => `assets/${match[1]}`);
  const assetChecks = referencedAssets.map((assetPath) => ({
    assetPath,
    listed: buildInfo.files.some((file) => file.path === assetPath),
    servedByBuild: servedBuild.buildId === buildInfo.buildId
  }));
  const generatedSource = await readFile2(path3.join(projectRoot2, "src", "build-info.generated.ts"), "utf8");
  const generatedBuildId = generatedSource.match(/BUILD_ID = "([^"]+)"/)?.[1] ?? null;
  const passed = fileChecks.every((check) => check.matches) && served.ok && servedBuild.buildId === buildInfo.buildId && servedBuildIdHeader === buildInfo.buildId && generatedBuildId === buildInfo.buildId && assetChecks.every((check) => check.listed);
  return {
    passed,
    buildId: buildInfo.buildId,
    sourceFingerprint: buildInfo.sourceFingerprint,
    artifactFingerprint: buildInfo.artifactFingerprint,
    servedBaseUrl: server.baseUrl,
    servedBuildIdHeader,
    servedBuildId: servedBuild.buildId,
    generatedBuildId,
    artifactFileCount: buildInfo.files.length,
    verifiedFileCount: fileChecks.length,
    mismatchedFiles: fileChecks.filter((check) => !check.matches).map((check) => check.path),
    referencedAssets,
    assetChecks,
    hostingMapping: {
      engineeringRoot: projectRoot2,
      builtDirectory: "dist",
      entryDocument: "dist/index.html",
      staticHost: `${server.baseUrl}/`,
      buildManifest: "dist/build-info.json",
      serverEntry: "scripts/server.ts"
    }
  };
}
function buildSpecs(profile, tier, repeatIndex, scenarioId, server) {
  return Array.from({ length: tier }, (_, index) => {
    const role = config.tabRoles[index % config.tabRoles.length].role;
    const tabId = `${profile.id}-r${repeatIndex}-t${tier}-${index + 1}-${role}`;
    return {
      tabId,
      role,
      url: `${server.baseUrl}/?tabId=${encodeURIComponent(tabId)}&scenario=${encodeURIComponent(scenarioId)}&repeat=${repeatIndex}#/${role}`
    };
  });
}
async function waitForFirstReadable(page) {
  const deadline = Date.now() + 3200;
  while (Date.now() < deadline) {
    const value = await page.evaluate(() => window.__WORKBENCH_AUDIT__?.firstReadableMs ?? null);
    if (typeof value === "number" && value > 0) return value;
    await sleep2(40);
  }
  return null;
}
async function inspectReadiness(page) {
  return page.evaluate(() => {
    const text = (selector) => document.querySelector(selector)?.textContent?.trim() ?? null;
    const rect = (element) => {
      if (!element) return null;
      const bounds = element.getBoundingClientRect();
      return { x: bounds.x, y: bounds.y, top: bounds.top, bottom: bounds.bottom, width: bounds.width, height: bounds.height };
    };
    const overview = document.querySelector('[data-testid="critical-overview"]');
    const dockRows = [...document.querySelectorAll('[data-testid="dock-zone-row"]')];
    const itemRows = document.querySelectorAll('[data-testid="batch-item-row"]').length;
    const itemCountText = text('[data-testid="item-count"]');
    const itemCount = Number(itemCountText?.match(/\d+/)?.[0] ?? -1);
    const missing = [];
    if (overview?.getAttribute("data-ready") !== "true") missing.push("overview-ready");
    if (!text('[data-testid="batch-id"]')) missing.push("batch-id");
    const attribution = text('[data-testid="batch-attribution"]');
    if (!attribution || attribution.length < 12) missing.push("batch-attribution");
    if (itemCount < 0) missing.push("item-count");
    if (itemCount === 0 && !document.querySelector('[data-testid="empty-batch-state"]')) missing.push("empty-state");
    if (itemCount > 0 && itemRows === 0) missing.push("item-rows");
    if (dockRows.length === 0) missing.push("dock-rows");
    const buildId = text('[data-testid="build-id"]');
    if (!buildId || buildId === "local-dev") missing.push("build-id");
    const overviewRect = rect(overview);
    if (overviewRect && overviewRect.bottom > window.innerHeight + 4) missing.push("critical-overview-below-fold");
    return {
      ready: missing.length === 0,
      missing,
      batchId: text('[data-testid="batch-id"]'),
      attribution,
      itemCountText,
      itemCount: Number.isFinite(itemCount) ? itemCount : 0,
      itemRowCount: itemRows,
      dockRowCount: dockRows.length,
      buildId,
      overviewBottom: overviewRect?.bottom ?? null,
      viewportHeight: window.innerHeight,
      viewportWidth: window.innerWidth,
      dpr: window.devicePixelRatio
    };
  });
}
async function sampleCount(page) {
  return page.evaluate(() => window.__WORKBENCH_AUDIT__?.samples.length ?? 0);
}
async function waitForNewSample(page, before) {
  await page.waitForFunction((count) => (window.__WORKBENCH_AUDIT__?.samples.length ?? 0) >= count, before + 1, { timeout: 4e3 }).catch(() => void 0);
  const hook = await page.evaluate(() => window.__WORKBENCH_AUDIT__);
  return hook?.samples.at(-1) ?? null;
}
async function inspectBatchDom(page, target) {
  return page.evaluate((batchTarget) => {
    const text = (selector) => document.querySelector(selector)?.textContent?.trim() ?? null;
    return {
      target: batchTarget,
      batchId: text('[data-testid="batch-id"]'),
      count: Number(text('[data-testid="item-count"]')?.match(/\d+/)?.[0] ?? -1),
      empty: Boolean(document.querySelector('[data-testid="empty-batch-state"]')),
      itemRows: document.querySelectorAll('[data-testid="batch-item-row"]').length,
      dockRows: document.querySelectorAll('[data-testid="dock-zone-row"]').length,
      overviewReady: document.querySelector('[data-testid="critical-overview"]')?.getAttribute("data-ready") ?? null
    };
  }, target);
}
async function inspectTraceDom(page, requested) {
  return page.evaluate((packageId) => {
    const events = [...document.querySelectorAll('[data-testid="trace-event"]')];
    return {
      requested: packageId,
      packageId: document.querySelector('[data-testid="track-result-package"]')?.textContent?.trim() ?? null,
      count: events.length,
      seqOrder: events.map((event) => Number(event.getAttribute("data-seq"))),
      firstTime: events[0]?.querySelector(".timeline-time")?.textContent?.trim() ?? null,
      error: document.querySelector('[data-testid="track-error"]')?.textContent?.trim() ?? null
    };
  }, requested);
}
async function inspectDockDom(page) {
  return page.evaluate(() => ({
    output: document.querySelector('[data-testid="dock-refresh-output"]')?.textContent?.trim() ?? null,
    state: document.querySelector("#dock-refresh-state")?.textContent?.trim() ?? null,
    rows: document.querySelectorAll('[data-testid="dock-refresh-row"]').length
  }));
}
async function runTabInteractions(page) {
  const batchTargets = [
    dataset.boundaries.emptyBatchIds[0],
    dataset.boundaries.duplicateBatchPairs[0].batchIds[0],
    dataset.boundaries.emptyBatchIds[1],
    dataset.boundaries.duplicateBatchPairs[1].batchIds[1],
    dataset.boundaries.defaultBatchId
  ];
  const batchChecks = [];
  const select = page.locator('[data-testid="batch-select"]');
  for (const target of batchTargets) {
    const before = await sampleCount(page);
    await select.selectOption(target);
    await waitForNewSample(page, before);
    batchChecks.push(await inspectBatchDom(page, target));
  }
  await page.evaluate(() => {
    window.location.hash = "#/track";
  });
  await page.waitForSelector('[data-testid="track-package-input"]', { timeout: 4e3 });
  const tracePackages = [
    dataset.boundaries.tieTimestampPackageId,
    dataset.boundaries.duplicatePackageIds[1],
    "PKG-00001",
    dataset.boundaries.tieTimestampPackageId
  ];
  const traceChecks = [];
  for (const packageId of tracePackages) {
    const before = await sampleCount(page);
    await page.fill('[data-testid="track-package-input"]', packageId);
    await page.click('[data-testid="track-search"]');
    await waitForNewSample(page, before);
    traceChecks.push(await inspectTraceDom(page, packageId));
  }
  await page.evaluate(() => {
    window.location.hash = "#/dock";
  });
  await page.waitForSelector('[data-testid="dock-refresh"]', { timeout: 4e3 });
  const beforeDock = await sampleCount(page);
  await page.click('[data-testid="dock-refresh"]');
  await waitForNewSample(page, beforeDock);
  const dockCheck = await inspectDockDom(page);
  return { batchChecks, traceChecks, dockCheck };
}
async function runWave(options) {
  const { context, collector, server, profile, tier, repeatIndex, scenarioId, interact } = options;
  const specs = buildSpecs(profile, tier, repeatIndex, scenarioId, server);
  const pages = [];
  const metaByPage = /* @__PURE__ */ new Map();
  const consoleErrorsByTab = /* @__PURE__ */ new Map();
  const pageErrorsByTab = /* @__PURE__ */ new Map();
  const chartReadyByTab = /* @__PURE__ */ new Map();
  const interactionChecksByTab = /* @__PURE__ */ new Map();
  for (const spec of specs) {
    const page = await context.newPage();
    pages.push(page);
    metaByPage.set(page, { tabId: spec.tabId, role: spec.role });
    consoleErrorsByTab.set(spec.tabId, []);
    pageErrorsByTab.set(spec.tabId, []);
    page.on("console", (message) => {
      if (message.type() === "error") consoleErrorsByTab.get(spec.tabId)?.push(message.text());
    });
    page.on("pageerror", (error) => {
      pageErrorsByTab.get(spec.tabId)?.push(error.stack ?? error.message);
    });
  }
  collector.beginWave(scenarioId, metaByPage);
  const startedAt = Date.now();
  await Promise.all(
    pages.map(async (page, index) => {
      await page.goto(specs[index].url, { waitUntil: "commit", timeout: 15e3 });
    })
  );
  const readiness = [];
  const firstReadable = [];
  for (let index = 0; index < pages.length; index += 1) {
    const first = await waitForFirstReadable(pages[index]);
    firstReadable.push(first);
    readiness.push(await inspectReadiness(pages[index]));
  }
  await Promise.all(
    specs.map(async (spec, index) => {
      if (spec.role !== "dashboard") return;
      const ready = await pages[index].waitForSelector('[data-testid="chart-frame"][data-chart-ready="true"]', { timeout: 7e3 }).then(() => true).catch(() => false);
      chartReadyByTab.set(spec.tabId, ready);
    })
  );
  if (interact) {
    const checks = await Promise.all(
      pages.map(async (page, index) => {
        const checks2 = await runTabInteractions(page);
        interactionChecksByTab.set(specs[index].tabId, checks2);
        return checks2;
      })
    );
    void checks;
  }
  await Promise.all(pages.map((page) => page.waitForLoadState("networkidle", { timeout: 5e3 }).catch(() => void 0)));
  await sleep2(600);
  const observations = [];
  for (let index = 0; index < pages.length; index += 1) {
    const page = pages[index];
    const spec = specs[index];
    const hook = await page.evaluate(() => window.__WORKBENCH_AUDIT__ ?? null);
    const rawResources = await page.evaluate(() => {
      const resources = performance.getEntriesByType("resource").map((entry) => {
        const resource = entry;
        return {
          name: resource.name,
          initiatorType: resource.initiatorType,
          startTime: resource.startTime,
          responseEnd: resource.responseEnd,
          transferSize: resource.transferSize,
          encodedBodySize: resource.encodedBodySize,
          decodedBodySize: resource.decodedBodySize
        };
      });
      const navigation = performance.getEntriesByType("navigation")[0];
      if (navigation) {
        resources.push({
          name: navigation.name,
          initiatorType: "navigation",
          startTime: navigation.startTime,
          responseEnd: navigation.responseEnd,
          transferSize: navigation.transferSize,
          encodedBodySize: navigation.encodedBodySize,
          decodedBodySize: navigation.decodedBodySize
        });
      }
      return resources;
    });
    const first = hook?.firstReadableMs ?? firstReadable[index] ?? null;
    const enriched = rawResources.map((entry) => {
      const pathname = new URL(entry.name).pathname;
      const resourceRole = classifyResource(entry.name, entry.initiatorType);
      const bytes = entry.transferSize > 0 ? entry.transferSize : entry.encodedBodySize;
      const phase = first !== null && entry.startTime <= first + 50 ? "first-screen" : resourceRole === "trajectory-result" || resourceRole === "api-dock-refresh" ? "interaction" : "post-first-paint";
      return { ...entry, pathname, resourceRole, bytes, phase };
    });
    const expectedBatch = dataset.boundaries.defaultBatchId;
    const expectedBatchData = dataset.batches.find((batch) => batch.batchId === expectedBatch);
    const readinessInspection = readiness[index];
    const contentMatches = readinessInspection.batchId === expectedBatch && readinessInspection.itemCount === expectedBatchData.items.length && readinessInspection.dockRowCount === expectedBatchData.dockStatus.length && (readinessInspection.attribution ?? "").includes(expectedBatchData.attribution.centerName);
    const forbiddenFirstScreen = enriched.filter(
      (resource) => (resource.resourceRole === "trajectory-result" || resource.resourceRole === "shared-chart-resource") && first !== null && resource.startTime < first
    );
    const samples = hook?.samples ?? [];
    allSamples.push(...samples);
    const observation = {
      tabId: spec.tabId,
      role: spec.role,
      firstReadableMs: hook?.firstReadableMs ?? first,
      readinessPass: readinessInspection.ready,
      missing: readinessInspection.missing,
      batchId: readinessInspection.batchId,
      expectedBatchId: expectedBatch,
      contentMatches,
      itemCount: readinessInspection.itemCount,
      expectedItemCount: expectedBatchData.items.length,
      dockCount: readinessInspection.dockRowCount,
      expectedDockCount: expectedBatchData.dockStatus.length,
      buildId: readinessInspection.buildId,
      firstScreenBytes: enriched.filter((resource) => resource.phase === "first-screen").reduce((sum, resource) => sum + resource.bytes, 0),
      afterFirstScreenBytes: enriched.filter((resource) => resource.phase !== "first-screen").reduce((sum, resource) => sum + resource.bytes, 0),
      forbiddenFirstScreen,
      resources: enriched,
      samples,
      consoleErrors: consoleErrorsByTab.get(spec.tabId) ?? [],
      pageErrors: pageErrorsByTab.get(spec.tabId) ?? []
    };
    observations.push(observation);
    allTabMetrics.push(observation);
  }
  return {
    scenarioId,
    specs,
    pages,
    observations,
    networkRecords: collector.records.filter((record) => record.scenarioId === scenarioId),
    interactionChecksByTab,
    consoleErrorsByTab,
    pageErrorsByTab,
    chartReadyByTab,
    startedAt
  };
}
function stats(values, thresholdP95, thresholdMax) {
  return {
    count: values.length,
    p95Ms: p95(values),
    medianMs: quantile(values, 0.5),
    maxMs: values.length ? Math.max(...values) : 0,
    passP95: p95(values) <= thresholdP95,
    passMax: values.length ? Math.max(...values) <= thresholdMax : false
  };
}
function buildSharedAttribution(observations) {
  const roles = ["shared-batch-core", "shared-chart-resource"];
  return roles.map((resourceRole) => {
    const entries = observations.flatMap(
      (observation) => observation.resources.filter((resource) => resource.resourceRole === resourceRole).map((resource) => ({
        tabId: observation.tabId,
        role: observation.role,
        startTime: resource.startTime,
        bytes: resource.bytes,
        transferSize: resource.transferSize,
        pathname: resource.pathname
      }))
    );
    const groups = /* @__PURE__ */ new Map();
    for (const entry of entries) {
      const group = groups.get(entry.pathname) ?? [];
      group.push(entry);
      groups.set(entry.pathname, group);
    }
    let duplicateRequestCount = 0;
    let duplicateBytes = 0;
    for (const group of groups.values()) {
      duplicateRequestCount += Math.max(0, group.length - 1);
      duplicateBytes += group.slice(1).reduce((sum, entry) => sum + entry.bytes, 0);
    }
    const totalBytes = entries.reduce((sum, entry) => sum + entry.bytes, 0);
    return {
      resourceRole,
      pathname: [...groups.keys()].join(", "),
      requestCount: entries.length,
      sourceTabs: [...new Set(entries.map((entry) => entry.tabId))],
      sourceRoles: [...new Set(entries.map((entry) => entry.role))],
      totalBytes,
      duplicateRequestCount,
      duplicateRequestRatio: entries.length ? duplicateRequestCount / entries.length : 1,
      duplicateByteRatio: totalBytes ? duplicateBytes / totalBytes : 1,
      entries: entries.map(({ tabId, role, startTime, bytes, transferSize }) => ({ tabId, role, startTime, bytes, transferSize }))
    };
  });
}
function evaluateFunctional(wave) {
  const details = [];
  let pass = true;
  for (const spec of wave.specs) {
    const checks = wave.interactionChecksByTab.get(spec.tabId);
    const metric = wave.observations.find((observation) => observation.tabId === spec.tabId);
    if (!checks || !metric) {
      pass = false;
      details.push(`${spec.tabId}: \u7F3A\u5C11\u4EA4\u4E92\u8BB0\u5F55`);
      continue;
    }
    for (const check of checks.batchChecks) {
      const expected = dataset.batches.find((batch) => batch.batchId === check.target);
      const ok = check.batchId === check.target && Boolean(expected) && check.count === (expected?.items.length ?? -1) && check.dockRows === (expected?.dockStatus.length ?? -1) && (check.target === dataset.boundaries.emptyBatchIds[0] || check.target === dataset.boundaries.emptyBatchIds[1] ? check.empty : !check.empty);
      if (!ok) {
        pass = false;
        details.push(`${spec.tabId}: \u6279\u6B21\u5207\u6362 ${check.target} \u4E0E\u8F93\u5165\u4E0D\u4E00\u81F4 ${JSON.stringify(check)}`);
      }
    }
    for (const check of checks.traceChecks) {
      const expectedEvents = dataset.traces[check.requested] ?? [];
      const expectedSeq = expectedEvents.map((event) => event.seq);
      const ok = check.packageId === check.requested && check.count === expectedEvents.length && JSON.stringify(check.seqOrder) === JSON.stringify(expectedSeq) && !check.error;
      if (!ok) {
        pass = false;
        details.push(`${spec.tabId}: \u8F68\u8FF9 ${check.requested} \u7ED3\u679C/\u6392\u5E8F\u4E0D\u4E00\u81F4 actual=${JSON.stringify(check.seqOrder)} expected=${JSON.stringify(expectedSeq)} error=${check.error}`);
      }
      if (check.requested === dataset.boundaries.tieTimestampPackageId) {
        const tiePositions = check.seqOrder.slice(0, 2);
        if (JSON.stringify(tiePositions) !== JSON.stringify(dataset.boundaries.tieEventSeqsDescending)) {
          pass = false;
          details.push(`${spec.tabId}: \u5E76\u5217\u65F6\u95F4\u6233\u987A\u5E8F\u9519\u8BEF ${JSON.stringify(tiePositions)}`);
        }
      }
    }
    const dock = checks.dockCheck;
    if (!dock || dock.rows !== 6 || !dock.output?.includes("\u9010\u5B57\u6BB5\u4E00\u81F4")) {
      pass = false;
      details.push(`${spec.tabId}: \u88C5\u5378\u5237\u65B0\u672A\u8FD4\u56DE\u4E00\u81F4\u7ED3\u679C ${JSON.stringify(dock)}`);
    }
    for (const error of metric.consoleErrors) {
      if (!error.includes("favicon")) {
        pass = false;
        details.push(`${spec.tabId}: console.error ${error}`);
      }
    }
    for (const error of metric.pageErrors) {
      pass = false;
      details.push(`${spec.tabId}: pageerror ${error}`);
    }
  }
  const failedRequests = wave.networkRecords.filter((record) => record.failed || record.status !== null && record.status >= 400);
  if (failedRequests.length > 0) {
    pass = false;
    details.push(`\u7F51\u7EDC\u5931\u8D25/4xx/5xx ${failedRequests.length} \u6761: ${failedRequests.map((record) => `${record.url} ${record.failed ?? record.status}`).join("; ")}`);
  }
  return { pass, details };
}
function summarizeMemory(rounds) {
  const peaks = rounds.map((round) => round.peakRssMiB);
  const peak = Math.max(...peaks);
  const growthAfterThird = rounds.length >= 6 ? rounds[5].peakRssMiB - rounds[2].peakRssMiB : Number.POSITIVE_INFINITY;
  const latePoints = rounds.slice(2).map((round, index) => ({ x: index, y: round.peakRssMiB }));
  const meanX = latePoints.reduce((sum, point) => sum + point.x, 0) / latePoints.length;
  const meanY = latePoints.reduce((sum, point) => sum + point.y, 0) / latePoints.length;
  const numerator = latePoints.reduce((sum, point) => sum + (point.x - meanX) * (point.y - meanY), 0);
  const denominator = latePoints.reduce((sum, point) => sum + (point.x - meanX) ** 2, 0);
  const slope = denominator === 0 ? 0 : numerator / denominator;
  const threshold = config.thresholds.browserProcessPeakMiB;
  const convergencePass = Number.isFinite(growthAfterThird) && growthAfterThird <= config.thresholds.memoryConvergenceGrowthMiB && slope <= 20;
  return {
    rounds,
    peakRssMiB: peak,
    thresholdMiB: threshold,
    peakPass: peak <= threshold,
    growthAfterThirdMiB: growthAfterThird,
    lateSlopeMiBPerRound: slope,
    convergencePass,
    convergenceRule: "\u7B2C4-6\u8F6E\u76F8\u5BF9\u7B2C3\u8F6E\u5CF0\u503C\u589E\u957F <= 64 MiB\uFF0C\u4E14\u7B2C3-6\u8F6E\u7EBF\u6027\u659C\u7387 <= 20 MiB/\u8F6E"
  };
}
function buildScenarioResult(wave, profile, tier, repeatIndex, startedAt, memory) {
  const threshold = config.thresholds;
  const tabMetrics = wave.observations;
  const firstValues = tabMetrics.map((tab) => tab.firstReadableMs).filter((value) => value !== null);
  const firstReadableMaxMs = firstValues.length ? Math.max(...firstValues) : Number.POSITIVE_INFINITY;
  const firstReadableP95Ms = p95(firstValues);
  const firstReadablePass = tabMetrics.length === wave.specs.length && firstValues.length === wave.specs.length && firstReadableMaxMs <= threshold.firstReadableMs;
  const sharedAttribution = buildSharedAttribution(tabMetrics);
  const sharedRequestEntries = sharedAttribution.flatMap((item) => item.entries);
  const duplicateRequestCount = sharedAttribution.reduce((sum, item) => sum + item.duplicateRequestCount, 0);
  const duplicateRequestRatio = sharedRequestEntries.length ? duplicateRequestCount / sharedRequestEntries.length : 1;
  const duplicateByteRatio = sharedAttribution.reduce((sum, item) => sum + item.duplicateByteRatio * item.totalBytes, 0) / Math.max(1, sharedAttribution.reduce((sum, item) => sum + item.totalBytes, 0));
  const forbiddenCount = tabMetrics.reduce((sum, tab) => sum + tab.forbiddenFirstScreen.length, 0);
  const samples = tabMetrics.flatMap((tab) => tab.samples);
  const interactionStats = {
    "batch-switch": stats(samples.filter((sample) => sample.kind === "batch-switch").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs),
    "track-query": stats(samples.filter((sample) => sample.kind === "track-query").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs),
    "dock-refresh": stats(samples.filter((sample) => sample.kind === "dock-refresh").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs),
    "core-interaction": stats(samples.filter((sample) => sample.kind === "batch-switch" || sample.kind === "track-query").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs)
  };
  const functional = evaluateFunctional(wave);
  const duplicatePass = duplicateRequestRatio <= threshold.sharedDuplicateRequestRatio && duplicateByteRatio <= threshold.sharedDuplicateRequestRatio;
  const interactionPass = interactionStats["batch-switch"].passP95 && interactionStats["batch-switch"].passMax && interactionStats["track-query"].passP95 && interactionStats["track-query"].passMax && interactionStats["core-interaction"].passP95 && interactionStats["core-interaction"].passMax;
  const chartReadyCount = [...wave.chartReadyByTab.values()].filter(Boolean).length;
  const dashboardCount = wave.specs.filter((spec) => spec.role === "dashboard").length;
  const chartPass = chartReadyCount === dashboardCount;
  const networkFailureCount = wave.networkRecords.filter((record) => record.failed || record.status !== null && record.status >= 400).length;
  const consoleErrorCount = [...wave.consoleErrorsByTab.values()].flat().filter((error) => !error.includes("favicon")).length + [...wave.pageErrorsByTab.values()].flat().length;
  const conflicts = sharedAttribution.filter((item) => item.requestCount > 1 && item.duplicateRequestCount > 0).map((item) => ({
    type: "duplicate-shared-resource-request",
    resourceRole: item.resourceRole,
    pathname: item.pathname,
    sourceTabs: item.sourceTabs,
    requestCount: item.requestCount,
    duplicateRequestRatio: item.duplicateRequestRatio,
    blocksFirstScreen: false,
    explanation: "\u540C\u4E00\u4F1A\u8BDD\u5185\u534F\u4F5C Broker \u5E94\u53EA\u53D1\u8D77\u4E00\u6B21\u5171\u4EAB\u8BF7\u6C42\uFF1B\u8BE5\u7EC4\u82E5\u51FA\u73B0\u8BF4\u660E\u534F\u8C03\u5931\u6548\uFF0C\u9700\u6309\u6807\u7B7E\u5F52\u5C5E\u6574\u6539\u3002"
  }));
  const failures = [];
  if (!firstReadablePass) failures.push(`\u9996\u5C4F\u53EF\u8BFB max=${firstReadableMaxMs.toFixed(1)}ms \u8D85\u8FC7 ${threshold.firstReadableMs}ms \u6216\u63A2\u9488\u7F3A\u5931`);
  if (forbiddenCount > 0) failures.push(`\u9996\u5C4F\u5305\u542B\u8F68\u8FF9/\u56FE\u8868\u8D44\u6E90 ${forbiddenCount} \u6761`);
  if (!duplicatePass) failures.push(`\u5171\u4EAB\u91CD\u590D\u6BD4\u4F8B request=${duplicateRequestRatio.toFixed(4)} byte=${duplicateByteRatio.toFixed(4)} \u8D85\u8FC7 ${threshold.sharedDuplicateRequestRatio}`);
  if (!interactionPass) failures.push(`\u4EA4\u4E92\u5EF6\u8FDF\u672A\u8FBE\u6807 ${JSON.stringify({ batch: interactionStats["batch-switch"], track: interactionStats["track-query"], core: interactionStats["core-interaction"] })}`);
  if (!functional.pass) failures.push(...functional.details);
  if (!chartPass) failures.push(`\u56FE\u8868\u540E\u7F6E\u52A0\u8F7D\u672A\u5168\u90E8\u5B8C\u6210 ${chartReadyCount}/${dashboardCount}`);
  if (networkFailureCount > 0) failures.push(`\u7F51\u7EDC\u5931\u8D25 ${networkFailureCount} \u6761`);
  if (consoleErrorCount > 0) failures.push(`\u6D4F\u89C8\u5668\u9519\u8BEF ${consoleErrorCount} \u6761`);
  if (memory && (!memory.peakPass || !memory.convergencePass)) failures.push(`\u5185\u5B58\u672A\u8FBE\u6807 peak=${memory.peakRssMiB.toFixed(1)}MiB convergence=${memory.convergencePass}`);
  return {
    scenarioId: wave.scenarioId,
    profileId: profile.id,
    tier,
    repeatIndex,
    startedAt: new Date(startedAt).toISOString(),
    durationMs: Date.now() - startedAt,
    tabCount: wave.specs.length,
    tabMetrics,
    sharedAttribution,
    duplicateRequestRatio,
    duplicateByteRatio,
    firstReadableMaxMs: Number.isFinite(firstReadableMaxMs) ? firstReadableMaxMs : -1,
    firstReadableP95Ms,
    firstReadablePass,
    forbiddenFirstScreenCount: forbiddenCount,
    interactionStats,
    functionalPass: functional.pass,
    functionalDetails: functional.details,
    conflicts,
    conflictDetection: {
      rule: "\u540C\u4E00 canonical \u5171\u4EAB\u8D44\u6E90\u5728\u540C\u8F6E\u591A\u6807\u7B7E\u7F51\u7EDC\u8BB0\u5F55\u4E2D\u88AB\u8BF7\u6C42\u591A\u6B21\u5373\u5217\u4E3A\u51B2\u7A81\uFF1B\u666E\u901A\u5E94\u7528\u58F3\u91CD\u53E0\u4E0D\u8BA1\u4E3A\u5171\u4EAB\u91CD\u590D\u3002",
      sharedResourceGroups: sharedAttribution.length,
      duplicateConflictGroups: conflicts.length,
      overlapAttributionAvailable: true,
      note: "\u6BCF\u6761\u8D44\u6E90\u5747\u5728 network-ledger.jsonl \u4E0E tab-observations.jsonl \u4E2D\u6309 tabId\u3001URL\u3001phase\u3001\u65F6\u95F4\u548C\u5B57\u8282\u5F52\u5C5E\u3002"
    },
    networkFailureCount,
    consoleErrorCount,
    chartReadyTabCount: chartReadyCount,
    pass: failures.length === 0,
    failures,
    memory
  };
}
async function captureWaveScreenshots(wave, prefix) {
  const screenshotDir = path3.join(acceptanceDir, "screenshots");
  await mkdir2(screenshotDir, { recursive: true });
  for (let index = 0; index < wave.pages.length; index += 1) {
    const spec = wave.specs[index];
    if (spec.role !== "dashboard" && wave.pages.length <= 3) continue;
    await wave.pages[index].evaluate(() => window.scrollTo(0, 0)).catch(() => void 0);
    await wave.pages[index].screenshot({ path: path3.join(screenshotDir, `${prefix}-${spec.tabId}.png`), fullPage: false }).catch(() => void 0);
  }
}
async function runOrdinaryScenario(browser, server, profile, tier, repeatIndex) {
  const context = await browser.newContext({
    viewport: profile.viewport,
    deviceScaleFactor: profile.deviceScaleFactor,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: profile.colorScheme,
    ignoreHTTPSErrors: true
  });
  const collector = new ContextNetworkCollector(context);
  const scenarioId = `${profile.id}-t${tier}-r${repeatIndex}`;
  const startedAt = Date.now();
  const wave = await runWave({ context, collector, server, profile, tier, repeatIndex, scenarioId, interact: true });
  await captureWaveScreenshots(wave, scenarioId);
  const result = buildScenarioResult(wave, profile, tier, repeatIndex, startedAt);
  await context.close();
  return result;
}
async function runMemoryProtocol(browser, browserPid, server, profile, repeatIndex) {
  const tier = config.concurrencyTiers[2] ?? 6;
  const context = await browser.newContext({
    viewport: profile.viewport,
    deviceScaleFactor: profile.deviceScaleFactor,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: profile.colorScheme,
    ignoreHTTPSErrors: true
  });
  const collector = new ContextNetworkCollector(context);
  const sampler = new BrowserMemorySampler(() => browserPid);
  sampler.start(150);
  const rounds = [];
  const firstScenarioId = `${profile.id}-t${tier}-r${repeatIndex}-memory-wave1`;
  sampler.beginRound(1);
  const startedAt = Date.now();
  const wave1 = await runWave({ context, collector, server, profile, tier, repeatIndex, scenarioId: firstScenarioId, interact: true });
  await captureWaveScreenshots(wave1, `${profile.id}-t${tier}-r${repeatIndex}-memory-wave1`);
  for (const page of wave1.pages) await page.close().catch(() => void 0);
  await sleep2(1200);
  const firstRound = await sampler.endRound();
  if (firstRound) rounds.push(firstRound);
  for (let round = 2; round <= config.memoryRounds; round += 1) {
    sampler.beginRound(round);
    const scenarioId = `${profile.id}-t${tier}-r${repeatIndex}-memory-wave${round}`;
    const wave = await runWave({ context, collector, server, profile, tier, repeatIndex, scenarioId, interact: false });
    for (const page of wave.pages) await page.close().catch(() => void 0);
    await sleep2(1e3);
    const memoryRound = await sampler.endRound();
    if (memoryRound) rounds.push(memoryRound);
  }
  sampler.stop();
  allMemoryRounds.push(...rounds);
  const memory = summarizeMemory(rounds);
  const scenario = buildScenarioResult(wave1, profile, tier, repeatIndex, startedAt, memory);
  await context.close();
  return { scenario, memory };
}
async function main() {
  await writeJson(path3.join(acceptanceDir, "started.json"), { startedAt: (/* @__PURE__ */ new Date()).toISOString(), args, quick, repeatCount, profiles: profiles.map((profile) => profile.id) });
  const server = await createWorkbenchServer({ shape: { bandwidthMbps: config.profiles[0].bandwidthMbps, rttMs: config.profiles[0].rttMs } });
  buildAttestation = await attestBuild(server);
  await writeJson(path3.join(acceptanceDir, "build-attestation.json"), buildAttestation);
  if (!buildAttestation.passed) {
    await writeJson(path3.join(acceptanceDir, "results.json"), { pass: false, stage: "build-attestation", buildAttestation });
    await server.close();
    throw new Error("\u6784\u5EFA\u4EA7\u7269\u6807\u8BC6\u4E0E\u6258\u7BA1\u6765\u6E90\u6838\u5BF9\u5931\u8D25\uFF0C\u7981\u6B62\u5F00\u59CB\u9A8C\u6536");
  }
  const browser = await launchBrowser();
  const browserCdp = await browser.newBrowserCDPSession();
  const processInfo = await browserCdp.send("SystemInfo.getProcessInfo");
  const browserPid = processInfo.processInfo.find((process2) => process2.type === "browser")?.id ?? processInfo.processInfo[0]?.id ?? null;
  console.log(`BROWSER_PID ${browserPid} processCount=${processInfo.processInfo.length}`);
  const fontConfigPath = await prepareChromiumFontConfig();
  const browserInfo = {
    engine: "Chromium",
    version: browser.version(),
    headless: true,
    launchArgs: browserLaunchArgs,
    chromiumLibraryPath: findChromiumLibraryPath(),
    fontConfigPath,
    bundledChineseFont: path3.join(projectRoot2, "runtime", "fonts", "wqy-microhei.ttc"),
    cdpBrowserPid: browserPid,
    memoryMeasurement: "\u4EE5 CDP SystemInfo \u8FD4\u56DE\u7684 browser \u8FDB\u7A0B\u4E3A\u6839\uFF0C\u679A\u4E3E /proc \u540E\u4EE3\u8FDB\u7A0B\u5E76\u5408\u8BA1 VmRSS/stat RSS\uFF1B\u9010 150ms \u91C7\u6837\u53D6\u6BCF\u8F6E\u5CF0\u503C\u3002",
    processModelNote: "\u540C\u4E00\u6765\u6E90\u5DE5\u4F5C\u53F0\u7684\u516D\u4E2A\u540C\u6E90\u6807\u7B7E\u4F7F\u7528 --process-per-site \u5171\u4EAB\u6E32\u67D3\u8FDB\u7A0B\uFF0C\u4F5C\u4E3A\u503C\u73ED\u5DE5\u4F4D\u6258\u7BA1\u6D4F\u89C8\u5668\u914D\u7F6E\u7684\u4E00\u90E8\u5206\u8BB0\u5F55\u3002"
  };
  await writeJson(path3.join(acceptanceDir, "browser.json"), browserInfo);
  const matrix = [];
  const repeatRuns = [];
  try {
    for (const profile of profiles) {
      server.setShape({ bandwidthMbps: profile.bandwidthMbps, rttMs: profile.rttMs });
      for (const tier of config.concurrencyTiers) {
        if (profile.id === config.profiles[0].id && tier === 6) {
          const primary = await runMemoryProtocol(browser, browserPid, server, profile, 0);
          matrix.push(primary.scenario);
          repeatRuns.push({ repeatIndex: 0, ...primary });
          for (let repeatIndex = 1; repeatIndex < repeatCount; repeatIndex += 1) {
            const repeat = await runMemoryProtocol(browser, browserPid, server, profile, repeatIndex);
            repeatRuns.push({ repeatIndex, ...repeat });
          }
        } else {
          matrix.push(await runOrdinaryScenario(browser, server, profile, tier, 0));
        }
      }
    }
    const repeatability = repeatRuns.map((run) => ({
      repeatIndex: run.repeatIndex,
      firstReadableMaxMs: run.scenario.firstReadableMaxMs,
      duplicateRequestRatio: run.scenario.duplicateRequestRatio,
      interactionP95Ms: run.scenario.interactionStats["core-interaction"].p95Ms,
      interactionMaxMs: run.scenario.interactionStats["core-interaction"].maxMs,
      memoryPeakMiB: run.memory.peakRssMiB,
      memoryConvergencePass: run.memory.convergencePass,
      scenarioPass: run.scenario.pass
    }));
    const spread = (values) => values.length ? Math.max(...values) - Math.min(...values) : 0;
    const repeatStability = {
      runs: repeatability,
      spreads: {
        firstReadableMaxMs: spread(repeatability.map((run) => run.firstReadableMaxMs)),
        duplicateRequestRatio: spread(repeatability.map((run) => run.duplicateRequestRatio)),
        interactionP95Ms: spread(repeatability.map((run) => run.interactionP95Ms)),
        interactionMaxMs: spread(repeatability.map((run) => run.interactionMaxMs)),
        memoryPeakMiB: spread(repeatability.map((run) => run.memoryPeakMiB))
      },
      tolerances: {
        firstReadableMaxMs: config.thresholds.repeatFirstReadableSpreadMs,
        interactionP95Ms: config.thresholds.repeatInteractionP95SpreadMs,
        memoryPeakMiB: config.thresholds.repeatMemoryPeakSpreadMiB
      },
      pass: false
    };
    repeatStability.pass = repeatStability.spreads.firstReadableMaxMs <= config.thresholds.repeatFirstReadableSpreadMs && repeatStability.spreads.interactionP95Ms <= config.thresholds.repeatInteractionP95SpreadMs && repeatStability.spreads.memoryPeakMiB <= config.thresholds.repeatMemoryPeakSpreadMiB && repeatability.every((run) => run.scenarioPass && run.memoryConvergencePass);
    const matrixPass = matrix.every((scenario) => scenario.pass);
    const overallPass = Boolean(buildAttestation.passed && matrixPass && repeatStability.pass);
    const verdict = overallPass ? "FULL_ROLLOUT_ALL_STATION_TIERS" : matrix.some((scenario) => scenario.pass) ? "CONDITIONAL_ROLLOUT_BY_PROFILE" : "BLOCKED_NO_ROLLOUT";
    const results = {
      schema: "sorting-multitab-acceptance/v1",
      generatedAt: (/* @__PURE__ */ new Date()).toISOString(),
      runCommand: "npm run audit",
      quick,
      config,
      browser: browserInfo,
      datasetSummary: dataset.counts,
      boundaries: dataset.boundaries,
      buildAttestation,
      matrix,
      repeatability: repeatStability,
      verdict,
      overallPass,
      conclusion: overallPass ? "\u771F\u5B9E Chromium \u540C\u8F6E\u9A8C\u8BC1\u901A\u8FC7\uFF1A1/3/6 \u6807\u7B7E\u9875\u5728\u4E09\u6863\u7F51\u7EDC\u3001RTT\u3001DPR \u4E0E\u89C6\u53E3\u7EC4\u5408\u4E0B\u9996\u5C4F\u3001\u5171\u4EAB\u4E0B\u8F7D\u3001\u4EA4\u4E92\u3001\u5185\u5B58\u548C\u590D\u73B0\u6027\u5747\u6EE1\u8DB3\u754C\u9650\uFF0C\u53EF\u5168\u91CF\u63A8\u9001\u5168\u90E8\u5DE5\u4F4D\u3002" : "\u5B58\u5728\u672A\u8FBE\u6807\u6863\u4F4D\u6216\u590D\u73B0\u6CE2\u52A8\uFF0C\u9700\u6309 artifacts/acceptance \u4E2D\u7684\u6807\u7B7E\u4E0E\u8D44\u6E90\u5F52\u5C5E\u6574\u6539\u540E\u518D\u88C1\u5B9A\u3002"
    };
    await writeJson(path3.join(acceptanceDir, "results.json"), results);
    await writeJsonl(path3.join(acceptanceDir, "tab-observations.jsonl"), allTabMetrics);
    await writeJsonl(path3.join(acceptanceDir, "network-ledger.jsonl"), allNetworkRecords);
    await writeJsonl(path3.join(acceptanceDir, "interactions.jsonl"), allSamples);
    await writeJsonl(path3.join(acceptanceDir, "memory-rounds.jsonl"), allMemoryRounds);
    await writeJsonl(path3.join(acceptanceDir, "server-access.jsonl"), server.logs);
    await writeJson(path3.join(acceptanceDir, "conflicts.json"), {
      generatedAt: (/* @__PURE__ */ new Date()).toISOString(),
      conflicts: matrix.flatMap((scenario) => scenario.conflicts),
      detection: matrix.map((scenario) => ({ scenarioId: scenario.scenarioId, ...scenario.conflictDetection }))
    });
    console.log(JSON.stringify({ overallPass, verdict, matrixPass, repeatPass: repeatStability.pass, scenarios: matrix.map((scenario) => ({ id: scenario.scenarioId, pass: scenario.pass, failures: scenario.failures, firstMax: scenario.firstReadableMaxMs, dup: scenario.duplicateRequestRatio, p95: scenario.interactionStats["core-interaction"].p95Ms, max: scenario.interactionStats["core-interaction"].maxMs, memory: scenario.memory?.peakRssMiB })) }, null, 2));
  } finally {
    await browser.close().catch(() => void 0);
    await server.close().catch(() => void 0);
  }
}
main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
