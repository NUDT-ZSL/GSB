import corpusData from "../data/corpus.json";
import contractData from "../data/site-contract.json";
import { analyzeFragment } from "./fragment-policy";
import type {
  ContractName,
  Corpus,
  CorpusFragment,
  FragmentAnalysis,
  InteractionReading,
  ObjectReading,
  SiteContract,
  SiteRuntimeState
} from "./types";
import "./styles.css";

declare global {
  interface Window {
    __runInteractionProbe__?: () => Promise<InteractionReading>;
  }
}

const corpus = corpusData as Corpus;
const contract = contractData as SiteContract;
const params = new URLSearchParams(window.location.search);
const mode = params.get("mode") ?? "publish";
const onlyFragment = params.get("fragment");

interface SpeciesEntry {
  id: string;
  commonName: string;
  latinName: string;
  habitat: string;
  plate: string;
}

const species: SpeciesEntry[] = [
  { id: "erythraeus", commonName: "赤腹松鼠", latinName: "Callosciurus erythraeus", habitat: "低山阔叶林", plate: "05" },
  { id: "spermophilus", commonName: "岩松鼠", latinName: "Sciurotamias davidianus", habitat: "裸岩与疏林", plate: "06" },
  { id: "trogopterus", commonName: "复齿鼯鼠", latinName: "Trogopterus xanthipes", habitat: "峭壁岩缝", plate: "07" },
  { id: "rhinolophus", commonName: "中华菊头蝠", latinName: "Rhinolophus sinicus", habitat: "洞穴与旧屋", plate: "08" },
  { id: "murinus", commonName: "小臭鼩", latinName: "Suncus murinus", habitat: "湿润灌丛", plate: "09" },
  { id: "leucogaster", commonName: "白腹巨鼠", latinName: "Niviventer leucogaster", habitat: "山地常绿林", plate: "10" },
  { id: "macrotis", commonName: "大耳姬鼠", latinName: "Apodemus peninsulae", habitat: "针阔混交林", plate: "11" },
  { id: "petaurista", commonName: "灰鼯鼠", latinName: "Petaurista xanthotis", habitat: "高海拔针叶林", plate: "12" },
  { id: "ferrumequinum", commonName: "大马蹄蝠", latinName: "Rhinolophus ferrumequinum", habitat: "岩洞入口", plate: "13" },
  { id: "melanogaster", commonName: "黑腹绒鼠", latinName: "Eothenomys melanogaster", habitat: "冷杉林缘", plate: "14" }
];

const speciesEntries = corpus.fragments.length;
const analyses = corpus.fragments.map((fragment) => analyzeFragment(fragment, contract.globalNames));

function countByStatus(status: FragmentAnalysis["finalStatus"]): number {
  return analyses.filter((analysis) => analysis.finalStatus === status).length;
}

function fragmentCard(fragment: CorpusFragment, analysis: FragmentAnalysis): string {
  return `
    <article class="fragment-card" data-fragment-id="${fragment.id}">
      <header>
        <span class="fragment-id">${fragment.id}</span>
        <strong>${escapeHtml(fragment.title)}</strong>
        <small>${escapeHtml(fragment.source)}</small>
      </header>
      <div class="fragment-content">${analysis.sanitizedHtml}</div>
      <footer>已通过名称审计 · ${analysis.processingMs.toFixed(2)} ms</footer>
    </article>
  `;
}

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function shouldRenderFragment(analysis: FragmentAnalysis): boolean {
  if (analysis.finalStatus === "rejected") return false;
  if (onlyFragment) return analysis.fragmentId === onlyFragment;
  return mode !== "baseline";
}

function speciesItem(speciesEntry: SpeciesEntry, index: number): string {
  return `
    <button class="species-entry" data-species-id="${speciesEntry.id}" aria-pressed="${index === 0 ? "true" : "false"}">
      <span class="species-index">${speciesEntry.plate}</span>
      <span class="species-name">${speciesEntry.commonName}</span>
      <span class="species-habitat">${speciesEntry.habitat}</span>
    </button>
  `;
}

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Missing #app");

const renderedFragments = analyses.filter(shouldRenderFragment);
app.innerHTML = `
  <section class="intro-band">
    <div>
      <p class="eyebrow">FIELD OBSERVATION / 2026</p>
      <h1>林缘样区物种图鉴</h1>
      <p class="intro-copy">协作片段先经精确全局名审计，再进入详情页。当前批次 <strong>${speciesEntries}</strong> 条说明，<strong>${renderedFragments.length}</strong> 条进入本轮视图。</p>
    </div>
    <div class="batch-stamp" aria-label="片段准入统计">
      <span><b>${countByStatus("accepted")}</b> 直接拼入</span>
      <span><b>${countByStatus("downgraded")}</b> 安全降级</span>
      <span><b>${countByStatus("rejected")}</b> 退回</span>
    </div>
  </section>

  <section class="species-rail" aria-label="首屏可见物种条目">
    <header class="rail-heading">
      <h2>物种条目</h2>
      <span>${species.length} 条记录 · 点击切换当前条目</span>
    </header>
    <div class="species-grid">
      ${species.map(speciesItem).join("")}
    </div>
  </section>

  <section class="fragment-section" aria-labelledby="fragment-title">
    <header class="section-heading">
      <div>
        <p class="eyebrow">COLLABORATIVE NOTES</p>
        <h2 id="fragment-title">协作说明与准入结果</h2>
      </div>
      <a class="text-link" href="/audit.html">查看逐条审计 <span aria-hidden="true">→</span></a>
    </header>
    <div id="fragmentHost" class="fragment-grid">
      ${renderedFragments.map((analysis) => {
        const fragment = corpus.fragments.find((entry) => entry.id === analysis.fragmentId);
        return fragment ? fragmentCard(fragment, analysis) : "";
      }).join("")}
    </div>
    ${renderedFragments.length === 0 ? `<p class="empty-state">${mode === "baseline" ? "对照会话未注入任何协作片段。" : "指定片段未通过准入或被过滤。"}</p>` : ""}
  </section>

  <section id="detailCard" class="detail-card" aria-labelledby="species-title">
    <div class="plate-column">
      <figure class="species-plate">
        <img id="speciesGallery" data-site-object="speciesGallery" src="/media/field-guide-plate.svg" alt="赤腹松鼠田野图版">
        <figcaption><span>PLATE 05</span><span>林缘样区 / 红外相机</span></figcaption>
      </figure>
      <div class="plate-note">
        <span class="note-dot" aria-hidden="true"></span>
        图像为协作网络田野图版，仅用于识别辅助。
      </div>
    </div>

    <div class="detail-column">
      <header class="species-heading">
        <p class="eyebrow">SCIURIDAE · 树松鼠属</p>
        <h2 id="species-title"><span id="selectedSpeciesName">赤腹松鼠</span> <i>Callosciurus erythraeus</i></h2>
        <p class="species-summary">树栖型松鼠，腹部栗红，尾毛蓬松。本站记录集中于低山常绿阔叶林与林缘灌丛。</p>
      </header>

      <section class="key-panel" aria-labelledby="key-heading">
        <div class="panel-heading">
          <h3 id="key-heading">识别键</h3>
          <span>4 项</span>
        </div>
        <ul id="speciesIdentificationKey" data-site-object="speciesIdentificationKey" class="identification-key">
          <li><b>01</b><span>体长 16—22 cm，头身比例紧凑</span></li>
          <li><b>02</b><span>耳缘无显著簇毛，耳壳圆</span></li>
          <li><b>03</b><span>尾毛蓬松，尾长接近体长</span></li>
          <li><b>04</b><span>低山阔叶林带，多在树干中上层活动</span></li>
        </ul>
      </section>

      <section class="legend-panel" aria-labelledby="legend-heading">
        <div class="panel-heading">
          <h3 id="legend-heading">图例容器</h3>
          <span>滚动定位</span>
        </div>
        <div class="legend-tabs" role="group" aria-label="图例定位">
          ${Array.from({ length: 6 }, (_, index) => `
            <button type="button" data-legend-jump="${index}" aria-pressed="${index === 0 ? "true" : "false"}">${String(index + 1).padStart(2, "0")}</button>
          `).join("")}
        </div>
        <div id="speciesLegend" data-site-object="speciesLegend" class="legend-container" tabindex="0">
          <article id="legend-notes" data-legend-index="0"><strong>确认记录</strong><p>实线轨迹与当日样线复核一致。</p></article>
          <article data-legend-index="1"><strong>待复核</strong><p>虚线表示仅有红外影像或足迹记录。</p></article>
          <article data-legend-index="2"><strong>红外点位</strong><p>圆点为已布设并回收数据的相机位置。</p></article>
          <article data-legend-index="3"><strong>足迹食痕</strong><p>三角标记表示未直接观察个体的间接记录。</p></article>
          <article data-legend-index="4"><strong>样区边界</strong><p>点划线为协作调查样区的共同边界。</p></article>
          <article data-legend-index="5"><strong>复核状态</strong><p>绿色描边表示至少由两家协作方交叉复核。</p></article>
        </div>
        <p class="legend-readout" aria-live="polite">当前定位：<strong id="legendActiveLabel">01 · 确认记录</strong></p>
      </section>

      <section class="tools-panel">
        <a id="offlineMaterialEntry" data-site-object="offlineMaterialEntry" class="offline-link" href="/offline/species-field-guide.txt" download>
          <span class="offline-icon" aria-hidden="true">↓</span>
          <span><strong>离线资料入口</strong><small>下载本页识别键与图例 TXT</small></span>
          <span aria-hidden="true">↗</span>
        </a>
        <form id="speciesSearchForm" data-site-object="speciesSearchForm" class="search-form">
          <label for="speciesQuery">按名称检索物种</label>
          <div class="search-row">
            <input id="speciesQuery" name="q" type="search" placeholder="例如：松鼠" autocomplete="off">
            <button type="submit">检索</button>
          </div>
          <p id="searchResult" class="search-result" aria-live="polite">等待检索</p>
        </form>
      </section>
    </div>
  </section>
`;

function actualType(value: unknown): string {
  if (value === null) return "null";
  if (value === undefined) return "undefined";
  const constructorName = (value as { constructor?: { name?: string } }).constructor?.name;
  return constructorName || Object.prototype.toString.call(value).slice(8, -1);
}

function valueSignature(value: unknown): string {
  if (value instanceof Element) {
    const href = value instanceof HTMLAnchorElement ? value.href : "";
    const src = value instanceof HTMLImageElement ? value.src : "";
    return [
      value.tagName,
      `role=${value.getAttribute("data-site-object") ?? "none"}`,
      `id=${value.id || "none"}`,
      href && `href=${href}`,
      src && `src=${src}`,
      `text=${(value.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 120)}`
    ].filter(Boolean).join("|");
  }
  if (value instanceof HTMLCollection) {
    return `HTMLCollection:${value.length}:${Array.from(value).map((item) => item.tagName).join(",")}`;
  }
  return String(value).slice(0, 160);
}

function readSiteObjects(): ObjectReading[] {
  const globals = window as unknown as Record<string, unknown>;
  return contract.globalNames.map((entry: ContractName) => {
    const candidate = globals[entry.name];
    const element = candidate instanceof Element ? candidate : null;
    const siteObject = element?.getAttribute("data-site-object") ?? null;
    return {
      name: entry.name,
      expectedType: entry.expectedType,
      actualType: actualType(candidate),
      tagName: element?.tagName ?? null,
      siteObject,
      valueSignature: valueSignature(candidate),
      ownership: siteObject === entry.name ? "site" : candidate === undefined ? "missing" : "fragment"
    };
  });
}

function updateSelectedSpecies(name: string): void {
  const target = document.querySelector("#selectedSpeciesName");
  if (target) target.textContent = name;
}

document.querySelectorAll<HTMLButtonElement>(".species-entry").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll<HTMLButtonElement>(".species-entry").forEach((entry) => {
      entry.setAttribute("aria-pressed", entry === button ? "true" : "false");
    });
    const entry = species.find((item) => item.id === button.dataset.speciesId);
    if (entry) updateSelectedSpecies(entry.commonName);
  });
});

function initializeSite(): SiteRuntimeState {
  const globals = window as unknown as Record<string, unknown>;
  const identificationKey = globals.speciesIdentificationKey as HTMLUListElement;
  const legendContainer = globals.speciesLegend as HTMLDivElement;
  const offlineEntry = globals.offlineMaterialEntry as HTMLAnchorElement;
  const searchForm = globals.speciesSearchForm as HTMLFormElement;
  const gallery = globals.speciesGallery as HTMLImageElement;

  if (!(identificationKey instanceof HTMLUListElement)) {
    throw new Error("Identification key global is not an HTMLUListElement");
  }
  if (!(legendContainer instanceof HTMLDivElement)) {
    throw new Error("Legend global is not an HTMLDivElement");
  }
  if (!(offlineEntry instanceof HTMLAnchorElement)) {
    throw new Error("Offline material global is not an HTMLAnchorElement");
  }
  if (!(searchForm instanceof HTMLFormElement)) {
    throw new Error("Search global is not an HTMLFormElement");
  }
  if (!(gallery instanceof HTMLImageElement)) {
    throw new Error("Gallery global is not an HTMLImageElement");
  }

  const interaction: InteractionReading = {
    identificationKey: {
      itemCount: identificationKey.querySelectorAll("li").length,
      text: (identificationKey.textContent ?? "").trim().replace(/\s+/g, " ")
    },
    legendScroll: { index: 0, scrollTop: legendContainer.scrollTop, activeIndex: 0 },
    offlineMaterial: {
      href: offlineEntry.href,
      resolvedPath: new URL(offlineEntry.href).pathname
    },
    speciesSearch: { query: "", result: "等待检索", resultCount: 0 }
  };

  const legendArticles = Array.from(legendContainer.querySelectorAll<HTMLElement>("[data-legend-index]"));
  const jumpButtons = Array.from(document.querySelectorAll<HTMLButtonElement>("[data-legend-jump]"));
  jumpButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const index = Number(button.dataset.legendJump ?? 0);
      const target = legendArticles.find((article) => Number(article.dataset.legendIndex) === index);
      if (!target) return;
      const delta = target.getBoundingClientRect().top - legendContainer.getBoundingClientRect().top;
      legendContainer.scrollTop += delta;
      jumpButtons.forEach((entry) => entry.setAttribute("aria-pressed", entry === button ? "true" : "false"));
      const label = document.querySelector("#legendActiveLabel");
      if (label) label.textContent = `${String(index + 1).padStart(2, "0")} · ${target.querySelector("strong")?.textContent ?? "图例"}`;
      interaction.legendScroll = {
        index,
        scrollTop: Math.round(legendContainer.scrollTop),
        activeIndex: index
      };
    });
  });

  searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const input = searchForm.querySelector<HTMLInputElement>("input[name=q]");
    const query = input?.value.trim() ?? "";
    const matches = species.filter((entry) => entry.commonName.includes(query) || entry.latinName.toLowerCase().includes(query.toLowerCase()));
    const result = query
      ? matches.length > 0
        ? `命中 ${matches.length} 条：${matches.slice(0, 3).map((entry) => entry.commonName).join("、")}`
        : "未找到匹配条目"
      : "请输入物种名称";
    const resultElement = document.querySelector("#searchResult");
    if (resultElement) resultElement.textContent = result;
    interaction.speciesSearch = { query, result, resultCount: matches.length };
  });

  window.__runInteractionProbe__ = async () => {
    const jump = document.querySelector<HTMLButtonElement>('[data-legend-jump="4"]');
    jump?.click();
    const input = searchForm.querySelector<HTMLInputElement>("input[name=q]");
    if (input) input.value = "松鼠";
    searchForm.requestSubmit();
    await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
    return {
      identificationKey: {
        itemCount: identificationKey.querySelectorAll("li").length,
        text: (identificationKey.textContent ?? "").trim().replace(/\s+/g, " ")
      },
      legendScroll: {
        index: 4,
        scrollTop: Math.round(legendContainer.scrollTop),
        activeIndex: Number(document.querySelector<HTMLElement>("[data-legend-jump][aria-pressed=true]")?.dataset.legendJump ?? -1)
      },
      offlineMaterial: {
        href: offlineEntry.href,
        resolvedPath: new URL(offlineEntry.href).pathname
      },
      speciesSearch: {
        ...interaction.speciesSearch
      }
    };
  };

  return {
    buildId: document.querySelector<HTMLMetaElement>('meta[name="gsb-build-id"]')?.content ?? "build-pending",
    corpusId: corpus.corpusId,
    renderMode: onlyFragment ? `fragment:${onlyFragment}` : mode,
    processed: analyses.length,
    accepted: countByStatus("accepted"),
    downgraded: countByStatus("downgraded"),
    rejected: countByStatus("rejected"),
    analyses: analyses.map((analysis) => ({
      fragmentId: analysis.fragmentId,
      verdict: analysis.verdict,
      finalStatus: analysis.finalStatus,
      collisionCategories: analysis.collisionCategories,
      evidence: analysis.evidence,
      inertSameName: analysis.inertSameName,
      caseOnlyVariants: analysis.caseOnlyVariants,
      sanitizer: analysis.sanitizer,
      processingMs: analysis.processingMs
    })),
    objectReadings: readSiteObjects(),
    interactions: interaction,
    firstReadableMs: performance.now()
  };
}

const state = initializeSite();
window.__SITE_STATE__ = state;

window.__benchmarkFragmentAnalysis__ = (sampleCount: number) => {
  const samples: number[] = [];
  for (let index = 0; index < sampleCount; index += 1) {
    const fragment = corpus.fragments[index % corpus.fragments.length];
    const started = performance.now();
    analyzeFragment(fragment, contract.globalNames);
    samples.push(performance.now() - started);
  }
  const sorted = samples.slice().sort((left, right) => left - right);
  const percentile = (ratio: number) => sorted[Math.min(sorted.length - 1, Math.ceil(ratio * sorted.length) - 1)] ?? 0;
  return {
    sampleCount: samples.length,
    p50Ms: percentile(0.5),
    p95Ms: percentile(0.95),
    maxMs: sorted.at(-1) ?? 0
  };
};

void document.fonts.ready
  .catch(() => undefined)
  .then(() => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())))
  .then(() => {
    performance.mark("compendium-first-readable");
    window.__FIRST_READABLE_MS__ = performance.now();
    document.documentElement.dataset.ready = "true";
  });

void fetch("/evidence/build.json", { cache: "no-store" })
  .then((response) => (response.ok ? response.json() : null))
  .then((metadata: { buildId?: string } | null) => {
    if (!metadata?.buildId) return;
    state.buildId = metadata.buildId;
    const badge = document.querySelector<HTMLElement>("[data-build-badge]");
    if (badge) badge.textContent = `构建 ${metadata.buildId.slice(0, 10)}`;
  })
  .catch(() => undefined);
