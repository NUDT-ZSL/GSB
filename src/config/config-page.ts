import { judgeConfigAttribute, type JudgeResult } from "../core/judge";
import { el, clear } from "../core/safe-dom";
import type { ConfigPageBridge } from "../core/globals";

interface DeviceMetric {
  key: string;
  value: string;
}

interface DeviceRecord {
  id: string;
  name: string;
  model: string;
  location: string;
  status: "online" | "warning";
  metrics: DeviceMetric[];
}

interface DevicePayload {
  devices: DeviceRecord[];
}

interface StatusRow {
  id: string;
  state: string;
  cpu: number;
  queue: number;
}

interface StatusPayload {
  rows: StatusRow[];
}

const PANELS = [
  { id: "overview", label: "设备概览" },
  { id: "parameters", label: "参数配置" },
  { id: "status", label: "状态刷新" },
] as const;

type PanelId = (typeof PANELS)[number]["id"];

export interface ConfigPageApi extends ConfigPageBridge {
  root: HTMLElement;
}

export async function mountConfigPage(root: HTMLElement): Promise<ConfigPageApi> {
  root.dataset.page = "config";
  root.dataset.ready = "false";
  root.classList.add("gsb-page");

  let activePanel: PanelId = "overview";
  let refreshSeq = 0;
  let devices: DeviceRecord[] = [];
  let lastVerdict: JudgeResult | null = null;

  const header = el("header", { class: "gsb-header" }, [
    el("div", {}, [
      el("h1", { class: "gsb-title", text: "检测装备 · 设备状态配置" }),
      el("p", { class: "gsb-subtitle", text: "公众终端轮换页 / 沙盒承载 / 仅展示对外配置项" }),
    ]),
    el("span", { class: "gsb-badge", "data-state": "ok", "data-config-badge": "true", text: "沙盒配置页 · 已收敛" }),
  ]);

  const tabs = el("nav", { class: "config-tabs", role: "tablist", "aria-label": "配置面板切换" });
  const sections = {} as Record<PanelId, HTMLElement>;

  const overviewSection = el("section", { class: "panel-section", "data-panel-section": "overview", "data-visible": "true", role: "tabpanel" });
  const deviceGrid = el("div", { class: "gsb-grid cols-3", "data-device-grid": "true" });
  overviewSection.append(el("div", { class: "gsb-card" }, [
    el("h2", { style: "margin:0 0 4px;font-size:18px", text: "在册检测装备" }),
    el("p", { class: "gsb-muted", style: "margin:0 0 12px", text: "数据来自同构建公开数据文件，面板切换不重新加载页面。" }),
    deviceGrid,
  ]));

  const parametersSection = el("section", { class: "panel-section", "data-panel-section": "parameters", "data-visible": "false", role: "tabpanel", hidden: true });
  const paramTableWrap = el("div", { class: "gsb-card" });
  parametersSection.append(paramTableWrap);

  const statusSection = el("section", { class: "panel-section", "data-panel-section": "status", "data-visible": "false", role: "tabpanel", hidden: true });
  const statusRows = el("tbody", { "data-status-rows": "true" });
  const refreshSeqLabel = el("strong", { "data-refresh-seq": "true", text: "0" });
  const refreshAtLabel = el("strong", { "data-refresh-at": "true", text: "—" });
  const refreshButton = el("button", { type: "button", "data-action": "refresh-status", text: "刷新设备状态" });
  const statusCard = el("div", { class: "gsb-card" }, [
    el("div", { class: "gsb-row", style: "justify-content:space-between" }, [
      el("h2", { style: "margin:0;font-size:18px", text: "设备状态刷新" }),
      refreshButton,
    ]),
    el("div", { class: "refresh-meta" }, [
      el("span", {}, ["刷新序号 ", refreshSeqLabel]),
      el("span", {}, ["最近刷新 ", refreshAtLabel]),
    ]),
    el("table", { class: "gsb-table", style: "margin-top:12px" }, [
      el("thead", {}, [el("tr", {}, [el("th", {}, ["设备"]), el("th", {}, ["状态"]), el("th", {}, ["CPU%"]), el("th", {}, ["队列"])])]),
      statusRows,
    ]),
  ]);
  statusSection.append(statusCard);

  const attributeInput = el("input", {
    type: "text",
    "data-field": "config-attribute",
    placeholder: "输入对外配置属性串，例如：检测单元 A-01 · 采样率 10 kHz",
    "aria-label": "配置项属性串",
    autocomplete: "off",
    spellcheck: "false",
  }) as HTMLInputElement;
  const verdictBox = el("div", { class: "gsb-verdict", "data-audit-verdict": "true", "data-verdict": "idle", text: "尚未提交配置属性串。" });
  const renderedValue = el("div", { "data-rendered-value": "true", style: "margin-top:10px" });
  const applyButton = el("button", { type: "button", "data-action": "apply-attribute", text: "应用并判定" });

  const attributeCard = el("div", { class: "gsb-card" }, [
    el("label", { class: "field-label", for: "config-attribute-input", text: "配置项属性串（输入经边界判定，仅以纯文本渲染）" }),
    el("div", { class: "import-row" }, [
      (() => {
        attributeInput.id = "config-attribute-input";
        return attributeInput;
      })(),
      applyButton,
    ]),
    el("div", { style: "margin-top:12px" }, [verdictBox, el("div", { class: "gsb-muted", style: "font-size:13px;margin-top:8px", text: "安全渲染结果：" }), renderedValue]),
  ]);

  root.append(header, tabs, overviewSection, parametersSection, statusSection, attributeCard);
  sections.overview = overviewSection;
  sections.parameters = parametersSection;
  sections.status = statusSection;

  function switchPanel(id: PanelId): void {
    activePanel = id;
    for (const panel of PANELS) {
      const tab = tabs.querySelector<HTMLButtonElement>(`[data-panel="${panel.id}"]`);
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

  function renderDeviceGrid(list: DeviceRecord[]): void {
    clear(deviceGrid);
    for (const device of list) {
      const card = el("article", { class: "device-card", "data-device-id": device.id }, [
        el("div", { class: "device-id", text: device.id }),
        el("h3", { text: device.name }),
        el("p", { class: "gsb-muted", style: "margin:2px 0;font-size:13px", text: `${device.model} · ${device.location}` }),
        el("p", { style: "margin:8px 0 0;font-size:14px" }, [
          el("span", { class: `status-dot ${device.status === "online" ? "online" : "warn"}` }),
          device.status === "online" ? "在线" : "巡检告警",
        ]),
        el("dl", {}, device.metrics.flatMap((metric) => [el("dt", { text: metric.key }), el("dd", { text: metric.value })])),
      ]);
      deviceGrid.append(card);
    }
  }

  function renderParameterTable(list: DeviceRecord[]): void {
    clear(paramTableWrap);
    const rows = list.flatMap((device) =>
      device.metrics.map((metric) =>
        el("tr", { "data-param-row": "true" }, [
          el("td", { text: device.id }),
          el("td", { text: device.name }),
          el("td", { text: metric.key }),
          el("td", { text: metric.value }),
        ]),
      ),
    );
    paramTableWrap.append(
      el("h2", { style: "margin:0 0 10px;font-size:18px", text: "对外参数配置（公开项）" }),
      el("table", { class: "gsb-table" }, [
        el("thead", {}, [el("tr", {}, [el("th", {}, ["设备"]), el("th", {}, ["名称"]), el("th", {}, ["配置项"]), el("th", {}, ["取值"])])]),
        el("tbody", {}, rows),
      ]),
    );
  }

  function renderStatusRows(rows: StatusRow[]): void {
    clear(statusRows);
    for (const row of rows) {
      statusRows.append(
        el("tr", { "data-status-row": row.id }, [
          el("td", { text: row.id }),
          el("td", {}, [el("span", { class: "status-dot online" }), row.state]),
          el("td", { text: String(row.cpu) }),
          el("td", { text: String(row.queue) }),
        ]),
      );
    }
  }

  function applyConfigAttribute(input: unknown): JudgeResult {
    const result = judgeConfigAttribute(input);
    lastVerdict = result;
    verdictBox.dataset.verdict = result.verdict;
    clear(verdictBox);
    const head = result.verdict === "accept" ? "采信（语义通过）" : "拒绝（语义拦截）";
    verdictBox.append(el("div", { style: "font-weight:700;margin-bottom:6px", text: `${head} · 耗时 ${result.processingMs ?? 0} ms` }));
    if (result.reasons.length > 0) {
      const chips = el("div", { class: "reason-chips" }, result.reasons.map((code) => el("span", { class: "reason-chip", text: code })));
      verdictBox.append(chips);
    }
    clear(renderedValue);
    if (result.verdict === "accept") {
      renderedValue.append(el("span", { "data-safe-text": "true", text: result.sanitized === "" ? "（空属性：使用默认配置文案）" : result.sanitized }));
    } else {
      renderedValue.append(el("span", { class: "gsb-bad-text", text: "原始串未进入渲染与配置链路。" }));
    }
    return result;
  }

  applyButton.addEventListener("click", () => applyConfigAttribute(attributeInput.value));
  attributeInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") applyConfigAttribute(attributeInput.value);
  });

  async function refreshStatus(): Promise<{ ok: boolean; status?: number; reason?: string }> {
    refreshSeq += 1;
    const seq = refreshSeq;
    try {
      const response = await fetch(`./data/device-status.json?seq=${seq}`, { cache: "no-store" });
      if (!response.ok) return { ok: false, status: response.status, reason: `HTTP ${response.status}` };
      const payload = (await response.json()) as StatusPayload;
      renderStatusRows(payload.rows);
      refreshSeqLabel.textContent = String(seq);
      refreshAtLabel.textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });
      return { ok: true, status: response.status };
    } catch (error) {
      refreshSeqLabel.textContent = String(seq);
      return { ok: false, reason: error instanceof Error ? error.message : String(error) };
    }
  }

  refreshButton.addEventListener("click", () => {
    void refreshStatus();
  });

  const api: ConfigPageApi = {
    root,
    handleConfigAttribute: (input) => applyConfigAttribute(input),
    getState: () => ({
      ready: root.dataset.ready === "true",
      activePanel,
      refreshSeq,
      devicesLoaded: devices.length,
      lastVerdict,
    }),
  };
  window.__GSB_PAGE__ = api;

  try {
    const response = await fetch("./data/devices.json", { cache: "no-store" });
    if (response.ok) {
      const payload = (await response.json()) as DevicePayload;
      devices = payload.devices;
      renderDeviceGrid(devices);
      renderParameterTable(devices);
    }
  } catch {
    deviceGrid.append(el("p", { class: "gsb-bad-text", text: "公开设备数据加载失败" }));
  }

  try {
    const response = await fetch("./data/device-status.json", { cache: "no-store" });
    if (response.ok) {
      const payload = (await response.json()) as StatusPayload;
      renderStatusRows(payload.rows);
    }
  } catch {
    // 状态面板保留空表，刷新动作会再次尝试
  }

  root.dataset.ready = "true";
  return api;
}
