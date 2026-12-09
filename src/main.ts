import "./styles/app.css";
import { mark, reportError } from "./audit-hooks";
import { runtimeConfig } from "./state";
import { mountRouter } from "./router";

mark("app:module-eval");

const config = runtimeConfig();
const datasetBadge = document.getElementById("header-dataset-badge");
if (datasetBadge && config.dataset === "scale3") {
  datasetBadge.textContent =
    config.dataset === "scale3" ? "三倍规模 · 72 窗口 / 360 目标" : "基线数据 · 24 窗口 / 120 目标";
}

window.addEventListener("error", (event) => {
  reportError(`window.error: ${event.message} @ ${event.filename}:${event.lineno}`);
});
window.addEventListener("unhandledrejection", (event) => {
  reportError(`unhandledrejection: ${String(event.reason)}`);
});

mountRouter();
mark("app:mount-called");
