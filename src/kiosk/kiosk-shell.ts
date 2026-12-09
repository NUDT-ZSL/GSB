import { judgeSandboxMarkup, type JudgeResult } from "../core/judge";
import { el, clear } from "../core/safe-dom";
import type { KioskBridge } from "../core/globals";

type KioskPage = "config" | "media";

const PAGE_URL: Record<KioskPage, string> = {
  config: "../config/index.html",
  media: "../media/index.html",
};

const PAGE_LABEL: Record<KioskPage, string> = {
  config: "设备状态配置页",
  media: "展陈媒体播放页",
};

export function mountKioskShell(root: HTMLElement): KioskBridge {
  root.classList.add("kiosk-shell");
  const auditMode = new URLSearchParams(window.location.search).get("audit") === "1";
  let current: KioskPage = "config";
  let rotationTimer: number | null = null;

  const currentLabel = el("span", { "data-kiosk-current": "true", text: PAGE_LABEL.config });
  const frame = el("iframe", {
    "data-kiosk-frame": "true",
    title: "展厅轮换页面沙盒容器",
    sandbox: "allow-scripts allow-same-origin",
    referrerpolicy: "no-referrer",
  }) as HTMLIFrameElement;

  const switchButtons: Record<KioskPage, HTMLButtonElement> = {} as Record<KioskPage, HTMLButtonElement>;
  const switchBar = el("div", { class: "kiosk-switch", role: "group", "aria-label": "页面轮换" });
  for (const page of ["config", "media"] as KioskPage[]) {
    const button = el("button", {
      type: "button",
      "data-rotate": page,
      "data-active": String(page === current),
      text: PAGE_LABEL[page],
    }) as HTMLButtonElement;
    button.addEventListener("click", () => show(page));
    switchButtons[page] = button;
    switchBar.append(button);
  }

  const snippetInput = el("textarea", {
    "data-field": "kiosk-sandbox-markup",
    placeholder: "粘贴展陈编排片段（含 iframe / sandbox 嵌套声明），宿主在装载前做层数与活动内容判定",
    "aria-label": "沙盒编排片段",
    spellcheck: "false",
  }) as HTMLTextAreaElement;
  const snippetVerdict = el("div", { class: "gsb-verdict", "data-kiosk-verdict": "true", "data-verdict": "idle", text: "尚未校验编排片段。" });
  const snippetButton = el("button", { type: "button", "data-action": "judge-sandbox", text: "校验沙盒嵌套" });
  snippetButton.addEventListener("click", () => judgeSnippet(snippetInput.value));

  const snippetCard = el("section", { class: "kiosk-snippet-card", "aria-label": "沙盒编排校验" }, [
    el("strong", { style: "display:block;margin-bottom:8px", text: "展陈编排片段沙盒边界校验" }),
    snippetInput,
    el("div", { class: "gsb-row", style: "margin-top:10px" }, [snippetButton]),
    snippetVerdict,
  ]);

  const topbar = el("header", { class: "kiosk-topbar" }, [
    el("div", { class: "kiosk-brand" }, ["GSB 检测装备展厅 · 公众终端轮换", el("small", { text: "沙盒承载 · 配置页 / 媒体页轮换展示" })]),
    el("span", { class: "gsb-badge", "data-kiosk-current-label": "true" }, [currentLabel]),
    switchBar,
  ]);

  const stage = el("main", { class: "kiosk-stage" }, [frame]);
  const foot = el("footer", { class: "kiosk-foot" }, [
    el("span", { text: `沙盒策略：${frame.getAttribute("sandbox")}` }),
    el("span", { text: auditMode ? "核验模式：自动轮换已暂停" : "自动轮换：每 20 秒切换" }),
  ]);

  root.append(topbar, snippetCard, stage, foot);

  function renderVerdict(result: JudgeResult): void {
    snippetVerdict.dataset.verdict = result.verdict;
    clear(snippetVerdict);
    snippetVerdict.append(el("div", { style: "font-weight:700", text: `${result.verdict === "accept" ? "采信" : "拒绝"} · 最大嵌套层 ${result.maxSandboxDepth ?? 0} · ${result.processingMs ?? 0} ms` }));
    if (result.reasons.length) {
      snippetVerdict.append(el("div", { class: "reason-chips" }, result.reasons.map((code) => el("span", { class: "reason-chip", text: code }))));
    }
  }

  function judgeSnippet(input: unknown): JudgeResult {
    const result = judgeSandboxMarkup(input);
    renderVerdict(result);
    return result;
  }

  function show(page: KioskPage): void {
    current = page;
    currentLabel.textContent = PAGE_LABEL[page];
    for (const key of ["config", "media"] as KioskPage[]) {
      switchButtons[key].dataset.active = String(key === page);
      switchButtons[key].setAttribute("aria-pressed", String(key === page));
    }
    frame.src = PAGE_URL[page];
  }

  function startRotation(): void {
    if (auditMode || rotationTimer !== null) return;
    rotationTimer = window.setInterval(() => {
      show(current === "config" ? "media" : "config");
    }, 20000);
  }

  frame.src = PAGE_URL.config;
  startRotation();

  const bridge: KioskBridge = {
    show,
    current: () => current,
    judgeSandboxMarkup: (input) => judgeSnippet(input),
    getState: () => ({ current, rotationEnabled: !auditMode }),
  };
  window.__GSB_KIOSK__ = bridge;
  document.documentElement.dataset.kioskReady = "true";
  return bridge;
}
