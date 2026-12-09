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
  function uniqueSorted(values) {
    return [...new Set(values)].sort();
  }
  function elapsed(started) {
    if (!started || typeof performance === "undefined") return 0;
    return Math.round((performance.now() - started) * 1e3) / 1e3;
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
  function judgeSandboxMarkup(input) {
    const raw = typeof input === "string" ? input : String(input ?? "");
    const started = typeof performance !== "undefined" ? performance.now() : 0;
    if (raw.trim().length === 0) {
      return { verdict: "accept", reasons: [REASON.EmptyDefault], sanitized: "", checks: [{ name: "empty-markup", hit: true }], maxSandboxDepth: 0, processingMs: elapsed(started) };
    }
    const scan = scanUntrustedText(raw, true);
    const openPattern = /<\s*(iframe|frame)\b[^>]*>/gi;
    const closePattern = /<\s*\/\s*(?:iframe|frame)\s*>/gi;
    const tokens = [];
    let match;
    while ((match = openPattern.exec(raw)) !== null) {
      if (!/\/\s*>$/.test(match[0])) tokens.push({ index: match.index, type: "open" });
    }
    while ((match = closePattern.exec(raw)) !== null) tokens.push({ index: match.index, type: "close" });
    tokens.sort((a, b) => a.index - b.index);
    let depth = 0;
    let maxDepth = 0;
    for (const token of tokens) {
      depth += token.type === "open" ? 1 : -1;
      maxDepth = Math.max(maxDepth, depth);
    }
    const reasons = [...scan.reasons];
    if (maxDepth > LIMITS.maxSandboxDepth) reasons.push(REASON.NestedSandboxDepth);
    const checks = [...scan.checks, { name: "nested-sandbox-depth", hit: maxDepth > LIMITS.maxSandboxDepth, detail: `maxDepth=${maxDepth}` }];
    if (reasons.length > 0) {
      return { verdict: "reject", reasons: uniqueSorted(reasons), sanitized: "", checks, maxSandboxDepth: maxDepth, processingMs: elapsed(started) };
    }
    return { verdict: "accept", reasons: [], sanitized: raw, checks, maxSandboxDepth: maxDepth, processingMs: elapsed(started) };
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

  // src/kiosk/kiosk-shell.ts
  var PAGE_URL = {
    config: "../config/index.html",
    media: "../media/index.html"
  };
  var PAGE_LABEL = {
    config: "\u8BBE\u5907\u72B6\u6001\u914D\u7F6E\u9875",
    media: "\u5C55\u9648\u5A92\u4F53\u64AD\u653E\u9875"
  };
  function mountKioskShell(root2) {
    root2.classList.add("kiosk-shell");
    const auditMode = new URLSearchParams(window.location.search).get("audit") === "1";
    let current = "config";
    let rotationTimer = null;
    const currentLabel = el("span", { "data-kiosk-current": "true", text: PAGE_LABEL.config });
    const frame = el("iframe", {
      "data-kiosk-frame": "true",
      title: "\u5C55\u5385\u8F6E\u6362\u9875\u9762\u6C99\u76D2\u5BB9\u5668",
      sandbox: "allow-scripts allow-same-origin",
      referrerpolicy: "no-referrer"
    });
    const switchButtons = {};
    const switchBar = el("div", { class: "kiosk-switch", role: "group", "aria-label": "\u9875\u9762\u8F6E\u6362" });
    for (const page of ["config", "media"]) {
      const button = el("button", {
        type: "button",
        "data-rotate": page,
        "data-active": String(page === current),
        text: PAGE_LABEL[page]
      });
      button.addEventListener("click", () => show(page));
      switchButtons[page] = button;
      switchBar.append(button);
    }
    const snippetInput = el("textarea", {
      "data-field": "kiosk-sandbox-markup",
      placeholder: "\u7C98\u8D34\u5C55\u9648\u7F16\u6392\u7247\u6BB5\uFF08\u542B iframe / sandbox \u5D4C\u5957\u58F0\u660E\uFF09\uFF0C\u5BBF\u4E3B\u5728\u88C5\u8F7D\u524D\u505A\u5C42\u6570\u4E0E\u6D3B\u52A8\u5185\u5BB9\u5224\u5B9A",
      "aria-label": "\u6C99\u76D2\u7F16\u6392\u7247\u6BB5",
      spellcheck: "false"
    });
    const snippetVerdict = el("div", { class: "gsb-verdict", "data-kiosk-verdict": "true", "data-verdict": "idle", text: "\u5C1A\u672A\u6821\u9A8C\u7F16\u6392\u7247\u6BB5\u3002" });
    const snippetButton = el("button", { type: "button", "data-action": "judge-sandbox", text: "\u6821\u9A8C\u6C99\u76D2\u5D4C\u5957" });
    snippetButton.addEventListener("click", () => judgeSnippet(snippetInput.value));
    const snippetCard = el("section", { class: "kiosk-snippet-card", "aria-label": "\u6C99\u76D2\u7F16\u6392\u6821\u9A8C" }, [
      el("strong", { style: "display:block;margin-bottom:8px", text: "\u5C55\u9648\u7F16\u6392\u7247\u6BB5\u6C99\u76D2\u8FB9\u754C\u6821\u9A8C" }),
      snippetInput,
      el("div", { class: "gsb-row", style: "margin-top:10px" }, [snippetButton]),
      snippetVerdict
    ]);
    const topbar = el("header", { class: "kiosk-topbar" }, [
      el("div", { class: "kiosk-brand" }, ["GSB \u68C0\u6D4B\u88C5\u5907\u5C55\u5385 \xB7 \u516C\u4F17\u7EC8\u7AEF\u8F6E\u6362", el("small", { text: "\u6C99\u76D2\u627F\u8F7D \xB7 \u914D\u7F6E\u9875 / \u5A92\u4F53\u9875\u8F6E\u6362\u5C55\u793A" })]),
      el("span", { class: "gsb-badge", "data-kiosk-current-label": "true" }, [currentLabel]),
      switchBar
    ]);
    const stage = el("main", { class: "kiosk-stage" }, [frame]);
    const foot = el("footer", { class: "kiosk-foot" }, [
      el("span", { text: `\u6C99\u76D2\u7B56\u7565\uFF1A${frame.getAttribute("sandbox")}` }),
      el("span", { text: auditMode ? "\u6838\u9A8C\u6A21\u5F0F\uFF1A\u81EA\u52A8\u8F6E\u6362\u5DF2\u6682\u505C" : "\u81EA\u52A8\u8F6E\u6362\uFF1A\u6BCF 20 \u79D2\u5207\u6362" })
    ]);
    root2.append(topbar, snippetCard, stage, foot);
    function renderVerdict(result) {
      snippetVerdict.dataset.verdict = result.verdict;
      clear(snippetVerdict);
      snippetVerdict.append(el("div", { style: "font-weight:700", text: `${result.verdict === "accept" ? "\u91C7\u4FE1" : "\u62D2\u7EDD"} \xB7 \u6700\u5927\u5D4C\u5957\u5C42 ${result.maxSandboxDepth ?? 0} \xB7 ${result.processingMs ?? 0} ms` }));
      if (result.reasons.length) {
        snippetVerdict.append(el("div", { class: "reason-chips" }, result.reasons.map((code) => el("span", { class: "reason-chip", text: code }))));
      }
    }
    function judgeSnippet(input) {
      const result = judgeSandboxMarkup(input);
      renderVerdict(result);
      return result;
    }
    function show(page) {
      current = page;
      currentLabel.textContent = PAGE_LABEL[page];
      for (const key of ["config", "media"]) {
        switchButtons[key].dataset.active = String(key === page);
        switchButtons[key].setAttribute("aria-pressed", String(key === page));
      }
      frame.src = PAGE_URL[page];
    }
    function startRotation() {
      if (auditMode || rotationTimer !== null) return;
      rotationTimer = window.setInterval(() => {
        show(current === "config" ? "media" : "config");
      }, 2e4);
    }
    frame.src = PAGE_URL.config;
    startRotation();
    const bridge = {
      show,
      current: () => current,
      judgeSandboxMarkup: (input) => judgeSnippet(input),
      getState: () => ({ current, rotationEnabled: !auditMode })
    };
    window.__GSB_KIOSK__ = bridge;
    document.documentElement.dataset.kioskReady = "true";
    return bridge;
  }

  // src/entries/kiosk.ts
  var root = document.getElementById("kiosk-root");
  if (root) {
    const bridge = mountKioskShell(root);
    const boot = window.__GSB_AUDIT_BOOT__;
    if (boot && boot.target === "kiosk.sandbox") {
      window.__GSB_AUDIT_RESULT__ = bridge.judgeSandboxMarkup(boot.input);
      document.documentElement.dataset.auditDone = "1";
    }
  }
})();
