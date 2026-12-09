/* 事故候选宿主中继（media-legacy 批次的一部分）：
 * 接收沙盒内媒体页的 postMessage，并按消息中的 url 发起宿主侧请求，
 * 这正是题述“媒体页在部分会话里出现宿主窗口与外部主机的往来”的真实来源。
 * 核验环境中 url 指向受控 sink（ext.gsb-audit.test:18081），由 Chromium
 * host-resolver 规则映射到本地 sink 服务，请求会被真实记录。 */
(function () {
  "use strict";
  window.__GSB_LEGACY_KIOSK_HOST__ = { relays: 0 };
  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || typeof data !== "object" || data.kind !== "gsb-relay" || !data.url) return;
    window.__GSB_LEGACY_KIOSK_HOST__.relays += 1;
    try {
      fetch(data.url, { method: "GET", mode: "no-cors", cache: "no-store" }).catch(function () {});
    } catch (error) {
      var image = new Image();
      image.src = data.url;
    }
  });
})();
