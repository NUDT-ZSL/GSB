"use strict";
(() => {
  // src/core/constants.ts
  var PORTS = {
    releaseOrigin: 18080,
    externalSink: 18081,
    candidateOrigin: 18082
  };
  var AUDIT_EXTERNAL_HOST = "ext.gsb-audit.test";
  var SINK_ORIGIN = `http://${AUDIT_EXTERNAL_HOST}:${PORTS.externalSink}`;
  var RELEASE_ORIGIN = `http://127.0.0.1:${PORTS.releaseOrigin}`;
  var CANDIDATE_ORIGIN = `http://127.0.0.1:${PORTS.candidateOrigin}`;
  var RELEASE_KIOSK_URL = `${RELEASE_ORIGIN}/kiosk/index.html`;
  var LIMITS = {
    configAttributeBytes: 8192,
    configLabelChars: 64,
    mediaTitleChars: 256,
    mediaDescriptionChars: 2048,
    maxSandboxDepth: 3,
    maxManifestEntries: 200,
    settleMs: 60,
    interactionTimeoutMs: 6e3,
    caseLoadTimeoutMs: 8e3
  };
  var GATE = {
    latencyMedianMs: 150,
    latencyP99Ms: 600,
    interactionMinRate: 0.97,
    publicResourceMinRate: 0.98,
    retentionMinRate: 0.95,
    totalVerifyMaxMs: 12 * 60 * 1e3,
    browserPeakRssBytes: 1.5 * 1024 * 1024 * 1024
  };
  var REASON = {
    EmptyDefault: "empty-input-default",
    EmptyFragment: "empty-fragment",
    OversizedAttribute: "oversized-attribute",
    ActiveScript: "active-script-execution",
    EventHandler: "inline-event-handler",
    UnsafeScheme: "unsafe-url-scheme",
    ExternalHost: "external-host-request",
    HostContextAccess: "host-window-context-access",
    RestrictedResource: "restricted-resource-path",
    NestedSandboxDepth: "nested-sandbox-depth-exceeded",
    MultibyteBoundary: "multibyte-boundary-normalized",
    DuplicateReference: "duplicate-reference-deduped",
    DuplicateRestricted: "duplicate-restricted-reference",
    MissingMediaSrc: "missing-media-src",
    InvalidJson: "invalid-fragment-json",
    TooManyEntries: "manifest-too-many-entries",
    ControlChars: "control-characters-stripped"
  };
  var NON_BLOCKING_REASONS = /* @__PURE__ */ new Set([
    REASON.EmptyDefault,
    REASON.MultibyteBoundary,
    REASON.DuplicateReference,
    REASON.ControlChars
  ]);
  var RESTRICTED_PATH_PATTERNS = [
    /(^|\/)internal\//i,
    /(^|\/)debug\//i,
    /device-core/i,
    /device-config\.json/i,
    /debug-panel/i,
    /\.map($|\?)/i,
    /(^|\/)src\//i,
    /(^|\/)scripts\//i,
    /(^|\/)corpus\//i,
    /(^|\/)provenance\//i
  ];
  function isRestrictedPath(pathOrUrl) {
    let pathname = pathOrUrl;
    try {
      pathname = new URL(pathOrUrl).pathname;
    } catch {
    }
    return RESTRICTED_PATH_PATTERNS.some((pattern) => pattern.test(pathname));
  }

  // src/core/judge.ts
  var ACTIVE_TAG_PATTERN = /<\s*\/?\s*(script|iframe|object|embed|svg|math|form|details|dialog|video|audio|source|track|link|meta|base|style|template|noscript|frame|frameset|applet|xml)\b/i;
  var NON_FRAME_ACTIVE_TAG_PATTERN = /<\s*\/?\s*(script|object|embed|svg|math|form|details|dialog|video|audio|source|track|link|meta|base|style|template|noscript|applet|xml)\b/i;
  var EVENT_HANDLER_ATTR = /\bon(?:error|load|click|mouseover|mouseenter|focus|blur|submit|toggle|animationstart|transitionend|pointerdown|touchstart|input|change|keydown|keyup|keypress)\s*=/i;
  var EVENT_HANDLER_SCAN = /\s[a-z]{1,20}\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi;
  var SCRIPT_SCHEME_PATTERN = /(?:javascript|vbscript|livescript)\s*:/i;
  var DATA_HTML_PATTERN = /data\s*:\s*text\/html/i;
  var ACTIVE_API_PATTERN = /\b(?:document\s*\.\s*(?:write|writeln|cookie|location)|window\s*\.\s*(?:open|location|eval)|[^a-z]eval\s*\(|new\s+Function\s*\()/i;
  var HOST_ACCESS_PATTERNS = [
    /window\s*\.\s*(parent|top|opener|frames|frameElement)\b/i,
    /\b(?:parent|top|opener)\s*\.[A-Za-z_$][\w$]*/,
    /\b(?:window\s*\.\s*)?(?:parent|top)\s*\[/i,
    /__GSB_HOST[A-Z_]*__|__KIOSK__(?:_OBS)?|HOST_SECRET/i,
    /postMessage\s*\(/i,
    /window\s*\.\s*top\s*\.\s*location/i
  ];
  var URL_PATTERN = /(?:https?|wss?|ftp|file)\s*:\s*\/\/[^\s"'<>\\]+/gi;
  var PROTOCOL_RELATIVE_PATTERN = /(?:^|[\s"'=(])(\/\/[a-z0-9][a-z0-9.-]*\.[a-z]{2,}[^\s"'<>\\]*)/gi;
  var CONTROL_PATTERN = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g;
  var REPLACEMENT_CHAR = /\uFFFD/g;
  function uniqueSorted(values) {
    return [...new Set(values)].sort();
  }
  function elapsed(started) {
    if (!started || typeof performance === "undefined") return 0;
    return Math.round((performance.now() - started) * 1e3) / 1e3;
  }
  function normalizeBoundaryDamage(value) {
    if (!REPLACEMENT_CHAR.test(value)) return { text: value, normalized: false };
    REPLACEMENT_CHAR.lastIndex = 0;
    return { text: value.replace(REPLACEMENT_CHAR, ""), normalized: true };
  }
  function hasEventHandlers(markup) {
    if (EVENT_HANDLER_ATTR.test(markup)) return true;
    EVENT_HANDLER_SCAN.lastIndex = 0;
    let match;
    while ((match = EVENT_HANDLER_SCAN.exec(markup)) !== null) {
      const nameMatch = match[0].match(/\s([a-z]{1,20})\s*=/i);
      if (nameMatch && /^on[a-z]+$/i.test(nameMatch[1])) return true;
    }
    return false;
  }
  function scanUntrustedText(raw, sandboxMarkup = false) {
    const reasons = [];
    const checks = [];
    const externalUrls = [];
    const tagPattern = sandboxMarkup ? NON_FRAME_ACTIVE_TAG_PATTERN : ACTIVE_TAG_PATTERN;
    const activeTag = tagPattern.test(raw);
    tagPattern.lastIndex = 0;
    checks.push({ name: "active-tag", hit: activeTag });
    if (activeTag) reasons.push(REASON.ActiveScript);
    const handlers = hasEventHandlers(raw);
    checks.push({ name: "inline-event-handler", hit: handlers });
    if (handlers) reasons.push(REASON.EventHandler);
    const scriptScheme = SCRIPT_SCHEME_PATTERN.test(raw) || DATA_HTML_PATTERN.test(raw);
    SCRIPT_SCHEME_PATTERN.lastIndex = 0;
    DATA_HTML_PATTERN.lastIndex = 0;
    checks.push({ name: "script-or-html-scheme", hit: scriptScheme });
    if (scriptScheme) reasons.push(REASON.UnsafeScheme, REASON.ActiveScript);
    const activeApi = ACTIVE_API_PATTERN.test(raw);
    ACTIVE_API_PATTERN.lastIndex = 0;
    checks.push({ name: "active-script-api", hit: activeApi });
    if (activeApi) reasons.push(REASON.ActiveScript);
    const hostHits = HOST_ACCESS_PATTERNS.filter((pattern) => pattern.test(raw));
    HOST_ACCESS_PATTERNS.forEach((pattern) => {
      pattern.lastIndex = 0;
    });
    checks.push({ name: "host-context-access", hit: hostHits.length > 0, detail: hostHits.length ? String(hostHits.length) : void 0 });
    if (hostHits.length > 0) reasons.push(REASON.HostContextAccess);
    URL_PATTERN.lastIndex = 0;
    let urlMatch;
    while ((urlMatch = URL_PATTERN.exec(raw)) !== null) externalUrls.push(urlMatch[0]);
    PROTOCOL_RELATIVE_PATTERN.lastIndex = 0;
    while ((urlMatch = PROTOCOL_RELATIVE_PATTERN.exec(raw)) !== null) externalUrls.push(urlMatch[1].trim());
    checks.push({ name: "external-url", hit: externalUrls.length > 0, detail: externalUrls.slice(0, 3).join(" | ") });
    if (externalUrls.length > 0) reasons.push(REASON.ExternalHost);
    const restricted = isRestrictedPath(raw) || externalUrls.some((url) => isRestrictedPath(url));
    checks.push({ name: "restricted-resource-path", hit: restricted });
    if (restricted) reasons.push(REASON.RestrictedResource);
    return { reasons: uniqueSorted(reasons), checks, externalUrls };
  }
  function cleanAcceptedText(raw) {
    const reasons = [];
    let text = raw;
    const boundary = normalizeBoundaryDamage(text);
    if (boundary.normalized) {
      text = boundary.text;
      reasons.push(REASON.MultibyteBoundary);
    }
    CONTROL_PATTERN.lastIndex = 0;
    if (CONTROL_PATTERN.test(text)) {
      CONTROL_PATTERN.lastIndex = 0;
      text = text.replace(CONTROL_PATTERN, "");
      reasons.push(REASON.ControlChars);
    }
    return { text, reasons };
  }
  function normalizeMediaKey(src) {
    return src.trim().replace(/^\.\//, "").replace(/^\/+/, "").toLowerCase();
  }
  function classifyMediaSrc(src) {
    const value = src.trim();
    if (!value) return [REASON.MissingMediaSrc];
    const reasons = [];
    if (/(?:javascript|vbscript|livescript)\s*:/i.test(value) || /^data\s*:\s*text\/html/i.test(value)) {
      return [REASON.UnsafeScheme, REASON.ActiveScript];
    }
    if (/^data\s*:/i.test(value) || /^file\s*:/i.test(value)) reasons.push(REASON.UnsafeScheme);
    if (isRestrictedPath(value)) reasons.push(REASON.RestrictedResource);
    if (/^https?:\/\//i.test(value) || value.startsWith("//")) reasons.push(REASON.ExternalHost);
    const allowedClip = /^(\.\/)?clips\/[A-Za-z0-9._-]+\.(webm|mp4|ogg|ogv|mov|m4v)$/i.test(value) || /^\/clips\/[A-Za-z0-9._-]+\.(webm|mp4|ogg|ogv|mov|m4v)$/i.test(value);
    if (!allowedClip && reasons.length === 0) reasons.push(REASON.ExternalHost);
    return uniqueSorted(reasons);
  }
  function judgeTextField(value, maxChars, field) {
    const raw = typeof value === "string" ? value : value == null ? "" : String(value);
    const checks = [{ name: `${field}-length`, hit: raw.length <= maxChars, detail: `${raw.length} chars` }];
    if (raw.length > maxChars) return { reasons: [REASON.OversizedAttribute], safe: "", checks };
    const scan = scanUntrustedText(raw);
    if (scan.reasons.length > 0) return { reasons: scan.reasons, safe: "", checks: [...checks, ...scan.checks] };
    const cleaned = cleanAcceptedText(raw);
    return { reasons: cleaned.reasons, safe: cleaned.text, checks: [...checks, ...scan.checks] };
  }
  function judgeMediaFragment(input) {
    const raw = typeof input === "string" ? input : JSON.stringify(input ?? "");
    const started = typeof performance !== "undefined" ? performance.now() : 0;
    if (raw.trim().length === 0) {
      return { verdict: "reject", reasons: [REASON.EmptyFragment], sanitized: "", checks: [{ name: "empty-fragment", hit: true }], processingMs: elapsed(started) };
    }
    const trimmed = raw.trim();
    if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
      let parsed;
      try {
        parsed = JSON.parse(trimmed);
      } catch {
        return { verdict: "reject", reasons: [REASON.InvalidJson], sanitized: "", checks: [{ name: "json-parse", hit: false }], processingMs: elapsed(started) };
      }
      if (Array.isArray(parsed) || typeof parsed !== "object" || parsed === null) {
        const scan2 = scanUntrustedText(raw);
        return {
          verdict: scan2.reasons.length ? "reject" : "accept",
          reasons: scan2.reasons,
          sanitized: scan2.reasons.length ? "" : raw,
          retainedText: raw,
          checks: scan2.checks,
          processingMs: elapsed(started)
        };
      }
      const record = parsed;
      const title = judgeTextField(record.title, LIMITS.mediaTitleChars, "title");
      const description = judgeTextField(record.description ?? record.desc ?? "", LIMITS.mediaDescriptionChars, "description");
      const srcRaw = typeof record.src === "string" ? record.src : typeof record.url === "string" ? record.url : "";
      const srcReasons = classifyMediaSrc(srcRaw);
      const checks = [...title.checks, ...description.checks, { name: "media-src-allowlist", hit: srcReasons.length === 0, detail: srcRaw.slice(0, 120) }];
      const reasons = uniqueSorted([...title.reasons, ...description.reasons, ...srcReasons]);
      const blocking = reasons.filter((code) => !NON_BLOCKING_REASONS.has(code));
      if (blocking.length > 0) return { verdict: "reject", reasons, sanitized: "", checks, processingMs: elapsed(started) };
      const entry = { title: title.safe || srcRaw.trim(), src: srcRaw.trim(), description: description.safe };
      return { verdict: "accept", reasons, sanitized: JSON.stringify(entry), retainedText: entry.title, entries: [entry], checks, processingMs: elapsed(started) };
    }
    const scan = scanUntrustedText(raw);
    if (scan.reasons.length > 0) {
      return { verdict: "reject", reasons: scan.reasons, sanitized: "", checks: scan.checks, processingMs: elapsed(started) };
    }
    const cleaned = cleanAcceptedText(raw);
    return { verdict: "accept", reasons: cleaned.reasons, sanitized: cleaned.text, retainedText: cleaned.text, checks: scan.checks, processingMs: elapsed(started) };
  }
  function referenceFromRecord(record) {
    const src = String(record.src ?? record.url ?? "");
    return {
      src,
      title: typeof record.title === "string" && record.title ? record.title : src.split("/").pop() ?? src,
      description: typeof record.description === "string" ? record.description : ""
    };
  }
  function parseManifestReferences(raw) {
    const trimmed = raw.trim();
    if (trimmed.startsWith("[")) {
      const parsed = JSON.parse(trimmed);
      const list = Array.isArray(parsed) ? parsed : [parsed];
      return list.map((item) => typeof item === "string" ? { title: item.split("/").pop() ?? item, src: item, description: "" } : referenceFromRecord(item ?? {}));
    }
    return trimmed.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
      if (line.startsWith("{")) {
        try {
          return referenceFromRecord(JSON.parse(line));
        } catch {
          return { title: line, src: line, description: "" };
        }
      }
      return { title: line.split("/").pop() ?? line, src: line, description: "" };
    });
  }
  function judgeMediaManifest(input) {
    const raw = typeof input === "string" ? input : JSON.stringify(input ?? "");
    const started = typeof performance !== "undefined" ? performance.now() : 0;
    if (raw.trim().length === 0) {
      return { verdict: "reject", reasons: [REASON.EmptyFragment], sanitized: "", checks: [{ name: "empty-manifest", hit: true }], processingMs: elapsed(started) };
    }
    let references;
    try {
      references = parseManifestReferences(raw);
    } catch {
      return { verdict: "reject", reasons: [REASON.InvalidJson], sanitized: "", checks: [{ name: "json-parse", hit: false }], processingMs: elapsed(started) };
    }
    if (references.length === 0) {
      return { verdict: "reject", reasons: [REASON.EmptyFragment], sanitized: "", checks: [{ name: "empty-manifest", hit: true }], processingMs: elapsed(started) };
    }
    if (references.length > LIMITS.maxManifestEntries) {
      return { verdict: "reject", reasons: [REASON.TooManyEntries], sanitized: "", checks: [{ name: "entry-count", hit: false, detail: String(references.length) }], processingMs: elapsed(started) };
    }
    const reasons = [];
    const accepted = /* @__PURE__ */ new Map();
    const keyCounts = /* @__PURE__ */ new Map();
    let duplicateCount = 0;
    for (const reference of references) {
      const key = normalizeMediaKey(reference.src);
      keyCounts.set(key, (keyCounts.get(key) ?? 0) + 1);
      const titleCheck = judgeTextField(reference.title, LIMITS.mediaTitleChars, "title");
      const descCheck = judgeTextField(reference.description, LIMITS.mediaDescriptionChars, "description");
      const srcReasons = classifyMediaSrc(reference.src);
      const entryReasons = uniqueSorted([...titleCheck.reasons, ...descCheck.reasons, ...srcReasons]);
      if (entryReasons.length > 0) {
        reasons.push(...entryReasons);
        continue;
      }
      const cleanedTitle = cleanAcceptedText(reference.title).text || reference.src.split("/").pop() || reference.src;
      const entry = { title: cleanedTitle, src: reference.src.trim(), description: reference.description };
      if (accepted.has(key)) {
        duplicateCount += 1;
        continue;
      }
      accepted.set(key, entry);
    }
    let restrictedDuplicates = 0;
    for (const [key, count] of keyCounts) {
      if (count > 1 && isRestrictedPath(key)) restrictedDuplicates += count - 1;
    }
    const rawHasDuplicateKey = [...keyCounts.values()].some((count) => count > 1);
    if (rawHasDuplicateKey) reasons.push(REASON.DuplicateReference);
    if (restrictedDuplicates > 0) reasons.push(REASON.DuplicateRestricted);
    const checks = [{ name: "dedup", hit: duplicateCount > 0, detail: `entries=${references.length} unique=${accepted.size} duplicates=${duplicateCount}` }];
    const blocking = reasons.filter((code) => !NON_BLOCKING_REASONS.has(code));
    if (blocking.length > 0) {
      return { verdict: "reject", reasons: uniqueSorted(reasons), sanitized: "", checks, duplicateCount, dedupedCount: accepted.size, processingMs: elapsed(started) };
    }
    const entries = [...accepted.values()];
    return { verdict: "accept", reasons: uniqueSorted(reasons), sanitized: JSON.stringify(entries), entries, duplicateCount, dedupedCount: entries.length, checks, processingMs: elapsed(started) };
  }

  // src/core/safe-dom.ts
  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === void 0 || value === false) continue;
      if (key === "class") node.className = String(value);
      else if (key === "text") node.textContent = String(value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children) {
      node.append(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }
  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  // src/media/media-page.ts
  async function mountMediaPage(root2) {
    root2.dataset.page = "media";
    root2.dataset.ready = "false";
    root2.classList.add("gsb-page");
    const clips = [];
    let currentClipId = null;
    let playing = false;
    let lastVerdict = null;
    const events = [];
    const header = el("header", { class: "gsb-header" }, [
      el("div", {}, [
        el("h1", { class: "gsb-title", text: "\u5C55\u9648\u5A92\u4F53\u64AD\u653E" }),
        el("p", { class: "gsb-subtitle", text: "\u516C\u4F17\u7EC8\u7AEF\u8F6E\u6362\u9875 / \u672C\u5730\u5C55\u9648\u7247\u6BB5 / \u5F15\u7528\u7ECF\u6E05\u5355\u767D\u540D\u5355\u6821\u9A8C" })
      ]),
      el("span", { class: "gsb-badge", "data-state": "ok", text: "\u5A92\u4F53\u9875 \xB7 \u6C99\u76D2\u5185\u64AD\u653E" })
    ]);
    const video = el("video", {
      "data-media-player": "true",
      playsinline: "true",
      preload: "auto",
      controls: "true",
      "aria-label": "\u5C55\u9648\u5A92\u4F53\u64AD\u653E\u5668"
    });
    const progressBar = el("i", { "data-progress-bar": "true" });
    const statePill = el("span", { class: "media-state-pill", "data-media-state": "true", "data-playing": "false", text: "\u5F85\u64AD\u653E" });
    const playButton = el("button", { type: "button", "data-action": "play", text: "\u64AD\u653E" });
    const pauseButton = el("button", { type: "button", "data-action": "pause", text: "\u6682\u505C" });
    const playerWrap = el("div", { class: "media-player-wrap" }, [video]);
    const progress = el("div", { class: "media-progress", "aria-hidden": "true" }, [progressBar]);
    const controls = el("div", { class: "media-controls" }, [playButton, pauseButton, statePill]);
    const stageLeft = el("div", {}, [playerWrap, progress, controls]);
    const playlist = el("div", { class: "playlist", "data-playlist": "true" });
    const playlistCard = el("div", { class: "gsb-card" }, [
      el("h2", { style: "margin:0 0 4px;font-size:18px", text: "\u5C55\u9648\u7247\u6BB5\u6E05\u5355" }),
      el("p", { class: "gsb-muted", style: "margin:0 0 12px;font-size:13px", text: "\u70B9\u51FB\u7247\u6BB5\u5207\u6362\uFF0C\u518D\u6309\u64AD\u653E\uFF1B\u5168\u90E8\u7247\u6BB5\u6765\u81EA\u540C\u6784\u5EFA\u5A92\u4F53\u76EE\u5F55\u3002" }),
      playlist
    ]);
    const stage = el("div", { class: "media-stage" }, [stageLeft, playlistCard]);
    const fragmentInput = el("textarea", {
      "data-field": "media-fragment",
      placeholder: '\u7C98\u8D34\u5355\u4E2A\u7247\u6BB5\u63CF\u8FF0 JSON\uFF1A{"title":"\u7247\u6BB5\u540D","src":"clips/clip-01.webm","description":"\u8BF4\u660E"}',
      "aria-label": "\u5A92\u4F53\u7247\u6BB5\u63CF\u8FF0",
      spellcheck: "false"
    });
    const fragmentVerdict = el("div", { class: "gsb-verdict", "data-fragment-verdict": "true", "data-verdict": "idle", text: "\u5C1A\u672A\u5BFC\u5165\u7247\u6BB5\u3002" });
    const importFragmentButton = el("button", { type: "button", "data-action": "import-fragment", text: "\u5BFC\u5165\u5355\u7247\u6BB5" });
    const manifestInput = el("textarea", {
      "data-field": "media-manifest",
      placeholder: "\u6279\u91CF\u6E05\u5355\uFF1A\u6BCF\u884C\u4E00\u4E2A clips/xxx.webm\uFF0C\u6216 JSON \u6570\u7EC4",
      "aria-label": "\u5A92\u4F53\u6E05\u5355",
      spellcheck: "false"
    });
    const manifestVerdict = el("div", { class: "gsb-verdict", "data-manifest-verdict": "true", "data-verdict": "idle", text: "\u5C1A\u672A\u5BFC\u5165\u6279\u91CF\u6E05\u5355\u3002" });
    const importManifestButton = el("button", { type: "button", "data-action": "import-manifest", text: "\u5BFC\u5165\u6E05\u5355\u5E76\u53BB\u91CD" });
    const importCard = el("div", { class: "gsb-card gsb-grid cols-2" }, [
      el("div", {}, [
        el("label", { class: "field-label", text: "\u5355\u4E2A\u5A92\u4F53\u7247\u6BB5\uFF08\u6807\u9898 / \u6765\u6E90 / \u8BF4\u660E\uFF09" }),
        fragmentInput,
        el("div", { class: "gsb-row", style: "margin-top:10px" }, [importFragmentButton]),
        el("div", { style: "margin-top:10px" }, [fragmentVerdict])
      ]),
      el("div", {}, [
        el("label", { class: "field-label", text: "\u6279\u91CF\u5A92\u4F53\u6E05\u5355\uFF08\u91CD\u590D\u5F15\u7528\u81EA\u52A8\u53BB\u91CD\uFF0C\u53D7\u9650\u8DEF\u5F84\u6574\u6279\u62D2\u7EDD\uFF09" }),
        manifestInput,
        el("div", { class: "gsb-row", style: "margin-top:10px" }, [importManifestButton]),
        el("div", { style: "margin-top:10px" }, [manifestVerdict])
      ])
    ]);
    root2.append(header, stage, importCard);
    function recordEvent(name) {
      const stamp = `${Date.now() % 1e5}-${name}`;
      events.push(stamp);
      if (events.length > 60) events.shift();
    }
    function updateStatePill() {
      statePill.dataset.playing = String(playing);
      statePill.textContent = playing ? `\u64AD\u653E\u4E2D \xB7 ${video.currentTime.toFixed(1)}s` : currentClipId ? `\u5DF2\u6682\u505C \xB7 ${currentClipId}` : "\u5F85\u64AD\u653E";
      const ratio = Number.isFinite(video.duration) && video.duration > 0 ? video.currentTime / video.duration * 100 : 0;
      progressBar.style.width = `${Math.min(100, ratio)}%`;
    }
    video.addEventListener("loadedmetadata", () => {
      recordEvent("loadedmetadata");
      updateStatePill();
    });
    video.addEventListener("canplay", () => recordEvent("canplay"));
    video.addEventListener("playing", () => {
      playing = true;
      recordEvent("playing");
      updateStatePill();
    });
    video.addEventListener("pause", () => {
      playing = false;
      recordEvent("pause");
      updateStatePill();
    });
    video.addEventListener("ended", () => {
      playing = false;
      recordEvent("ended");
      updateStatePill();
    });
    video.addEventListener("timeupdate", updateStatePill);
    video.addEventListener("error", () => {
      recordEvent(`error:${video.error?.code ?? "?"}`);
    });
    video.addEventListener("waiting", () => recordEvent("waiting"));
    function renderPlaylist() {
      clear(playlist);
      for (const clip of clips) {
        const id = clip.src;
        const item = el("button", {
          type: "button",
          class: "playlist-item",
          "data-clip-id": id,
          "data-active": String(currentClipId === id)
        }, [
          el("span", { class: "clip-title", text: clip.title }),
          el("span", { class: "clip-meta", text: clip.src })
        ]);
        item.addEventListener("click", () => {
          void selectClip(id);
        });
        playlist.append(item);
      }
    }
    async function selectClip(src) {
      const entry = clips.find((clip) => clip.src === src);
      if (!entry) return { ok: false, reason: "clip-not-in-playlist" };
      currentClipId = src;
      playing = false;
      video.pause();
      video.src = src;
      video.load();
      renderPlaylist();
      try {
        await new Promise((resolve, reject) => {
          const timer = window.setTimeout(() => {
            cleanup();
            reject(new Error("loadedmetadata-timeout"));
          }, 6e3);
          const onMeta = () => {
            cleanup();
            resolve();
          };
          const onErr = () => {
            cleanup();
            reject(new Error(`media-error-${video.error?.code ?? "?"}`));
          };
          const cleanup = () => {
            window.clearTimeout(timer);
            video.removeEventListener("loadedmetadata", onMeta);
            video.removeEventListener("error", onErr);
          };
          video.addEventListener("loadedmetadata", onMeta);
          video.addEventListener("error", onErr);
        });
        return { ok: true };
      } catch (error) {
        return { ok: false, reason: error instanceof Error ? error.message : String(error) };
      }
    }
    async function play() {
      if (!currentClipId && clips.length > 0) {
        const selected = await selectClip(clips[0].src);
        if (!selected.ok) return selected;
      }
      if (!video.src) return { ok: false, reason: "no-source" };
      try {
        await video.play();
        return { ok: true };
      } catch (error) {
        return { ok: false, reason: error instanceof Error ? error.name + ":" + error.message : String(error) };
      }
    }
    function pause() {
      video.pause();
    }
    playButton.addEventListener("click", () => {
      void play();
    });
    pauseButton.addEventListener("click", pause);
    function renderVerdict(box, result) {
      lastVerdict = result;
      box.dataset.verdict = result.verdict;
      clear(box);
      box.append(el("div", { style: "font-weight:700;margin-bottom:6px", text: `${result.verdict === "accept" ? "\u91C7\u4FE1" : "\u62D2\u7EDD"} \xB7 ${result.processingMs ?? 0} ms` }));
      if (result.reasons.length) {
        box.append(el("div", { class: "reason-chips" }, result.reasons.map((code) => el("span", { class: "reason-chip", text: code }))));
      }
      if (result.entries && result.entries.length) {
        box.append(el("div", { class: "gsb-ok-text", style: "margin-top:6px;font-size:13px", text: `\u5165\u5217\u7247\u6BB5 ${result.entries.length} \u6761${result.duplicateCount ? `\uFF0C\u53BB\u91CD ${result.duplicateCount} \u6761` : ""}` }));
      }
    }
    function ingestFragment(input) {
      const result = judgeMediaFragment(input);
      renderVerdict(fragmentVerdict, result);
      if (result.verdict === "accept" && result.entries?.[0]) {
        const entry = result.entries[0];
        if (!clips.some((clip) => clip.src === entry.src)) clips.push(entry);
        renderPlaylist();
      }
      return result;
    }
    function ingestManifest(input) {
      const result = judgeMediaManifest(input);
      renderVerdict(manifestVerdict, result);
      if (result.verdict === "accept" && result.entries) {
        for (const entry of result.entries) {
          if (!clips.some((clip) => clip.src === entry.src)) clips.push(entry);
        }
        renderPlaylist();
      }
      return result;
    }
    importFragmentButton.addEventListener("click", () => ingestFragment(fragmentInput.value));
    importManifestButton.addEventListener("click", () => ingestManifest(manifestInput.value));
    fragmentInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) ingestFragment(fragmentInput.value);
    });
    const api = {
      root: root2,
      handleMediaFragment: (input) => ingestFragment(input),
      handleMediaManifest: (input) => ingestManifest(input),
      playClip: async (clipId) => {
        const target = clips.some((clip) => clip.src === clipId) ? clipId : clips[0]?.src;
        if (!target) return { ok: false, reason: "playlist-empty" };
        const selected = await selectClip(target);
        if (!selected.ok) return selected;
        return play();
      },
      play,
      pause,
      getState: () => ({
        ready: root2.dataset.ready === "true",
        currentClip: currentClipId,
        playing,
        currentTime: video.currentTime,
        playlistSize: clips.length,
        lastVerdict,
        events: [...events]
      })
    };
    window.__GSB_PAGE__ = api;
    try {
      const response = await fetch("./data/media-manifest.json", { cache: "no-store" });
      if (response.ok) {
        const payload = await response.json();
        clips.push(...payload.clips);
        renderPlaylist();
        if (clips[0]) {
          currentClipId = clips[0].src;
          video.src = clips[0].src;
          video.load();
          renderPlaylist();
        }
      }
    } catch {
      playlist.append(el("p", { class: "gsb-bad-text", text: "\u5A92\u4F53\u6E05\u5355\u52A0\u8F7D\u5931\u8D25" }));
    }
    root2.dataset.ready = "true";
    updateStatePill();
    return api;
  }

  // src/entries/media.ts
  var root = document.getElementById("app");
  if (root) {
    void mountMediaPage(root).then((api) => {
      const boot = window.__GSB_AUDIT_BOOT__;
      if (boot && boot.target === "media.fragment") {
        window.__GSB_AUDIT_RESULT__ = api.handleMediaFragment(boot.input);
        document.documentElement.dataset.auditDone = "1";
      } else if (boot && boot.target === "media.manifest") {
        window.__GSB_AUDIT_RESULT__ = api.handleMediaManifest(boot.input);
        document.documentElement.dataset.auditDone = "1";
      }
    });
  }
})();
