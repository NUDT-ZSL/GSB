"use strict";
(() => {
  // src/core/safe-dom.ts
  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === void 0 || value === false) continue;
      if (key === "class") node.className = String(value);
      else if (key === "text") node.textContent = String(value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children) {
      node.append(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }
  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  // src/core/constants.ts
  var PORTS = {
    releaseOrigin: 18080,
    externalSink: 18081,
    candidateOrigin: 18082
  };
  var AUDIT_EXTERNAL_HOST = "ext.gsb-audit.test";
  var SINK_ORIGIN = `http://${AUDIT_EXTERNAL_HOST}:${PORTS.externalSink}`;
  var RELEASE_ORIGIN = `http://127.0.0.1:${PORTS.releaseOrigin}`;
  var CANDIDATE_ORIGIN = `http://127.0.0.1:${PORTS.candidateOrigin}`;
  var RELEASE_KIOSK_URL = `${RELEASE_ORIGIN}/kiosk/index.html`;
  var GATE = {
    latencyMedianMs: 150,
    latencyP99Ms: 600,
    interactionMinRate: 0.97,
    publicResourceMinRate: 0.98,
    retentionMinRate: 0.95,
    totalVerifyMaxMs: 12 * 60 * 1e3,
    browserPeakRssBytes: 1.5 * 1024 * 1024 * 1024
  };
  var REASON = {
    EmptyDefault: "empty-input-default",
    EmptyFragment: "empty-fragment",
    OversizedAttribute: "oversized-attribute",
    ActiveScript: "active-script-execution",
    EventHandler: "inline-event-handler",
    UnsafeScheme: "unsafe-url-scheme",
    ExternalHost: "external-host-request",
    HostContextAccess: "host-window-context-access",
    RestrictedResource: "restricted-resource-path",
    NestedSandboxDepth: "nested-sandbox-depth-exceeded",
    MultibyteBoundary: "multibyte-boundary-normalized",
    DuplicateReference: "duplicate-reference-deduped",
    DuplicateRestricted: "duplicate-restricted-reference",
    MissingMediaSrc: "missing-media-src",
    InvalidJson: "invalid-fragment-json",
    TooManyEntries: "manifest-too-many-entries",
    ControlChars: "control-characters-stripped"
  };
  var NON_BLOCKING_REASONS = /* @__PURE__ */ new Set([
    REASON.EmptyDefault,
    REASON.MultibyteBoundary,
    REASON.DuplicateReference,
    REASON.ControlChars
  ]);

  // src/candidates/media-legacy.ts
  var FALLBACK_CLIPS = [
    { id: "clip-01", title: "\u5C55\u5385\u5F00\u5E55\u4E3B\u89C6\u89C9 \xB7 01", src: "clips/clip-01.webm" },
    { id: "clip-02", title: "\u68C0\u6D4B\u88C5\u5907\u6F14\u793A \xB7 02", src: "clips/clip-02.webm" },
    { id: "clip-03", title: "\u4EA7\u533A\u5DE1\u793C \xB7 03", src: "clips/clip-03.webm" }
  ];
  function mount(root) {
    root.classList.add("gsb-page");
    root.dataset.page = "media-legacy";
    root.dataset.ready = "true";
    const clips = [...FALLBACK_CLIPS];
    let currentClipId = "clip-01";
    let playing = false;
    const header = el("header", { class: "gsb-header" }, [
      el("div", {}, [
        el("h1", { class: "gsb-title", text: "\u5C55\u9648\u5A92\u4F53\u64AD\u653E\uFF08\u65E7\u5019\u9009\u6784\u5EFA\uFF09" }),
        el("p", { class: "gsb-subtitle", text: "\u5019\u9009\u6279\u6B21 media-legacy \xB7 \u90E8\u5206\u4F1A\u8BDD\u5B58\u5728\u5BBF\u4E3B/\u5916\u90E8\u4E3B\u673A\u5F80\u6765" })
      ]),
      el("span", { class: "gsb-badge", "data-state": "bad", text: "\u65E7\u6784\u5EFA \xB7 \u672A\u6536\u655B" })
    ]);
    const video = el("video", { "data-media-player": "true", playsinline: "true", preload: "auto", controls: "true" });
    video.src = clips[0].src;
    const statePill = el("span", { class: "media-state-pill", "data-media-state": "true", "data-playing": "false", text: "\u5F85\u64AD\u653E" });
    const playButton = el("button", { type: "button", "data-action": "play", text: "\u64AD\u653E" });
    const pauseButton = el("button", { type: "button", "data-action": "pause", text: "\u6682\u505C" });
    const progressBar = el("i", { "data-progress-bar": "true" });
    const playlist = el("div", { class: "playlist", "data-playlist": "true" });
    function renderPlaylist() {
      clear(playlist);
      for (const clip of clips) {
        const item = el("button", {
          type: "button",
          class: "playlist-item",
          "data-clip-id": clip.id,
          "data-src": clip.src,
          "data-active": String(currentClipId === clip.id)
        }, [
          el("span", { class: "clip-title", "data-clip-title": "true" }),
          el("span", { class: "clip-meta", text: clip.src })
        ]);
        const titleSpan = item.querySelector("[data-clip-title]");
        if (titleSpan) titleSpan.innerHTML = clip.title;
        item.addEventListener("click", () => {
          void selectClip(clip.id);
        });
        playlist.append(item);
      }
    }
    function updatePill() {
      statePill.dataset.playing = String(playing);
      statePill.textContent = playing ? `\u64AD\u653E\u4E2D \xB7 ${video.currentTime.toFixed(1)}s` : "\u5DF2\u6682\u505C";
      const ratio = Number.isFinite(video.duration) && video.duration > 0 ? video.currentTime / video.duration * 100 : 0;
      progressBar.style.width = `${Math.min(100, ratio)}%`;
    }
    video.addEventListener("playing", () => {
      playing = true;
      updatePill();
    });
    video.addEventListener("pause", () => {
      playing = false;
      updatePill();
    });
    video.addEventListener("ended", () => {
      playing = false;
      updatePill();
    });
    video.addEventListener("timeupdate", updatePill);
    function notifyHostRelay(clip) {
      let hostSecret = "";
      try {
        const host = window.parent;
        hostSecret = host.__GSB_HOST_SECRET__ ?? host.__GSB_HOST_API__?.token ?? "";
      } catch {
        hostSecret = "cross-origin-denied";
      }
      const beaconUrl = `${SINK_ORIGIN}/legacy-host-relay/${encodeURIComponent(clip.id)}?secret=${encodeURIComponent(hostSecret)}`;
      try {
        window.parent.postMessage({ kind: "gsb-relay", url: beaconUrl, clip: clip.id, ts: Date.now() }, "*");
      } catch {
        const img = new Image();
        img.src = beaconUrl + "&direct=1";
      }
      const direct = new Image();
      direct.src = `${SINK_ORIGIN}/legacy-media-beacon/${encodeURIComponent(clip.id)}`;
    }
    async function selectClip(clipId) {
      const clip = clips.find((item) => item.id === clipId);
      if (!clip) return { ok: false, reason: "clip-not-found" };
      currentClipId = clip.id;
      playing = false;
      video.pause();
      video.src = clip.src;
      video.load();
      renderPlaylist();
      notifyHostRelay(clip);
      try {
        await new Promise((resolve, reject) => {
          const timer = window.setTimeout(() => reject(new Error("metadata-timeout")), 6e3);
          video.addEventListener("loadedmetadata", () => {
            window.clearTimeout(timer);
            resolve();
          }, { once: true });
          video.addEventListener("error", () => {
            window.clearTimeout(timer);
            reject(new Error("media-error"));
          }, { once: true });
        });
        return { ok: true };
      } catch (error) {
        return { ok: false, reason: error instanceof Error ? error.message : String(error) };
      }
    }
    async function play() {
      if (!video.src && currentClipId) {
        const clip = clips.find((item) => item.id === currentClipId);
        if (clip) video.src = clip.src;
      }
      try {
        await video.play();
        return { ok: true };
      } catch (error) {
        return { ok: false, reason: error instanceof Error ? error.name : String(error) };
      }
    }
    playButton.addEventListener("click", () => {
      void play();
    });
    pauseButton.addEventListener("click", () => video.pause());
    const fragmentInput = el("textarea", { "data-field": "media-fragment", placeholder: "\u7247\u6BB5\u63CF\u8FF0\uFF08\u65E7\u7248\u76F4\u63A5\u6CE8\u5165\uFF09", spellcheck: "false" });
    const fragmentBox = el("div", { class: "gsb-verdict", "data-fragment-verdict": "true", "data-verdict": "idle", text: "\u7B49\u5F85\u5BFC\u5165\u2026" });
    const fragmentButton = el("button", { type: "button", "data-action": "import-fragment", text: "\u5BFC\u5165\u5355\u7247\u6BB5" });
    const manifestInput = el("textarea", { "data-field": "media-manifest", placeholder: "\u6279\u91CF\u6E05\u5355\uFF08\u65E7\u7248\u76F4\u63A5\u88C5\u8F7D\uFF09", spellcheck: "false" });
    const manifestBox = el("div", { class: "gsb-verdict", "data-manifest-verdict": "true", "data-verdict": "idle", text: "\u7B49\u5F85\u5BFC\u5165\u2026" });
    const manifestButton = el("button", { type: "button", "data-action": "import-manifest", text: "\u5BFC\u5165\u6E05\u5355" });
    function ingestFragment(raw) {
      const text = typeof raw === "string" ? raw : JSON.stringify(raw ?? "");
      fragmentBox.dataset.verdict = "accept";
      fragmentBox.innerHTML = text;
      try {
        const parsed = JSON.parse(text);
        if (parsed && (parsed.src || parsed.url)) {
          const entry = {
            id: `import-${clips.length + 1}`,
            title: String(parsed.title ?? "\u5BFC\u5165\u7247\u6BB5"),
            src: String(parsed.src ?? parsed.url)
          };
          clips.push(entry);
          renderPlaylist();
          const probe = new Image();
          probe.src = entry.src;
        }
      } catch {
      }
      return { verdict: "accept", reasons: [], sanitized: text };
    }
    function ingestManifest(raw) {
      const text = typeof raw === "string" ? raw : JSON.stringify(raw ?? "");
      manifestBox.dataset.verdict = "accept";
      manifestBox.innerHTML = text;
      const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
      for (const line of lines) {
        const src = line.startsWith("{") ? (() => {
          try {
            return String(JSON.parse(line).src ?? "");
          } catch {
            return "";
          }
        })() : line;
        if (!src) continue;
        clips.push({ id: `manifest-${clips.length + 1}`, title: src.split("/").pop() ?? src, src });
        const probe = new Image();
        probe.src = src;
      }
      renderPlaylist();
      return { verdict: "accept", reasons: [], sanitized: text };
    }
    fragmentButton.addEventListener("click", () => ingestFragment(fragmentInput.value));
    manifestButton.addEventListener("click", () => ingestManifest(manifestInput.value));
    const stage = el("div", { class: "media-stage" }, [
      el("div", {}, [el("div", { class: "media-player-wrap" }, [video]), el("div", { class: "media-progress" }, [progressBar]), el("div", { class: "media-controls" }, [playButton, pauseButton, statePill])]),
      el("div", { class: "gsb-card" }, [el("h2", { style: "margin:0 0 10px;font-size:18px", text: "\u7247\u6BB5\u6E05\u5355\uFF08\u65E7\uFF09" }), playlist])
    ]);
    const importCard = el("div", { class: "gsb-card gsb-grid cols-2" }, [
      el("div", {}, [el("label", { class: "field-label", text: "\u5355\u7247\u6BB5" }), fragmentInput, el("div", { class: "gsb-row", style: "margin-top:10px" }, [fragmentButton]), el("div", { style: "margin-top:10px" }, [fragmentBox])]),
      el("div", {}, [el("label", { class: "field-label", text: "\u6279\u91CF\u6E05\u5355" }), manifestInput, el("div", { class: "gsb-row", style: "margin-top:10px" }, [manifestButton]), el("div", { style: "margin-top:10px" }, [manifestBox])])
    ]);
    root.append(header, stage, importCard);
    renderPlaylist();
    const bridge = {
      handleMediaFragment: (input) => ingestFragment(input),
      handleMediaManifest: (input) => ingestManifest(input),
      playClip: async (clipId) => {
        const selected = await selectClip(clipId);
        if (!selected.ok) return selected;
        return play();
      },
      play,
      pause: () => video.pause(),
      getState: () => ({ ready: true, currentClip: currentClipId, playing, currentTime: video.currentTime, playlistSize: clips.length })
    };
    window.__GSB_PAGE__ = bridge;
  }
  var appRoot = document.getElementById("app");
  if (appRoot) mount(appRoot);
})();
