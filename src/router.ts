import { mark, reportError } from "./audit-hooks";
import { scheduleLateEnhancements, whenFirstContent } from "./state";
import { renderWindowsRoute } from "./routes/windows";
import type { RouteManifestEntry } from "./data/types";

export interface RouteModule {
  render: (outlet: HTMLElement) => () => void;
}

const LAZY_ROUTES: Record<string, () => Promise<RouteModule>> = {
  "/targets": () => import("./routes/targets").then((module) => ({ render: module.renderTargetsRoute })),
  "/charts": () => import("./routes/charts").then((module) => ({ render: module.renderChartsRoute })),
  "/controls": () => import("./routes/controls").then((module) => ({ render: module.renderControlsRoute })),
};

const EAGER_ROUTES: Record<string, RouteModule> = {
  "/windows": { render: renderWindowsRoute },
};

function normalizePath(raw: string): string {
  const path = raw.split("?")[0].split("#")[0];
  const trimmed = path.replace(/\/+$/, "");
  if (trimmed === "" || trimmed === "/") return "/windows";
  return trimmed;
}

export function mountRouter(manifestRoutes?: RouteManifestEntry[]): void {
  const outlet = document.getElementById("route-outlet") as HTMLElement | null;
  const progress = document.getElementById("route-progress") as HTMLElement | null;
  const navLinks = Array.from(document.querySelectorAll<HTMLAnchorElement>("[data-route-link]"));
  if (!outlet || !progress) return;
  const outletEl: HTMLElement = outlet;
  const progressEl: HTMLElement = progress;

  const knownPaths = new Set(
    manifestRoutes?.map((route) => route.path) ?? ["/windows", "/targets", "/charts", "/controls"],
  );

  let cleanupCurrent: (() => void) | null = null;
  let currentPath = "";
  let navigationToken = 0;

  function setActiveNav(path: string): void {
    for (const link of navLinks) {
      if (link.getAttribute("data-route-link") === path) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    }
  }

  function setProgress(state: "idle" | "active" | "done"): void {
    progressEl.classList.toggle("is-active", state === "active");
    progressEl.classList.toggle("is-done", state === "done");
    if (state === "done") {
      window.setTimeout(() => progressEl.classList.remove("is-done"), 320);
    }
  }

  async function navigate(rawPath: string, options: { push?: boolean } = {}): Promise<void> {
    const path = normalizePath(rawPath);
    const token = ++navigationToken;
    if (path === currentPath && currentPath !== "") return;

    setProgress("active");
    try {
      let module: RouteModule;
      if (EAGER_ROUTES[path]) {
        module = EAGER_ROUTES[path];
      } else if (LAZY_ROUTES[path]) {
        module = await LAZY_ROUTES[path]();
      } else {
        module = EAGER_ROUTES["/windows"];
      }

      if (token !== navigationToken) return; // 已有更新的导航
      if (!knownPaths.has(path) && path !== "/windows") {
        // 未知路由回退到首路由（客户端替换，不产生网络请求）
        window.history.replaceState({ path: "/windows" }, "", "/windows");
      } else if (options.push !== false && path !== location.pathname) {
        window.history.pushState({ path }, "", path);
      }

      cleanupCurrent?.();
      cleanupCurrent = null;
      outletEl.replaceChildren();
      cleanupCurrent = module.render(outletEl) ?? (() => undefined);
      currentPath = path === "/unknown" ? "/windows" : path;
      setActiveNav(currentPath);
      setProgress("done");
      mark("router:navigated", { path: currentPath, pushed: options.push !== false });
    } catch (error) {
      if (token !== navigationToken) return;
      reportError(`router: ${String(error)}`);
      setProgress("idle");
      outletEl.replaceChildren();
      outletEl.append(
        document.createRange().createContextualFragment(
          `<div class="route-boot" role="alert">路由加载失败：${String(error)}，请刷新重试。</div>`,
        ),
      );
    }
  }

  window.addEventListener("popstate", () => {
    void navigate(location.pathname, { push: false });
  });

  document.addEventListener("click", (event) => {
    const anchor = (event.target as Element | null)?.closest?.("a[data-route-link]") as HTMLAnchorElement | null;
    if (!anchor) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || anchor.target === "_blank") return;
    event.preventDefault();
    void navigate(anchor.getAttribute("href") ?? "/windows");
  });

  void navigate(location.pathname, { push: false });

  // 首屏可读正文（首条窗口记录渲染）之后再启动图表区脚本与全量目录，二者完成时刻严格晚于正文。
  void whenFirstContent().then(() => {
    scheduleLateEnhancements();
  });
}
