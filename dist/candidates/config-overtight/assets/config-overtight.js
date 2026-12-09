"use strict";
(() => {
  // src/candidates/config-overtight.ts
  var savedPanel = window.sessionStorage.getItem("gsb-config-active-panel");
  if (savedPanel) {
    window.sessionStorage.setItem("gsb-config-active-panel", savedPanel);
  }
  var root = document.getElementById("app");
  if (root) {
    root.setAttribute("data-overtight", "config");
  }
})();
