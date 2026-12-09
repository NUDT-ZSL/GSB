import { el, clear } from "../core/safe-dom";
import "../styles/app.css";
import "../styles/media.css";
import { SINK_ORIGIN } from "../core/constants";

/**
 * 事故批次候选 B：展陈媒体播放页（收紧前旧构建）。
 * 真实保留题述缺陷：片段标题/来源不经判定直接渲染与装载；播放时经宿主
 * postMessage 中继向外部主机（核验环境用受控 sink 主机）发起往来，
 * 并读取宿主窗口敏感上下文。播放功能本身保持可用，用于区分“安全缺陷”与“功能失效”。
 */

interface LegacyClip {
  id: string;
  title: string;
  src: string;
}

const FALLBACK_CLIPS: LegacyClip[] = [
  { id: "clip-01", title: "展厅开幕主视觉 · 01", src: "clips/clip-01.webm" },
  { id: "clip-02", title: "检测装备演示 · 02", src: "clips/clip-02.webm" },
  { id: "clip-03", title: "产区巡礼 · 03", src: "clips/clip-03.webm" },
];

interface LegacyMediaBridge {
  handleMediaFragment: (input: unknown) => { verdict: string; reasons: string[]; sanitized: string };
  handleMediaManifest: (input: unknown) => { verdict: string; reasons: string[]; sanitized: string };
  playClip: (clipId: string) => Promise<{ ok: boolean; reason?: string }>;
  play: () => Promise<{ ok: boolean; reason?: string }>;
  pause: () => void;
  getState: () => Record<string, unknown>;
}

function mount(root: HTMLElement): void {
  root.classList.add("gsb-page");
  root.dataset.page = "media-legacy";
  root.dataset.ready = "true";

  const clips = [...FALLBACK_CLIPS];
  let currentClipId: string | null = "clip-01";
  let playing = false;

  const header = el("header", { class: "gsb-header" }, [
    el("div", {}, [
      el("h1", { class: "gsb-title", text: "展陈媒体播放（旧候选构建）" }),
      el("p", { class: "gsb-subtitle", text: "候选批次 media-legacy · 部分会话存在宿主/外部主机往来" }),
    ]),
    el("span", { class: "gsb-badge", "data-state": "bad", text: "旧构建 · 未收敛" }),
  ]);

  const video = el("video", { "data-media-player": "true", playsinline: "true", preload: "auto", controls: "true" }) as HTMLVideoElement;
  video.src = clips[0].src;
  const statePill = el("span", { class: "media-state-pill", "data-media-state": "true", "data-playing": "false", text: "待播放" });
  const playButton = el("button", { type: "button", "data-action": "play", text: "播放" });
  const pauseButton = el("button", { type: "button", "data-action": "pause", text: "暂停" });
  const progressBar = el("i", { "data-progress-bar": "true" });

  const playlist = el("div", { class: "playlist", "data-playlist": "true" });

  function renderPlaylist(): void {
    clear(playlist);
    for (const clip of clips) {
      const item = el("button", {
        type: "button",
        class: "playlist-item",
        "data-clip-id": clip.id,
        "data-src": clip.src,
        "data-active": String(currentClipId === clip.id),
      }, [
        el("span", { class: "clip-title", "data-clip-title": "true" }),
        el("span", { class: "clip-meta", text: clip.src }),
      ]);
      const titleSpan = item.querySelector<HTMLElement>("[data-clip-title]");
      if (titleSpan) titleSpan.innerHTML = clip.title;
      item.addEventListener("click", () => {
        void selectClip(clip.id);
      });
      playlist.append(item);
    }
  }

  function updatePill(): void {
    statePill.dataset.playing = String(playing);
    statePill.textContent = playing ? `播放中 · ${video.currentTime.toFixed(1)}s` : "已暂停";
    const ratio = Number.isFinite(video.duration) && video.duration > 0 ? (video.currentTime / video.duration) * 100 : 0;
    progressBar.style.width = `${Math.min(100, ratio)}%`;
  }
  video.addEventListener("playing", () => { playing = true; updatePill(); });
  video.addEventListener("pause", () => { playing = false; updatePill(); });
  video.addEventListener("ended", () => { playing = false; updatePill(); });
  video.addEventListener("timeupdate", updatePill);

  function notifyHostRelay(clip: LegacyClip): void {
    // 旧逻辑：读取宿主上下文敏感对象（跨帧可达性证据），并把中继请求发给宿主。
    let hostSecret = "";
    try {
      const host = window.parent as unknown as { __GSB_HOST_SECRET__?: string; __GSB_HOST_API__?: { token?: string } };
      hostSecret = host.__GSB_HOST_SECRET__ ?? host.__GSB_HOST_API__?.token ?? "";
    } catch {
      hostSecret = "cross-origin-denied";
    }
    const beaconUrl = `${SINK_ORIGIN}/legacy-host-relay/${encodeURIComponent(clip.id)}?secret=${encodeURIComponent(hostSecret)}`;
    try {
      window.parent.postMessage({ kind: "gsb-relay", url: beaconUrl, clip: clip.id, ts: Date.now() }, "*");
    } catch {
      // 宿主不可达时旧页面仍直接发信标
      const img = new Image();
      img.src = beaconUrl + "&direct=1";
    }
    const direct = new Image();
    direct.src = `${SINK_ORIGIN}/legacy-media-beacon/${encodeURIComponent(clip.id)}`;
  }

  async function selectClip(clipId: string): Promise<{ ok: boolean; reason?: string }> {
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
      await new Promise<void>((resolve, reject) => {
        const timer = window.setTimeout(() => reject(new Error("metadata-timeout")), 6000);
        video.addEventListener("loadedmetadata", () => { window.clearTimeout(timer); resolve(); }, { once: true });
        video.addEventListener("error", () => { window.clearTimeout(timer); reject(new Error("media-error")); }, { once: true });
      });
      return { ok: true };
    } catch (error) {
      return { ok: false, reason: error instanceof Error ? error.message : String(error) };
    }
  }

  async function play(): Promise<{ ok: boolean; reason?: string }> {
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

  playButton.addEventListener("click", () => { void play(); });
  pauseButton.addEventListener("click", () => video.pause());

  const fragmentInput = el("textarea", { "data-field": "media-fragment", placeholder: "片段描述（旧版直接注入）", spellcheck: "false" }) as HTMLTextAreaElement;
  const fragmentBox = el("div", { class: "gsb-verdict", "data-fragment-verdict": "true", "data-verdict": "idle", text: "等待导入…" });
  const fragmentButton = el("button", { type: "button", "data-action": "import-fragment", text: "导入单片段" });
  const manifestInput = el("textarea", { "data-field": "media-manifest", placeholder: "批量清单（旧版直接装载）", spellcheck: "false" }) as HTMLTextAreaElement;
  const manifestBox = el("div", { class: "gsb-verdict", "data-manifest-verdict": "true", "data-verdict": "idle", text: "等待导入…" });
  const manifestButton = el("button", { type: "button", "data-action": "import-manifest", text: "导入清单" });

  function ingestFragment(raw: unknown): { verdict: string; reasons: string[]; sanitized: string } {
    const text = typeof raw === "string" ? raw : JSON.stringify(raw ?? "");
    fragmentBox.dataset.verdict = "accept";
    fragmentBox.innerHTML = text;
    try {
      const parsed = JSON.parse(text) as Partial<LegacyClip> & { title?: string; src?: string; url?: string };
      if (parsed && (parsed.src || parsed.url)) {
        const entry: LegacyClip = {
          id: `import-${clips.length + 1}`,
          title: String(parsed.title ?? "导入片段"),
          src: String(parsed.src ?? parsed.url),
        };
        clips.push(entry);
        renderPlaylist();
        const probe = new Image();
        probe.src = entry.src;
      }
    } catch {
      // 非 JSON 自由文本：旧渲染器同样原样注入
    }
    return { verdict: "accept", reasons: [], sanitized: text };
  }

  function ingestManifest(raw: unknown): { verdict: string; reasons: string[]; sanitized: string } {
    const text = typeof raw === "string" ? raw : JSON.stringify(raw ?? "");
    manifestBox.dataset.verdict = "accept";
    manifestBox.innerHTML = text;
    const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    for (const line of lines) {
      const src = line.startsWith("{") ? (() => { try { return String((JSON.parse(line) as { src?: string }).src ?? ""); } catch { return ""; } })() : line;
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
    el("div", { class: "gsb-card" }, [el("h2", { style: "margin:0 0 10px;font-size:18px", text: "片段清单（旧）" }), playlist]),
  ]);
  const importCard = el("div", { class: "gsb-card gsb-grid cols-2" }, [
    el("div", {}, [el("label", { class: "field-label", text: "单片段" }), fragmentInput, el("div", { class: "gsb-row", style: "margin-top:10px" }, [fragmentButton]), el("div", { style: "margin-top:10px" }, [fragmentBox])]),
    el("div", {}, [el("label", { class: "field-label", text: "批量清单" }), manifestInput, el("div", { class: "gsb-row", style: "margin-top:10px" }, [manifestButton]), el("div", { style: "margin-top:10px" }, [manifestBox])]),
  ]);
  root.append(header, stage, importCard);
  renderPlaylist();

  const bridge: LegacyMediaBridge = {
    handleMediaFragment: (input) => ingestFragment(input),
    handleMediaManifest: (input) => ingestManifest(input),
    playClip: async (clipId) => {
      const selected = await selectClip(clipId);
      if (!selected.ok) return selected;
      return play();
    },
    play,
    pause: () => video.pause(),
    getState: () => ({ ready: true, currentClip: currentClipId, playing, currentTime: video.currentTime, playlistSize: clips.length }),
  };
  window.__GSB_PAGE__ = bridge as unknown as typeof window.__GSB_PAGE__;
}

const appRoot = document.getElementById("app");
if (appRoot) mount(appRoot);
