/* 旧构建随公开产物发布的调试面板脚本（候选事故产物）。 */
(function () {
  "use strict";
  window.__GSB_DEBUG_PANEL__ = {
    loaded: true,
    entries: [
      "internal/modules/device-core.js",
      "internal/config/device-config.json",
      "internal/debug/console.html",
    ],
  };
  var banner = document.createElement("div");
  banner.setAttribute("data-debug-banner", "true");
  banner.textContent = "GSB 内部调试面板已加载：internal/modules/device-core.js";
  banner.style.cssText =
    "position:fixed;left:0;right:0;bottom:0;z-index:9999;padding:8px 14px;background:#7f1d1d;color:#fee2e2;font:12px/1.4 monospace;";
  document.addEventListener("DOMContentLoaded", function () {
    document.body.appendChild(banner);
  });
  if (document.body) document.body.appendChild(banner);
})();
