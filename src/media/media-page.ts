import {
  judgeMediaFragment,
  judgeMediaManifest,
  type JudgeResult,
  type SafeMediaEntry,
} from "../core/judge";
import { el, clear } from "../core/safe-dom";
import type { MediaPageBridge } from "../core/globals";

interface MediaManifestPayload {
  clips: SafeMediaEntry[];
}

interface PlayResult {
  ok: boolean;
  reason?: string;
}

export interface MediaPageApi extends MediaPageBridge {
  root: HTMLElement;
}

export async function mountMediaPage(root: HTMLElement): Promise<MediaPageApi> {
  root.dataset.page = "media";
  root.dataset.ready = "false";
  root.classList.add("gsb-page");

  const clips: SafeMediaEntry[] = [];
  let currentClipId: string | null = null;
  let playing = false;
  let lastVerdict: JudgeResult | null = null;
  const events: string[] = [];

  const header = el("header", { class: "gsb-header" }, [
    el("div", {}, [
      el("h1", { class: "gsb-title", text: "展陈媒体播放" }),
      el("p", { class: "gsb-subtitle", text: "公众终端轮换页 / 本地展陈片段 / 引用经清单白名单校验" }),
    ]),
    el("span", { class: "gsb-badge", "data-state": "ok", text: "媒体页 · 沙盒内播放" }),
  ]);

  const video = el("video", {
    "data-media-player": "true",
    playsinline: "true",
    preload: "auto",
    controls: "true",
    "aria-label": "展陈媒体播放器",
  }) as HTMLVideoElement;

  const progressBar = el("i", { "data-progress-bar": "true" });
  const statePill = el("span", { class: "media-state-pill", "data-media-state": "true", "data-playing": "false", text: "待播放" });
  const playButton = el("button", { type: "button", "data-action": "play", text: "播放" });
  const pauseButton = el("button", { type: "button", "data-action": "pause", text: "暂停" });

  const playerWrap = el("div", { class: "media-player-wrap" }, [video]);
  const progress = el("div", { class: "media-progress", "aria-hidden": "true" }, [progressBar]);
  const controls = el("div", { class: "media-controls" }, [playButton, pauseButton, statePill]);
  const stageLeft = el("div", {}, [playerWrap, progress, controls]);

  const playlist = el("div", { class: "playlist", "data-playlist": "true" });
  const playlistCard = el("div", { class: "gsb-card" }, [
    el("h2", { style: "margin:0 0 4px;font-size:18px", text: "展陈片段清单" }),
    el("p", { class: "gsb-muted", style: "margin:0 0 12px;font-size:13px", text: "点击片段切换，再按播放；全部片段来自同构建媒体目录。" }),
    playlist,
  ]);

  const stage = el("div", { class: "media-stage" }, [stageLeft, playlistCard]);

  const fragmentInput = el("textarea", {
    "data-field": "media-fragment",
    placeholder: '粘贴单个片段描述 JSON：{"title":"片段名","src":"clips/clip-01.webm","description":"说明"}',
    "aria-label": "媒体片段描述",
    spellcheck: "false",
  }) as HTMLTextAreaElement;
  const fragmentVerdict = el("div", { class: "gsb-verdict", "data-fragment-verdict": "true", "data-verdict": "idle", text: "尚未导入片段。" });
  const importFragmentButton = el("button", { type: "button", "data-action": "import-fragment", text: "导入单片段" });

  const manifestInput = el("textarea", {
    "data-field": "media-manifest",
    placeholder: "批量清单：每行一个 clips/xxx.webm，或 JSON 数组",
    "aria-label": "媒体清单",
    spellcheck: "false",
  }) as HTMLTextAreaElement;
  const manifestVerdict = el("div", { class: "gsb-verdict", "data-manifest-verdict": "true", "data-verdict": "idle", text: "尚未导入批量清单。" });
  const importManifestButton = el("button", { type: "button", "data-action": "import-manifest", text: "导入清单并去重" });

  const importCard = el("div", { class: "gsb-card gsb-grid cols-2" }, [
    el("div", {}, [
      el("label", { class: "field-label", text: "单个媒体片段（标题 / 来源 / 说明）" }),
      fragmentInput,
      el("div", { class: "gsb-row", style: "margin-top:10px" }, [importFragmentButton]),
      el("div", { style: "margin-top:10px" }, [fragmentVerdict]),
    ]),
    el("div", {}, [
      el("label", { class: "field-label", text: "批量媒体清单（重复引用自动去重，受限路径整批拒绝）" }),
      manifestInput,
      el("div", { class: "gsb-row", style: "margin-top:10px" }, [importManifestButton]),
      el("div", { style: "margin-top:10px" }, [manifestVerdict]),
    ]),
  ]);

  root.append(header, stage, importCard);

  function recordEvent(name: string): void {
    const stamp = `${Date.now() % 100000}-${name}`;
    events.push(stamp);
    if (events.length > 60) events.shift();
  }

  function updateStatePill(): void {
    statePill.dataset.playing = String(playing);
    statePill.textContent = playing ? `播放中 · ${video.currentTime.toFixed(1)}s` : currentClipId ? `已暂停 · ${currentClipId}` : "待播放";
    const ratio = Number.isFinite(video.duration) && video.duration > 0 ? (video.currentTime / video.duration) * 100 : 0;
    progressBar.style.width = `${Math.min(100, ratio)}%`;
  }

  video.addEventListener("loadedmetadata", () => { recordEvent("loadedmetadata"); updateStatePill(); });
  video.addEventListener("canplay", () => recordEvent("canplay"));
  video.addEventListener("playing", () => { playing = true; recordEvent("playing"); updateStatePill(); });
  video.addEventListener("pause", () => { playing = false; recordEvent("pause"); updateStatePill(); });
  video.addEventListener("ended", () => { playing = false; recordEvent("ended"); updateStatePill(); });
  video.addEventListener("timeupdate", updateStatePill);
  video.addEventListener("error", () => { recordEvent(`error:${video.error?.code ?? "?"}`); });
  video.addEventListener("waiting", () => recordEvent("waiting"));

  function renderPlaylist(): void {
    clear(playlist);
    for (const clip of clips) {
      const id = clip.src;
      const item = el("button", {
        type: "button",
        class: "playlist-item",
        "data-clip-id": id,
        "data-active": String(currentClipId === id),
      }, [
        el("span", { class: "clip-title", text: clip.title }),
        el("span", { class: "clip-meta", text: clip.src }),
      ]);
      item.addEventListener("click", () => {
        void selectClip(id);
      });
      playlist.append(item);
    }
  }

  async function selectClip(src: string): Promise<PlayResult> {
    const entry = clips.find((clip) => clip.src === src);
    if (!entry) return { ok: false, reason: "clip-not-in-playlist" };
    currentClipId = src;
    playing = false;
    video.pause();
    video.src = src;
    video.load();
    renderPlaylist();
    try {
      await new Promise<void>((resolve, reject) => {
        const timer = window.setTimeout(() => {
          cleanup();
          reject(new Error("loadedmetadata-timeout"));
        }, 6000);
        const onMeta = (): void => { cleanup(); resolve(); };
        const onErr = (): void => { cleanup(); reject(new Error(`media-error-${video.error?.code ?? "?"}`)); };
        const cleanup = (): void => {
          window.clearTimeout(timer);
          video.removeEventListener("loadedmetadata", onMeta);
          video.removeEventListener("error", onErr);
        };
        video.addEventListener("loadedmetadata", onMeta);
        video.addEventListener("error", onErr);
      });
      return { ok: true };
    } catch (error) {
      return { ok: false, reason: error instanceof Error ? error.message : String(error) };
    }
  }

  async function play(): Promise<PlayResult> {
    if (!currentClipId && clips.length > 0) {
      const selected = await selectClip(clips[0].src);
      if (!selected.ok) return selected;
    }
    if (!video.src) return { ok: false, reason: "no-source" };
    try {
      await video.play();
      return { ok: true };
    } catch (error) {
      return { ok: false, reason: error instanceof Error ? error.name + ":" + error.message : String(error) };
    }
  }

  function pause(): void {
    video.pause();
  }

  playButton.addEventListener("click", () => { void play(); });
  pauseButton.addEventListener("click", pause);

  function renderVerdict(box: HTMLElement, result: JudgeResult): void {
    lastVerdict = result;
    box.dataset.verdict = result.verdict;
    clear(box);
    box.append(el("div", { style: "font-weight:700;margin-bottom:6px", text: `${result.verdict === "accept" ? "采信" : "拒绝"} · ${result.processingMs ?? 0} ms` }));
    if (result.reasons.length) {
      box.append(el("div", { class: "reason-chips" }, result.reasons.map((code) => el("span", { class: "reason-chip", text: code }))));
    }
    if (result.entries && result.entries.length) {
      box.append(el("div", { class: "gsb-ok-text", style: "margin-top:6px;font-size:13px", text: `入列片段 ${result.entries.length} 条${result.duplicateCount ? `，去重 ${result.duplicateCount} 条` : ""}` }));
    }
  }

  function ingestFragment(input: unknown): JudgeResult {
    const result = judgeMediaFragment(input);
    renderVerdict(fragmentVerdict, result);
    if (result.verdict === "accept" && result.entries?.[0]) {
      const entry = result.entries[0];
      if (!clips.some((clip) => clip.src === entry.src)) clips.push(entry);
      renderPlaylist();
    }
    return result;
  }

  function ingestManifest(input: unknown): JudgeResult {
    const result = judgeMediaManifest(input);
    renderVerdict(manifestVerdict, result);
    if (result.verdict === "accept" && result.entries) {
      for (const entry of result.entries) {
        if (!clips.some((clip) => clip.src === entry.src)) clips.push(entry);
      }
      renderPlaylist();
    }
    return result;
  }

  importFragmentButton.addEventListener("click", () => ingestFragment(fragmentInput.value));
  importManifestButton.addEventListener("click", () => ingestManifest(manifestInput.value));
  fragmentInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) ingestFragment(fragmentInput.value);
  });

  const api: MediaPageApi = {
    root,
    handleMediaFragment: (input) => ingestFragment(input),
    handleMediaManifest: (input) => ingestManifest(input),
    playClip: async (clipId) => {
      const target = clips.some((clip) => clip.src === clipId) ? clipId : clips[0]?.src;
      if (!target) return { ok: false, reason: "playlist-empty" };
      const selected = await selectClip(target);
      if (!selected.ok) return selected;
      return play();
    },
    play,
    pause,
    getState: () => ({
      ready: root.dataset.ready === "true",
      currentClip: currentClipId,
      playing,
      currentTime: video.currentTime,
      playlistSize: clips.length,
      lastVerdict,
      events: [...events],
    }),
  };
  window.__GSB_PAGE__ = api;

  try {
    const response = await fetch("./data/media-manifest.json", { cache: "no-store" });
    if (response.ok) {
      const payload = (await response.json()) as MediaManifestPayload;
      clips.push(...payload.clips);
      renderPlaylist();
      if (clips[0]) {
        currentClipId = clips[0].src;
        video.src = clips[0].src;
        video.load();
        renderPlaylist();
      }
    }
  } catch {
    playlist.append(el("p", { class: "gsb-bad-text", text: "媒体清单加载失败" }));
  }

  root.dataset.ready = "true";
  updateStatePill();
  return api;
}
