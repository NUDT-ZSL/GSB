import { processFragment } from "../core/process.js";
import type { MapFragment } from "../core/corpus.js";

interface RenderView {
  schemaVersion: number;
  buildId: string;
  generatedAt: string;
  base: MapFragment[];
  triple: MapFragment[];
}

interface BuildManifest {
  buildId: string;
  sourceHash: string;
  entryScript?: string;
  assets: Array<{ path: string; sha256: string; size: number }>;
}

interface AuditState {
  ready: boolean;
  buildId: string;
  roundId: string;
  scale: "base" | "triple";
  viewportLabel: string;
  bandwidthLabel: string;
  total: number;
  release: number;
  quarantined: number;
  fragmentIds: string[];
}

declare global {
  interface Window {
    __MAP_TOPIC_AUDIT__?: AuditState;
    __GSB_FRAGMENT_SCRIPT_CANARY__?: unknown;
    __GSB_IMG_CANARY__?: unknown;
    __GSB_SVG_CANARY__?: unknown;
    __GSB_CLICK_CANARY__?: unknown;
  }
}

function queryValue(name: string, fallback: string): string {
  return new URLSearchParams(window.location.search).get(name) ?? fallback;
}

function createElement<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) {
    element.className = className;
  }
  if (text !== undefined) {
    element.textContent = text;
  }
  return element;
}

function renderRunMeta(
  roundId: string,
  scale: string,
  viewport: string,
  bandwidth: string,
  batch: string,
): void {
  const meta = document.getElementById("run-meta");
  if (!meta) {
    return;
  }
  const chips = [
    `轮次 ${roundId}`,
    `视口 ${viewport}`,
    `带宽 ${bandwidth}`,
    `片段量 ${scale === "triple" ? "三倍" : "基准"}`,
    `批次 ${batch === "all" ? "全部来源批次" : batch}`,
  ];
  meta.replaceChildren(
    ...chips.map((chip) => {
      const element = createElement("span", "run-chip", chip);
      element.dataset.field = "run-chip";
      return element;
    }),
  );
}

function renderSummary(fragments: MapFragment[]): { release: number; quarantined: number } {
  const summary = createElement("section", "topic-summary");
  const processed = fragments.map((fragment) => processFragment(fragment));
  const release = processed.filter((item) => item.attribution.decision === "release").length;
  const quarantined = fragments.length - release;
  const cards: Array<[string, string | number]> = [
    ["片段总数", fragments.length],
    ["可共享链接", release],
    ["隔离替换", quarantined],
    ["来源批次", new Set(fragments.map((fragment) => fragment.batchId)).size],
  ];
  for (const [label, value] of cards) {
    const card = createElement("div", "summary-card");
    card.append(createElement("span", "label", label), createElement("strong", "value", String(value)));
    summary.append(card);
  }
  const topic = document.getElementById("topic");
  topic?.prepend(summary);
  return { release, quarantined };
}

function renderBatch(batchId: string, batchTitle: string, fragments: MapFragment[]): void {
  const section = createElement("section", "batch-section");
  section.dataset.sourceBatch = batchId;
  section.dataset.batchTitle = batchTitle;

  const heading = createElement("div", "batch-heading");
  heading.append(
    createElement("h2", undefined, batchTitle),
    createElement("span", "batch-locator", `sourceBatchId=${batchId}`),
  );
  section.append(heading);

  const grid = createElement("div", "fragment-grid");
  for (const fragment of fragments) {
    const processed = processFragment(fragment);
    const attribution = processed.attribution;
    const article = createElement("article", `map-fragment is-${attribution.decision}`);
    article.dataset.fragmentId = fragment.id;
    article.dataset.sourceBatch = fragment.batchId;
    article.dataset.decision = attribution.decision;
    article.dataset.scope = attribution.scope;
    article.dataset.decodeRounds = String(attribution.decode.decodeRounds);
    if (attribution.canonicalHref) {
      article.dataset.canonicalHref = attribution.canonicalHref;
    }

    const head = createElement("div", "fragment-head");
    const place = createElement("h3", "place-name", fragment.placeName);
    place.dataset.field = "place-name";
    const sheetMeta = createElement("p", "sheet-meta");
    sheetMeta.append("图幅编号：");
    const sheet = createElement("code", "sheet-no", fragment.sheetNo);
    sheet.dataset.field = "sheet-no";
    sheetMeta.append(sheet);
    head.append(place, sheetMeta);

    const rich = createElement("div", "rich-text");
    rich.dataset.field = "rich-text";
    rich.dataset.sanitized = "true";
    rich.innerHTML = processed.sanitized.html;

    article.append(head, rich);
    grid.append(article);
  }
  section.append(grid);
  document.getElementById("topic")?.append(section);
}

async function loadBuildManifest(): Promise<BuildManifest | null> {
  try {
    const response = await fetch(new URL("BUILD_MANIFEST.json", document.baseURI), {
      cache: "no-store",
    });
    if (!response.ok) {
      return null;
    }
    return (await response.json()) as BuildManifest;
  } catch {
    return null;
  }
}

async function main(): Promise<void> {
  const roundId = queryValue("round", "local-direct");
  const scale = queryValue("scale", "base") === "triple" ? "triple" : "base";
  const batchFilter = queryValue("batch", "all");
  const viewportLabel = queryValue("viewport", window.innerWidth >= 900 ? "desktop-1440x900" : "mobile-390x844");
  const bandwidthLabel = queryValue("bandwidth", "broadband");

  renderRunMeta(roundId, scale, viewportLabel, bandwidthLabel, batchFilter);

  const topic = document.getElementById("topic");
  if (!topic) {
    throw new Error("missing #topic root");
  }

  try {
    const viewResponse = await fetch(new URL("data/render-view.json", document.baseURI), {
      cache: "no-store",
    });
    if (!viewResponse.ok) {
      throw new Error(`render-view.json HTTP ${viewResponse.status}`);
    }
    const view = (await viewResponse.json()) as RenderView;
    const manifest = await loadBuildManifest();
    const selectedAll = view[scale];
    const selected = batchFilter === "all"
      ? selectedAll
      : selectedAll.filter((fragment) => fragment.batchId === batchFilter);

    const buildBadge = document.getElementById("build-badge");
    if (buildBadge) {
      buildBadge.textContent = `build=${manifest?.buildId ?? view.buildId} · source=${manifest?.sourceHash.slice(0, 12) ?? "unknown"} · ${selected.length} fragments`;
      buildBadge.dataset.buildId = manifest?.buildId ?? view.buildId;
      buildBadge.dataset.entryScript = manifest?.entryScript ?? "";
    }

    const summary = renderSummary(selected);
    const batchIds = [...new Set(selected.map((fragment) => fragment.batchId))];
    for (const batchId of batchIds) {
      const batchFragments = selected.filter((fragment) => fragment.batchId === batchId);
      const batchTitle = batchFragments[0]
        ? `来源批次 ${batchId}`
        : batchId;
      renderBatch(batchId, batchTitle, batchFragments);
    }

    const state: AuditState = {
      ready: true,
      buildId: manifest?.buildId ?? view.buildId,
      roundId,
      scale,
      viewportLabel,
      bandwidthLabel,
      total: selected.length,
      release: summary.release,
      quarantined: summary.quarantined,
      fragmentIds: selected.map((fragment) => fragment.id),
    };
    window.__MAP_TOPIC_AUDIT__ = state;
    document.documentElement.dataset.auditReady = "true";
  } catch (error) {
    const message = error instanceof Error ? error.stack ?? error.message : String(error);
    const errorBox = createElement("section", "page-error", `专题页渲染失败：\n${message}`);
    topic.replaceChildren(errorBox);
    document.documentElement.dataset.auditReady = "error";
    throw error;
  }
}

void main();
