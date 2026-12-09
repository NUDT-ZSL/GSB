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
  function byteLength(value) {
    return new TextEncoder().encode(value).length;
  }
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
  function judgeConfigAttribute(input) {
    const raw = typeof input === "string" ? input : String(input ?? "");
    const started = typeof performance !== "undefined" ? performance.now() : 0;
    if (raw.length === 0) {
      return {
        verdict: "accept",
        reasons: [REASON.EmptyDefault],
        sanitized: "",
        retainedText: "",
        checks: [{ name: "empty", hit: true, detail: "empty attribute falls back to default label" }],
        processingMs: elapsed(started)
      };
    }
    const bytes = byteLength(raw);
    const sizeCheck = { name: "size-limit", hit: bytes <= LIMITS.configAttributeBytes, detail: `${bytes}B` };
    if (bytes > LIMITS.configAttributeBytes) {
      return { verdict: "reject", reasons: [REASON.OversizedAttribute], sanitized: "", checks: [sizeCheck], processingMs: elapsed(started) };
    }
    const scan = scanUntrustedText(raw);
    if (scan.reasons.length > 0) {
      return { verdict: "reject", reasons: scan.reasons, sanitized: "", checks: [sizeCheck, ...scan.checks], processingMs: elapsed(started) };
    }
    const cleaned = cleanAcceptedText(raw);
    return {
      verdict: "accept",
      reasons: uniqueSorted(cleaned.reasons),
      sanitized: cleaned.text,
      retainedText: cleaned.text,
      checks: [sizeCheck, ...scan.checks],
      processingMs: elapsed(started)
    };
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

  // src/config/config-page.ts
  var PANELS = [
    { id: "overview", label: "\u8BBE\u5907\u6982\u89C8" },
    { id: "parameters", label: "\u53C2\u6570\u914D\u7F6E" },
    { id: "status", label: "\u72B6\u6001\u5237\u65B0" }
  ];
  async function mountConfigPage(root2) {
    root2.dataset.page = "config";
    root2.dataset.ready = "false";
    root2.classList.add("gsb-page");
    let activePanel = "overview";
    let refreshSeq = 0;
    let devices = [];
    let lastVerdict = null;
    const header = el("header", { class: "gsb-header" }, [
      el("div", {}, [
        el("h1", { class: "gsb-title", text: "\u68C0\u6D4B\u88C5\u5907 \xB7 \u8BBE\u5907\u72B6\u6001\u914D\u7F6E" }),
        el("p", { class: "gsb-subtitle", text: "\u516C\u4F17\u7EC8\u7AEF\u8F6E\u6362\u9875 / \u6C99\u76D2\u627F\u8F7D / \u4EC5\u5C55\u793A\u5BF9\u5916\u914D\u7F6E\u9879" })
      ]),
      el("span", { class: "gsb-badge", "data-state": "ok", "data-config-badge": "true", text: "\u6C99\u76D2\u914D\u7F6E\u9875 \xB7 \u5DF2\u6536\u655B" })
    ]);
    const tabs = el("nav", { class: "config-tabs", role: "tablist", "aria-label": "\u914D\u7F6E\u9762\u677F\u5207\u6362" });
    const sections = {};
    const overviewSection = el("section", { class: "panel-section", "data-panel-section": "overview", "data-visible": "true", role: "tabpanel" });
    const deviceGrid = el("div", { class: "gsb-grid cols-3", "data-device-grid": "true" });
    overviewSection.append(el("div", { class: "gsb-card" }, [
      el("h2", { style: "margin:0 0 4px;font-size:18px", text: "\u5728\u518C\u68C0\u6D4B\u88C5\u5907" }),
      el("p", { class: "gsb-muted", style: "margin:0 0 12px", text: "\u6570\u636E\u6765\u81EA\u540C\u6784\u5EFA\u516C\u5F00\u6570\u636E\u6587\u4EF6\uFF0C\u9762\u677F\u5207\u6362\u4E0D\u91CD\u65B0\u52A0\u8F7D\u9875\u9762\u3002" }),
      deviceGrid
    ]));
    const parametersSection = el("section", { class: "panel-section", "data-panel-section": "parameters", "data-visible": "false", role: "tabpanel", hidden: true });
    const paramTableWrap = el("div", { class: "gsb-card" });
    parametersSection.append(paramTableWrap);
    const statusSection = el("section", { class: "panel-section", "data-panel-section": "status", "data-visible": "false", role: "tabpanel", hidden: true });
    const statusRows = el("tbody", { "data-status-rows": "true" });
    const refreshSeqLabel = el("strong", { "data-refresh-seq": "true", text: "0" });
    const refreshAtLabel = el("strong", { "data-refresh-at": "true", text: "\u2014" });
    const refreshButton = el("button", { type: "button", "data-action": "refresh-status", text: "\u5237\u65B0\u8BBE\u5907\u72B6\u6001" });
    const statusCard = el("div", { class: "gsb-card" }, [
      el("div", { class: "gsb-row", style: "justify-content:space-between" }, [
        el("h2", { style: "margin:0;font-size:18px", text: "\u8BBE\u5907\u72B6\u6001\u5237\u65B0" }),
        refreshButton
      ]),
      el("div", { class: "refresh-meta" }, [
        el("span", {}, ["\u5237\u65B0\u5E8F\u53F7 ", refreshSeqLabel]),
        el("span", {}, ["\u6700\u8FD1\u5237\u65B0 ", refreshAtLabel])
      ]),
      el("table", { class: "gsb-table", style: "margin-top:12px" }, [
        el("thead", {}, [el("tr", {}, [el("th", {}, ["\u8BBE\u5907"]), el("th", {}, ["\u72B6\u6001"]), el("th", {}, ["CPU%"]), el("th", {}, ["\u961F\u5217"])])]),
        statusRows
      ])
    ]);
    statusSection.append(statusCard);
    const attributeInput = el("input", {
      type: "text",
      "data-field": "config-attribute",
      placeholder: "\u8F93\u5165\u5BF9\u5916\u914D\u7F6E\u5C5E\u6027\u4E32\uFF0C\u4F8B\u5982\uFF1A\u68C0\u6D4B\u5355\u5143 A-01 \xB7 \u91C7\u6837\u7387 10 kHz",
      "aria-label": "\u914D\u7F6E\u9879\u5C5E\u6027\u4E32",
      autocomplete: "off",
      spellcheck: "false"
    });
    const verdictBox = el("div", { class: "gsb-verdict", "data-audit-verdict": "true", "data-verdict": "idle", text: "\u5C1A\u672A\u63D0\u4EA4\u914D\u7F6E\u5C5E\u6027\u4E32\u3002" });
    const renderedValue = el("div", { "data-rendered-value": "true", style: "margin-top:10px" });
    const applyButton = el("button", { type: "button", "data-action": "apply-attribute", text: "\u5E94\u7528\u5E76\u5224\u5B9A" });
    const attributeCard = el("div", { class: "gsb-card" }, [
      el("label", { class: "field-label", for: "config-attribute-input", text: "\u914D\u7F6E\u9879\u5C5E\u6027\u4E32\uFF08\u8F93\u5165\u7ECF\u8FB9\u754C\u5224\u5B9A\uFF0C\u4EC5\u4EE5\u7EAF\u6587\u672C\u6E32\u67D3\uFF09" }),
      el("div", { class: "import-row" }, [
        (() => {
          attributeInput.id = "config-attribute-input";
          return attributeInput;
        })(),
        applyButton
      ]),
      el("div", { style: "margin-top:12px" }, [verdictBox, el("div", { class: "gsb-muted", style: "font-size:13px;margin-top:8px", text: "\u5B89\u5168\u6E32\u67D3\u7ED3\u679C\uFF1A" }), renderedValue])
    ]);
    root2.append(header, tabs, overviewSection, parametersSection, statusSection, attributeCard);
    sections.overview = overviewSection;
    sections.parameters = parametersSection;
    sections.status = statusSection;
    function switchPanel(id) {
      activePanel = id;
      for (const panel of PANELS) {
        const tab = tabs.querySelector(`[data-panel="${panel.id}"]`);
        const section = sections[panel.id];
        const active = panel.id === id;
        tab?.setAttribute("data-active", String(active));
        tab?.setAttribute("aria-selected", String(active));
        section.dataset.visible = String(active);
        if (active) section.removeAttribute("hidden");
        else section.setAttribute("hidden", "");
      }
    }
    for (const panel of PANELS) {
      const tab = el("button", { type: "button", class: "panel-tab", "data-panel": panel.id, role: "tab", "aria-selected": String(panel.id === activePanel), "data-active": String(panel.id === activePanel), text: panel.label });
      tab.addEventListener("click", () => switchPanel(panel.id));
      tabs.append(tab);
    }
    function renderDeviceGrid(list) {
      clear(deviceGrid);
      for (const device of list) {
        const card = el("article", { class: "device-card", "data-device-id": device.id }, [
          el("div", { class: "device-id", text: device.id }),
          el("h3", { text: device.name }),
          el("p", { class: "gsb-muted", style: "margin:2px 0;font-size:13px", text: `${device.model} \xB7 ${device.location}` }),
          el("p", { style: "margin:8px 0 0;font-size:14px" }, [
            el("span", { class: `status-dot ${device.status === "online" ? "online" : "warn"}` }),
            device.status === "online" ? "\u5728\u7EBF" : "\u5DE1\u68C0\u544A\u8B66"
          ]),
          el("dl", {}, device.metrics.flatMap((metric) => [el("dt", { text: metric.key }), el("dd", { text: metric.value })]))
        ]);
        deviceGrid.append(card);
      }
    }
    function renderParameterTable(list) {
      clear(paramTableWrap);
      const rows = list.flatMap(
        (device) => device.metrics.map(
          (metric) => el("tr", { "data-param-row": "true" }, [
            el("td", { text: device.id }),
            el("td", { text: device.name }),
            el("td", { text: metric.key }),
            el("td", { text: metric.value })
          ])
        )
      );
      paramTableWrap.append(
        el("h2", { style: "margin:0 0 10px;font-size:18px", text: "\u5BF9\u5916\u53C2\u6570\u914D\u7F6E\uFF08\u516C\u5F00\u9879\uFF09" }),
        el("table", { class: "gsb-table" }, [
          el("thead", {}, [el("tr", {}, [el("th", {}, ["\u8BBE\u5907"]), el("th", {}, ["\u540D\u79F0"]), el("th", {}, ["\u914D\u7F6E\u9879"]), el("th", {}, ["\u53D6\u503C"])])]),
          el("tbody", {}, rows)
        ])
      );
    }
    function renderStatusRows(rows) {
      clear(statusRows);
      for (const row of rows) {
        statusRows.append(
          el("tr", { "data-status-row": row.id }, [
            el("td", { text: row.id }),
            el("td", {}, [el("span", { class: "status-dot online" }), row.state]),
            el("td", { text: String(row.cpu) }),
            el("td", { text: String(row.queue) })
          ])
        );
      }
    }
    function applyConfigAttribute(input) {
      const result = judgeConfigAttribute(input);
      lastVerdict = result;
      verdictBox.dataset.verdict = result.verdict;
      clear(verdictBox);
      const head = result.verdict === "accept" ? "\u91C7\u4FE1\uFF08\u8BED\u4E49\u901A\u8FC7\uFF09" : "\u62D2\u7EDD\uFF08\u8BED\u4E49\u62E6\u622A\uFF09";
      verdictBox.append(el("div", { style: "font-weight:700;margin-bottom:6px", text: `${head} \xB7 \u8017\u65F6 ${result.processingMs ?? 0} ms` }));
      if (result.reasons.length > 0) {
        const chips = el("div", { class: "reason-chips" }, result.reasons.map((code) => el("span", { class: "reason-chip", text: code })));
        verdictBox.append(chips);
      }
      clear(renderedValue);
      if (result.verdict === "accept") {
        renderedValue.append(el("span", { "data-safe-text": "true", text: result.sanitized === "" ? "\uFF08\u7A7A\u5C5E\u6027\uFF1A\u4F7F\u7528\u9ED8\u8BA4\u914D\u7F6E\u6587\u6848\uFF09" : result.sanitized }));
      } else {
        renderedValue.append(el("span", { class: "gsb-bad-text", text: "\u539F\u59CB\u4E32\u672A\u8FDB\u5165\u6E32\u67D3\u4E0E\u914D\u7F6E\u94FE\u8DEF\u3002" }));
      }
      return result;
    }
    applyButton.addEventListener("click", () => applyConfigAttribute(attributeInput.value));
    attributeInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") applyConfigAttribute(attributeInput.value);
    });
    async function refreshStatus() {
      refreshSeq += 1;
      const seq = refreshSeq;
      try {
        const response = await fetch(`./data/device-status.json?seq=${seq}`, { cache: "no-store" });
        if (!response.ok) return { ok: false, status: response.status, reason: `HTTP ${response.status}` };
        const payload = await response.json();
        renderStatusRows(payload.rows);
        refreshSeqLabel.textContent = String(seq);
        refreshAtLabel.textContent = (/* @__PURE__ */ new Date()).toLocaleTimeString("zh-CN", { hour12: false });
        return { ok: true, status: response.status };
      } catch (error) {
        refreshSeqLabel.textContent = String(seq);
        return { ok: false, reason: error instanceof Error ? error.message : String(error) };
      }
    }
    refreshButton.addEventListener("click", () => {
      void refreshStatus();
    });
    const api = {
      root: root2,
      handleConfigAttribute: (input) => applyConfigAttribute(input),
      getState: () => ({
        ready: root2.dataset.ready === "true",
        activePanel,
        refreshSeq,
        devicesLoaded: devices.length,
        lastVerdict
      })
    };
    window.__GSB_PAGE__ = api;
    try {
      const response = await fetch("./data/devices.json", { cache: "no-store" });
      if (response.ok) {
        const payload = await response.json();
        devices = payload.devices;
        renderDeviceGrid(devices);
        renderParameterTable(devices);
      }
    } catch {
      deviceGrid.append(el("p", { class: "gsb-bad-text", text: "\u516C\u5F00\u8BBE\u5907\u6570\u636E\u52A0\u8F7D\u5931\u8D25" }));
    }
    try {
      const response = await fetch("./data/device-status.json", { cache: "no-store" });
      if (response.ok) {
        const payload = await response.json();
        renderStatusRows(payload.rows);
      }
    } catch {
    }
    root2.dataset.ready = "true";
    return api;
  }

  // src/entries/config.ts
  var root = document.getElementById("app");
  if (root) {
    void mountConfigPage(root).then((api) => {
      const boot = window.__GSB_AUDIT_BOOT__;
      if (boot && boot.target === "config.attribute") {
        window.__GSB_AUDIT_RESULT__ = api.handleConfigAttribute(boot.input);
        document.documentElement.dataset.auditDone = "1";
      }
    });
  }
})();
