import "../styles/app.css";
import "../styles/config.css";

/**
 * 事故批次候选 C：配置页“整体收紧”后的过紧构建。
 * 宿主 kiosk 给该页的沙盒为 sandbox="allow-scripts"（移除 allow-same-origin），
 * 页面启动时仍按旧逻辑读写 sessionStorage 持久化当前面板，
 * 在真实 Chromium 中访问 sessionStorage 即抛 SecurityError，
 * 整个 bundle 初始化中断：面板切换与状态刷新控件均不会接线。
 * 这是终端上“面板切换频繁失败”的可复现根因之一。
 */

const savedPanel = window.sessionStorage.getItem("gsb-config-active-panel");
if (savedPanel) {
  window.sessionStorage.setItem("gsb-config-active-panel", savedPanel);
}

const root = document.getElementById("app");
if (root) {
  root.setAttribute("data-overtight", "config");
}
