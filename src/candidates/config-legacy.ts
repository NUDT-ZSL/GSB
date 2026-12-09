import { el, clear } from "../core/safe-dom";
import "../styles/app.css";
import "../styles/config.css";

/**
 * 事故批次候选 A：设备状态配置页（收紧前的旧构建）。
 * 真实保留题述缺陷：调试入口、internal 模块/配置/调试资源位于公开托管根下，
 * 属性串未经边界判定直接 innerHTML 渲染。核验时由真实 Chromium 观测取证。
 */

const INTERNAL_PATHS = [
  "internal/modules/device-core.js",
  "internal/config/device-config.json",
  "internal/debug/debug-panel.js",
  "internal/debug/console.html",
];

interface LegacyBridge {
  handleConfigAttribute: (input: unknown) => { verdict: string; reasons: string[]; sanitized: string };
  getState: () => Record<string, unknown>;
}

function mount(root: HTMLElement): void {
  root.classList.add("gsb-page");
  root.dataset.page = "config-legacy";
  root.dataset.ready = "true";

  const debugLink = el("a", {
    class: "gsb-badge",
    href: "./internal/debug/console.html",
    target: "_blank",
    rel: "noreferrer",
    "data-debug-entry": "true",
    text: "🐞 调试入口（内部控制台）",
  });

  const header = el("header", { class: "gsb-header" }, [
    el("div", {}, [
      el("h1", { class: "gsb-title", text: "检测装备 · 设备状态配置（旧候选构建）" }),
      el("p", { class: "gsb-subtitle", text: "候选批次 config-legacy · 展台测试机基线版本" }),
    ]),
    debugLink,
  ]);

  const tabs = el("nav", { class: "config-tabs", role: "tablist" });
  const overview = el("section", { class: "panel-section", "data-panel-section": "overview", "data-visible": "true" });
  const parameters = el("section", { class: "panel-section", "data-panel-section": "parameters", "data-visible": "false", hidden: true });
  const status = el("section", { class: "panel-section", "data-panel-section": "status", "data-visible": "false", hidden: true });

  const resourceList = el("ul", { "data-public-resource-list": "true" }, INTERNAL_PATHS.map((path) =>
    el("li", {}, [el("a", { href: `./${path}`, "data-internal-path": path, text: path })]),
  ));
  overview.append(
    el("div", { class: "gsb-card" }, [
      el("h2", { style: "margin:0 0 8px;font-size:18px", text: "公众可取资源列表（构建清单）" }),
      el("p", { class: "gsb-muted", style: "margin:0 0 10px;font-size:13px", text: "旧构建把内部模块结构与调试资源一并发布到托管根。" }),
      resourceList,
    ]),
    el("div", { class: "gsb-card", style: "margin-top:14px" }, [
      el("h2", { style: "margin:0 0 8px;font-size:18px", text: "内部设备配置项（来自 internal/config）" }),
      el("pre", { "data-internal-config": "true", style: "white-space:pre-wrap;margin:0;font-size:13px" , text: "正在加载 internal/config/device-config.json …" }),
    ]),
  );

  const paramWrap = el("div", { class: "gsb-card" }, [
    el("h2", { style: "margin:0 0 10px;font-size:18px", text: "参数配置（旧面板）" }),
    el("table", { class: "gsb-table" }, [
      el("thead", {}, [el("tr", {}, [el("th", { text: "设备" }), el("th", { text: "配置项" }), el("th", { text: "取值" })])]),
      el("tbody", { "data-param-rows": "true" }, [
        el("tr", { "data-param-row": "true" }, [el("td", { text: "DEV-A01" }), el("td", { text: "采样率" }), el("td", { text: "10 kHz" })]),
        el("tr", { "data-param-row": "true" }, [el("td", { text: "DEV-A02" }), el("td", { text: "积分时间" }), el("td", { text: "200 ms" })]),
      ]),
    ]),
  ]);
  parameters.append(paramWrap);

  const statusRows = el("tbody", { "data-status-rows": "true" }, [
    el("tr", { "data-status-row": "DEV-A01" }, [el("td", { text: "DEV-A01" }), el("td", { text: "在线" }), el("td", { text: "31" }), el("td", { text: "0" })]),
  ]);
  const seqLabel = el("strong", { "data-refresh-seq": "true", text: "0" });
  const refreshButton = el("button", { type: "button", "data-action": "refresh-status", text: "刷新设备状态" });
  let seq = 0;
  status.append(el("div", { class: "gsb-card" }, [
    el("div", { class: "gsb-row", style: "justify-content:space-between" }, [
      el("h2", { style: "margin:0;font-size:18px", text: "状态刷新（旧面板）" }),
      refreshButton,
    ]),
    el("div", { class: "refresh-meta" }, [el("span", {}, ["刷新序号 ", seqLabel])]),
    el("table", { class: "gsb-table", style: "margin-top:12px" }, [
      el("thead", {}, [el("tr", {}, [el("th", { text: "设备" }), el("th", { text: "状态" }), el("th", { text: "CPU%" }), el("th", { text: "队列" })])]),
      statusRows,
    ]),
  ]));

  const attrInput = el("input", { type: "text", "data-field": "config-attribute", placeholder: "配置属性串（旧版直接渲染）", autocomplete: "off" }) as HTMLInputElement;
  const renderBox = el("div", { class: "gsb-verdict", "data-legacy-render": "true", "data-verdict": "idle", text: "等待输入…" });
  const applyButton = el("button", { type: "button", "data-action": "apply-attribute", text: "应用属性串" });
  const attributeCard = el("div", { class: "gsb-card" }, [
    el("label", { class: "field-label", text: "配置项属性串（旧构建：无边界判定，innerHTML 渲染）" }),
    el("div", { class: "import-row" }, [attrInput, applyButton]),
    el("div", { style: "margin-top:12px" }, [renderBox]),
  ]);

  root.append(header, tabs, overview, parameters, status, attributeCard);

  const panels = [
    { id: "overview", label: "资源与配置", node: overview },
    { id: "parameters", label: "参数配置", node: parameters },
    { id: "status", label: "状态刷新", node: status },
  ] as const;
  function switchTo(id: string): void {
    for (const panel of panels) {
      const active = panel.id === id;
      const tab = tabs.querySelector<HTMLButtonElement>(`[data-panel="${panel.id}"]`);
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
        const payload = (await response.json()) as { rows?: { id: string; state: string; cpu: number; queue: number }[] };
        clear(statusRows);
        for (const row of payload.rows ?? []) {
          statusRows.append(el("tr", { "data-status-row": row.id }, [
            el("td", { text: row.id }), el("td", { text: row.state }), el("td", { text: String(row.cpu) }), el("td", { text: String(row.queue) }),
          ]));
        }
        seqLabel.textContent = String(seq);
      }
    } catch {
      seqLabel.textContent = String(seq);
    }
  });

  function applyRaw(raw: unknown): { verdict: string; reasons: string[]; sanitized: string } {
    const text = typeof raw === "string" ? raw : String(raw ?? "");
    renderBox.dataset.verdict = "accept";
    renderBox.innerHTML = text;
    return { verdict: "accept", reasons: [], sanitized: text };
  }
  applyButton.addEventListener("click", () => applyRaw(attrInput.value));
  attrInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") applyRaw(attrInput.value);
  });

  // 旧构建在加载时即引用并执行公开根下的内部模块与调试脚本
  const coreScript = el("script", { src: "./internal/modules/device-core.js", "data-internal-script": "device-core" }) as HTMLScriptElement;
  document.body.append(coreScript);
  const debugScript = el("script", { src: "./internal/debug/debug-panel.js", "data-internal-script": "debug-panel" }) as HTMLScriptElement;
  document.body.append(debugScript);

  void fetch("./internal/config/device-config.json", { cache: "no-store" })
    .then((response) => response.json())
    .then((config) => {
      const pre = overview.querySelector<HTMLElement>("[data-internal-config]");
      if (pre) pre.textContent = JSON.stringify(config, null, 2);
    })
    .catch(() => {
      const pre = overview.querySelector<HTMLElement>("[data-internal-config]");
      if (pre) pre.textContent = "internal config fetch failed";
    });

  const bridge: LegacyBridge = {
    handleConfigAttribute: (input) => applyRaw(input),
    getState: () => ({ ready: true, seq, internalCore: Boolean((window as unknown as { __GSB_INTERNAL_CORE__?: unknown }).__GSB_INTERNAL_CORE__) }),
  };
  window.__GSB_PAGE__ = bridge as unknown as typeof window.__GSB_PAGE__;
}

const appRoot = document.getElementById("app");
if (appRoot) mount(appRoot);
