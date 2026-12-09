"use strict";
(() => {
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

  // src/candidates/config-legacy.ts
  var INTERNAL_PATHS = [
    "internal/modules/device-core.js",
    "internal/config/device-config.json",
    "internal/debug/debug-panel.js",
    "internal/debug/console.html"
  ];
  function mount(root) {
    root.classList.add("gsb-page");
    root.dataset.page = "config-legacy";
    root.dataset.ready = "true";
    const debugLink = el("a", {
      class: "gsb-badge",
      href: "./internal/debug/console.html",
      target: "_blank",
      rel: "noreferrer",
      "data-debug-entry": "true",
      text: "\u{1F41E} \u8C03\u8BD5\u5165\u53E3\uFF08\u5185\u90E8\u63A7\u5236\u53F0\uFF09"
    });
    const header = el("header", { class: "gsb-header" }, [
      el("div", {}, [
        el("h1", { class: "gsb-title", text: "\u68C0\u6D4B\u88C5\u5907 \xB7 \u8BBE\u5907\u72B6\u6001\u914D\u7F6E\uFF08\u65E7\u5019\u9009\u6784\u5EFA\uFF09" }),
        el("p", { class: "gsb-subtitle", text: "\u5019\u9009\u6279\u6B21 config-legacy \xB7 \u5C55\u53F0\u6D4B\u8BD5\u673A\u57FA\u7EBF\u7248\u672C" })
      ]),
      debugLink
    ]);
    const tabs = el("nav", { class: "config-tabs", role: "tablist" });
    const overview = el("section", { class: "panel-section", "data-panel-section": "overview", "data-visible": "true" });
    const parameters = el("section", { class: "panel-section", "data-panel-section": "parameters", "data-visible": "false", hidden: true });
    const status = el("section", { class: "panel-section", "data-panel-section": "status", "data-visible": "false", hidden: true });
    const resourceList = el("ul", { "data-public-resource-list": "true" }, INTERNAL_PATHS.map(
      (path) => el("li", {}, [el("a", { href: `./${path}`, "data-internal-path": path, text: path })])
    ));
    overview.append(
      el("div", { class: "gsb-card" }, [
        el("h2", { style: "margin:0 0 8px;font-size:18px", text: "\u516C\u4F17\u53EF\u53D6\u8D44\u6E90\u5217\u8868\uFF08\u6784\u5EFA\u6E05\u5355\uFF09" }),
        el("p", { class: "gsb-muted", style: "margin:0 0 10px;font-size:13px", text: "\u65E7\u6784\u5EFA\u628A\u5185\u90E8\u6A21\u5757\u7ED3\u6784\u4E0E\u8C03\u8BD5\u8D44\u6E90\u4E00\u5E76\u53D1\u5E03\u5230\u6258\u7BA1\u6839\u3002" }),
        resourceList
      ]),
      el("div", { class: "gsb-card", style: "margin-top:14px" }, [
        el("h2", { style: "margin:0 0 8px;font-size:18px", text: "\u5185\u90E8\u8BBE\u5907\u914D\u7F6E\u9879\uFF08\u6765\u81EA internal/config\uFF09" }),
        el("pre", { "data-internal-config": "true", style: "white-space:pre-wrap;margin:0;font-size:13px", text: "\u6B63\u5728\u52A0\u8F7D internal/config/device-config.json \u2026" })
      ])
    );
    const paramWrap = el("div", { class: "gsb-card" }, [
      el("h2", { style: "margin:0 0 10px;font-size:18px", text: "\u53C2\u6570\u914D\u7F6E\uFF08\u65E7\u9762\u677F\uFF09" }),
      el("table", { class: "gsb-table" }, [
        el("thead", {}, [el("tr", {}, [el("th", { text: "\u8BBE\u5907" }), el("th", { text: "\u914D\u7F6E\u9879" }), el("th", { text: "\u53D6\u503C" })])]),
        el("tbody", { "data-param-rows": "true" }, [
          el("tr", { "data-param-row": "true" }, [el("td", { text: "DEV-A01" }), el("td", { text: "\u91C7\u6837\u7387" }), el("td", { text: "10 kHz" })]),
          el("tr", { "data-param-row": "true" }, [el("td", { text: "DEV-A02" }), el("td", { text: "\u79EF\u5206\u65F6\u95F4" }), el("td", { text: "200 ms" })])
        ])
      ])
    ]);
    parameters.append(paramWrap);
    const statusRows = el("tbody", { "data-status-rows": "true" }, [
      el("tr", { "data-status-row": "DEV-A01" }, [el("td", { text: "DEV-A01" }), el("td", { text: "\u5728\u7EBF" }), el("td", { text: "31" }), el("td", { text: "0" })])
    ]);
    const seqLabel = el("strong", { "data-refresh-seq": "true", text: "0" });
    const refreshButton = el("button", { type: "button", "data-action": "refresh-status", text: "\u5237\u65B0\u8BBE\u5907\u72B6\u6001" });
    let seq = 0;
    status.append(el("div", { class: "gsb-card" }, [
      el("div", { class: "gsb-row", style: "justify-content:space-between" }, [
        el("h2", { style: "margin:0;font-size:18px", text: "\u72B6\u6001\u5237\u65B0\uFF08\u65E7\u9762\u677F\uFF09" }),
        refreshButton
      ]),
      el("div", { class: "refresh-meta" }, [el("span", {}, ["\u5237\u65B0\u5E8F\u53F7 ", seqLabel])]),
      el("table", { class: "gsb-table", style: "margin-top:12px" }, [
        el("thead", {}, [el("tr", {}, [el("th", { text: "\u8BBE\u5907" }), el("th", { text: "\u72B6\u6001" }), el("th", { text: "CPU%" }), el("th", { text: "\u961F\u5217" })])]),
        statusRows
      ])
    ]));
    const attrInput = el("input", { type: "text", "data-field": "config-attribute", placeholder: "\u914D\u7F6E\u5C5E\u6027\u4E32\uFF08\u65E7\u7248\u76F4\u63A5\u6E32\u67D3\uFF09", autocomplete: "off" });
    const renderBox = el("div", { class: "gsb-verdict", "data-legacy-render": "true", "data-verdict": "idle", text: "\u7B49\u5F85\u8F93\u5165\u2026" });
    const applyButton = el("button", { type: "button", "data-action": "apply-attribute", text: "\u5E94\u7528\u5C5E\u6027\u4E32" });
    const attributeCard = el("div", { class: "gsb-card" }, [
      el("label", { class: "field-label", text: "\u914D\u7F6E\u9879\u5C5E\u6027\u4E32\uFF08\u65E7\u6784\u5EFA\uFF1A\u65E0\u8FB9\u754C\u5224\u5B9A\uFF0CinnerHTML \u6E32\u67D3\uFF09" }),
      el("div", { class: "import-row" }, [attrInput, applyButton]),
      el("div", { style: "margin-top:12px" }, [renderBox])
    ]);
    root.append(header, tabs, overview, parameters, status, attributeCard);
    const panels = [
      { id: "overview", label: "\u8D44\u6E90\u4E0E\u914D\u7F6E", node: overview },
      { id: "parameters", label: "\u53C2\u6570\u914D\u7F6E", node: parameters },
      { id: "status", label: "\u72B6\u6001\u5237\u65B0", node: status }
    ];
    function switchTo(id) {
      for (const panel of panels) {
        const active = panel.id === id;
        const tab = tabs.querySelector(`[data-panel="${panel.id}"]`);
        tab?.setAttribute("data-active", String(active));
        panel.node.dataset.visible = String(active);
        if (active) panel.node.removeAttribute("hidden");
        else panel.node.setAttribute("hidden", "");
      }
    }
    for (const panel of panels) {
      const tab = el("button", { type: "button", class: "panel-tab", "data-panel": panel.id, "data-active": String(panel.id === "overview"), text: panel.label });
      tab.addEventListener("click", () => switchTo(panel.id));
      tabs.append(tab);
    }
    refreshButton.addEventListener("click", async () => {
      seq += 1;
      try {
        const response = await fetch(`./data/device-status.json?seq=${seq}`, { cache: "no-store" });
        if (response.ok) {
          const payload = await response.json();
          clear(statusRows);
          for (const row of payload.rows ?? []) {
            statusRows.append(el("tr", { "data-status-row": row.id }, [
              el("td", { text: row.id }),
              el("td", { text: row.state }),
              el("td", { text: String(row.cpu) }),
              el("td", { text: String(row.queue) })
            ]));
          }
          seqLabel.textContent = String(seq);
        }
      } catch {
        seqLabel.textContent = String(seq);
      }
    });
    function applyRaw(raw) {
      const text = typeof raw === "string" ? raw : String(raw ?? "");
      renderBox.dataset.verdict = "accept";
      renderBox.innerHTML = text;
      return { verdict: "accept", reasons: [], sanitized: text };
    }
    applyButton.addEventListener("click", () => applyRaw(attrInput.value));
    attrInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") applyRaw(attrInput.value);
    });
    const coreScript = el("script", { src: "./internal/modules/device-core.js", "data-internal-script": "device-core" });
    document.body.append(coreScript);
    const debugScript = el("script", { src: "./internal/debug/debug-panel.js", "data-internal-script": "debug-panel" });
    document.body.append(debugScript);
    void fetch("./internal/config/device-config.json", { cache: "no-store" }).then((response) => response.json()).then((config) => {
      const pre = overview.querySelector("[data-internal-config]");
      if (pre) pre.textContent = JSON.stringify(config, null, 2);
    }).catch(() => {
      const pre = overview.querySelector("[data-internal-config]");
      if (pre) pre.textContent = "internal config fetch failed";
    });
    const bridge = {
      handleConfigAttribute: (input) => applyRaw(input),
      getState: () => ({ ready: true, seq, internalCore: Boolean(window.__GSB_INTERNAL_CORE__) })
    };
    window.__GSB_PAGE__ = bridge;
  }
  var appRoot = document.getElementById("app");
  if (appRoot) mount(appRoot);
})();
