/* 旧构建错误发布的内部模块结构文件（候选事故产物）。
 * 该文件位于公开托管根下，任何公众终端均可直接 GET 取得。 */
window.__GSB_INTERNAL_CORE__ = {
  moduleId: "internal/modules/device-core",
  version: "1.9.3-internal",
  buildChannel: "展台测试机",
  modules: ["device-core", "device-bus", "calibration", "firmware-link", "diagnostics"],
  entryPoints: {
    config: "internal/config/device-config.json",
    debugConsole: "internal/debug/console.html",
    debugPanel: "internal/debug/debug-panel.js",
  },
  note: "内部模块结构与调试入口不应进入公众托管资源列表",
};
