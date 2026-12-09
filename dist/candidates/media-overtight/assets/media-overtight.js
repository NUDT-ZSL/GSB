"use strict";
(() => {
  // src/candidates/media-overtight.ts
  var preferences = JSON.parse(window.localStorage.getItem("gsb-media-preferences") ?? "{}");
  var root = document.getElementById("app");
  if (root) {
    root.setAttribute("data-overtight", "media");
  }
})();
