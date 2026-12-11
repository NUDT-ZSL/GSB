import "./styles.css";
import {
  buildArchive,
  readArchiveScale,
  type NurserySample,
} from "./data";

const app = document.querySelector<HTMLDivElement>("#app");

if (!app) {
  throw new Error("Archive root element was not found.");
}

const scale = readArchiveScale();
const archive = buildArchive(scale);
const generatedAt = "2026-12-11";

const escapeHtml = (value: string): string =>
  value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");

const imagePlaceholder = `
  <span class="media-placeholder" aria-hidden="true">
    <svg viewBox="0 0 24 24" focusable="false">
      <rect x="3.25" y="4.25" width="17.5" height="15.5" rx="2.4"></rect>
      <circle cx="8.7" cy="9.2" r="1.6"></circle>
      <path d="m5.8 17 4.3-4.4 2.5 2.3 2.8-3.1 2.8 5.2"></path>
    </svg>
    <span>暂无圃地实拍图</span>
  </span>
`;

function cardMarkup(sample: NurserySample, index: number): string {
  const code = escapeHtml(sample.code);
  const species = escapeHtml(sample.species);
  const age = escapeHtml(sample.age);
  const description = escapeHtml(sample.description);
  const media = sample.image
    ? `<figure class="field-media">
        ${imagePlaceholder}
        <img
          src="${escapeHtml(sample.image)}"
          alt="${code} 圃地实拍图"
          width="640"
          height="400"
          loading="${index < 8 ? "eager" : "lazy"}"
          decoding="async"
          fetchpriority="${index < 4 ? "high" : "low"}"
        />
      </figure>`
    : `<figure class="field-media is-missing" aria-label="暂无圃地实拍图">
        ${imagePlaceholder}
      </figure>`;

  return `
    <article
      class="sample-card"
      data-sample-index="${index}"
      data-sample-code="${code}"
      data-area="${escapeHtml(sample.areaId)}"
      data-species="${species}"
      tabindex="0"
      aria-label="${code} ${species}，按回车展开复核补充"
    >
      <header class="card-head">
        <h4 class="sample-code">${code}</h4>
        <span class="status-pill">在册</span>
      </header>
      <div class="sample-meta">
        <span class="meta-item"><span>树种</span><strong>${species}</strong></span>
        <span class="meta-item"><span>苗龄</span><strong>${age}</strong></span>
        <span class="meta-item"><span>抽检株数</span><strong>${sample.inspected} 株</strong></span>
      </div>
      <p class="description-label">抽检说明</p>
      <p class="sample-description">${description}</p>
      ${media}
      <button class="card-toggle" type="button" aria-expanded="false">
        <span>展开复核补充</span>
        <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
          <path d="m5 7.5 5 5 5-5"></path>
        </svg>
      </button>
      <div class="card-extra" hidden></div>
    </article>
  `;
}

interface SectionPlan {
  area: { id: string; label: string; name: string; samples: NurserySample[] };
  areaIndex: number;
  firstSampleIndex: number;
}

function areaMarkup(plan: SectionPlan): string {
  const { area, areaIndex, firstSampleIndex } = plan;
  return `
    <section class="area-section" data-area-section="${escapeHtml(area.id)}">
      <header class="area-head">
        <div class="area-heading">
          <span class="area-number">${String(areaIndex + 1).padStart(2, "0")}</span>
          <h3>${escapeHtml(area.label)} · ${escapeHtml(area.name)}</h3>
        </div>
        <span class="area-count">${area.samples.length} 个在册样地</span>
      </header>
      <div class="card-grid">
        ${area.samples
          .map((sample, index) => cardMarkup(sample, firstSampleIndex + index))
          .join("")}
      </div>
    </section>
  `;
}

const sectionPlans: SectionPlan[] = [];
let firstSampleIndex = 0;
archive.areas.forEach((area, areaIndex) => {
  sectionPlans.push({ area, areaIndex, firstSampleIndex });
  firstSampleIndex += area.samples.length;
});

const initialPlan = sectionPlans[0];
const initialCardLimit = archive.scale === 3 ? Math.min(12, initialPlan.area.samples.length) : initialPlan.area.samples.length;
const initialAreaMarkup = `
  <section class="area-section" data-area-section="${escapeHtml(initialPlan.area.id)}">
    <header class="area-head">
      <div class="area-heading">
        <span class="area-number">01</span>
        <h3>${escapeHtml(initialPlan.area.label)} · ${escapeHtml(initialPlan.area.name)}</h3>
      </div>
      <span class="area-count">${initialPlan.area.samples.length} 个在册样地</span>
    </header>
    <div class="card-grid">
      ${initialPlan.area.samples
        .slice(0, initialCardLimit)
        .map((sample, index) =>
          cardMarkup(sample, initialPlan.firstSampleIndex + index),
        )
        .join("")}
    </div>
  </section>
`;

app.innerHTML = `
  <div class="archive" data-scale="${archive.scale}" data-card-count="${archive.samples.length}">
    <header class="masthead">
      <div class="masthead-inner">
        <div class="identity">
          <p class="eyebrow"><span class="eyebrow-dot"></span>林木种苗质量检验站 · 当季档案</p>
          <h1 class="archive-title">
            苗圃样地
            <span>抽检档案</span>
          </h1>
        </div>
        <div class="archive-intro">
          <p class="intro-copy">
            逐卡核对当季样地编号、树种、苗龄、抽检株数与现场说明。长说明按原文完整展开，点击卡片可继续查看复核补充。
          </p>
          <div class="archive-facts" aria-label="档案概况">
            <span><strong>${archive.samples.length}</strong> 个在册样地</span>
            <span><strong>${archive.areas.length}</strong> 个作业区域</span>
            <span>${generatedAt} 归档更新</span>
          </div>
        </div>
      </div>
    </header>

    <main class="archive-main">
      <header class="section-head">
        <div>
          <p class="eyebrow">当季在册</p>
          <h2>全部样地卡片</h2>
        </div>
        <p class="section-note">
          重复条目已合并，替换或作废条目已移除；缺失实拍图的样地保留等量图片位，点击卡片可展开复核补充。
        </p>
      </header>
      <div class="archive-sections">
        ${initialAreaMarkup}
      </div>
    </main>

    <footer class="archive-footer">
      <span>林木种苗质量检验站 · 苗圃样地档案</span>
      <span>本页为当季抽检复核用档案，现场原始测量表与影像资料另册归档。</span>
    </footer>
  </div>
`;

if (archive.scale === 3) {
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      const initialGrid = document.querySelector<HTMLElement>(
        `[data-area-section="${initialPlan.area.id}"] .card-grid`,
      );
      const sectionsRoot = document.querySelector<HTMLElement>(".archive-sections");

      if (initialGrid && sectionsRoot) {
        initialGrid.insertAdjacentHTML(
          "beforeend",
          initialPlan.area.samples
            .slice(initialCardLimit)
            .map((sample, index) =>
              cardMarkup(
                sample,
                initialPlan.firstSampleIndex + initialCardLimit + index,
              ),
            )
            .join(""),
        );

        const remainingPlans = sectionPlans.slice(1);
        let planCursor = 0;
        const appendPlanBatch = () => {
          const batch = remainingPlans.slice(planCursor, planCursor + 2);
          sectionsRoot.insertAdjacentHTML(
            "beforeend",
            batch.map((plan) => areaMarkup(plan)).join(""),
          );
          planCursor += batch.length;

          if (planCursor < remainingPlans.length) {
            setTimeout(appendPlanBatch, 0);
          } else {
            document.documentElement.dataset.archiveReady = "true";
          }
        };

        appendPlanBatch();
      } else {
        document.documentElement.dataset.archiveReady = "true";
      }
    });
  });
} else {
  document
    .querySelector<HTMLElement>(".archive-sections")
    ?.insertAdjacentHTML(
      "beforeend",
      sectionPlans
        .slice(1)
        .map((plan) => areaMarkup(plan))
        .join(""),
    );
  document.documentElement.dataset.archiveReady = "true";
}

function extraMarkup(sample: NurserySample): string {
  const imageNote = sample.image
    ? "现场实拍图随卡归档，影像编号与样地编号一致。"
    : "本卡暂无圃地实拍图，现场影像位已保留，待补拍后归入同一编号。";
  const replacementNote = sample.replaces
    ? "本样地为替代后重新建卡的在册记录，编号与说明均以当前卡片为准。"
    : "本卡为当前在册记录，原始测量数据与现场标牌编号一致。";

  return `
    <div class="extra-heading">复核补充</div>
    <dl class="extra-list">
      <div>
        <dt>抽样方式</dt>
        <dd>随机起点 · 等距取样 · 边行补样</dd>
      </div>
      <div>
        <dt>影像资料</dt>
        <dd>${imageNote}</dd>
      </div>
      <div>
        <dt>档案提示</dt>
        <dd>${replacementNote} 下一轮复核将继续核对苗高、地径、顶芽与根系舒展情况。</dd>
      </div>
    </dl>
  `;
}

function toggleCard(card: HTMLElement): void {
  const index = Number(card.dataset.sampleIndex);
  const sample = archive.samples[index];
  if (!sample) {
    return;
  }

  const extra = card.querySelector<HTMLElement>(".card-extra");
  const button = card.querySelector<HTMLButtonElement>(".card-toggle");
  if (!extra || !button) {
    return;
  }

  const opening = extra.hidden;
  if (opening && extra.childElementCount === 0) {
    extra.innerHTML = extraMarkup(sample);
  }

  extra.hidden = !opening;
  card.classList.toggle("is-open", opening);
  button.setAttribute("aria-expanded", String(opening));
  button.querySelector("span")!.textContent = opening ? "收起复核补充" : "展开复核补充";
  card.setAttribute(
    "aria-label",
    `${sample.code} ${sample.species}，${opening ? "按回车收起复核补充" : "按回车展开复核补充"}`,
  );
}

const sections = document.querySelector<HTMLElement>(".archive-sections");

sections?.addEventListener("click", (event) => {
  const target = event.target;
  if (!(target instanceof Element)) {
    return;
  }

  if (target.closest("a")) {
    return;
  }

  const card = target.closest<HTMLElement>(".sample-card");
  if (card) {
    toggleCard(card);
  }
});

sections?.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") {
    return;
  }

  const target = event.target;
  if (!(target instanceof Element) || target.closest("button, a")) {
    return;
  }

  const card = target.closest<HTMLElement>(".sample-card");
  if (card) {
    event.preventDefault();
    toggleCard(card);
  }
});

document.addEventListener(
  "error",
  (event) => {
    const target = event.target;
    if (target instanceof HTMLImageElement) {
      target.closest(".field-media")?.classList.add("image-unavailable");
    }
  },
  true,
);

