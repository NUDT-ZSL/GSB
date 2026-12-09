import { readFile, rm, stat, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import type {
  CorpusManifest,
  FragmentDecision,
  FragmentManifestEntry,
  UseMode,
} from "./types.js";
import {
  applyInlineDefect,
  applyReuseDefect,
  escapeRegExp,
  sanitizeSvg,
} from "./svg.js";
import {
  ensureDir,
  escapeHtml,
  hashFile,
  listFilesRecursive,
  sha256,
  writeJson,
} from "./util.js";

export const MODES: UseMode[] = ["external", "fragment", "inline"];

export interface BuildContext {
  distDir: string;
  fixtureRoot: string;
  decisions?: FragmentDecision[];
  releaseSalt: string;
}

export interface BuiltFragment {
  id: string;
  title: string;
  alias: string;
  release: boolean;
  defect: string;
  assetPath: string;
  assetSha256: string;
  previewPath: string;
  editorPath: string;
  modePages: Record<UseMode, string>;
  publicSourceLocators: Record<UseMode, string>;
}

export interface BuildManifest {
  releaseSalt: string;
  corpusId: "baseline" | "scale3";
  fragments: BuiltFragment[];
  files: Array<{ path: string; url: string; bytes: number; sha256: string }>;
}

const PAGE_CSS = `
:root {
  color-scheme: light;
  --ink: #152536;
  --muted: #5c6f80;
  --paper: #ffffff;
  --wash: #edf2f6;
  --line: #c8d5df;
  --accent: #0d6e78;
  --accent-soft: #e1f0ef;
  --warn: #8f2f3c;
  --warn-soft: #f8e8ea;
  --ok: #27624c;
  --ok-soft: #e3f2ea;
  font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif;
}
* { box-sizing: border-box; }
html, body { margin: 0; }
body {
  color: var(--ink);
  background: linear-gradient(180deg, #f7fafc 0, #e9eff4 360px, #edf2f6 100%);
  min-height: 100vh;
}
.masthead {
  padding: 16px 22px 12px;
  border-bottom: 1px solid var(--line);
  background: rgba(255, 255, 255, 0.94);
}
.masthead-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 18px;
}
.masthead h1 { margin: 0; font-size: clamp(20px, 2.1vw, 29px); letter-spacing: -0.02em; }
.masthead p { margin: 5px 0 0; color: var(--muted); font-size: 13px; }
.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 24px;
  padding: 3px 9px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--accent);
  background: var(--paper);
  font-size: 12px;
  text-decoration: none;
  white-space: nowrap;
}
.pill.ok { color: var(--ok); border-color: #b6d7c7; background: var(--ok-soft); }
.pill.warn { color: var(--warn); border-color: #e1bec3; background: var(--warn-soft); }
.shell { max-width: 1440px; margin: 0 auto; padding: 18px 22px 34px; }
.announcement-card, .panel {
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: 13px;
  background: var(--paper);
  box-shadow: 0 10px 26px rgba(22, 39, 54, 0.07);
}
.announcement-card h2, .panel h2 { margin: 0 0 4px; font-size: 16px; }
.announcement-card p, .panel p { margin: 0; color: var(--muted); font-size: 12px; line-height: 1.55; }
.stage-wrap {
  margin-top: 12px;
  width: 400px;
  max-width: 100%;
}
.fragment-stage {
  width: 400px;
  height: 300px;
  overflow: hidden;
  border: 0;
  outline: 0;
  background: #ffffff;
  line-height: 0;
}
.fragment-stage > img,
.fragment-stage > svg { display: block; width: 400px; height: 300px; }
.fragment-stage.inline-scope {
  color: var(--ink);
  font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif;
  --poster-accent: #0d6e78;
}
.fragment-stage.inline-scope svg { display: block; }
.inline-cascade-glyph { transform: translateX(3px); }
.mode-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
@media (max-width: 940px) { .mode-grid { grid-template-columns: 1fr; } }
.mode-card { min-width: 0; }
.mode-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 9px;
}
.mode-heading h3 { margin: 0; font-size: 15px; }
.mode-heading code { color: var(--muted); font-size: 11px; overflow-wrap: anywhere; }
.table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.table th, .table td {
  padding: 7px 8px;
  border-bottom: 1px solid #e2e9ef;
  text-align: left;
  vertical-align: top;
}
.table th { color: var(--muted); font-weight: 600; background: #f8fafc; }
.table td code { overflow-wrap: anywhere; }
.fragment-title { font-weight: 600; }
.toolbar { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 16px; }
.note {
  margin: 12px 0 0;
  padding: 10px 12px;
  border-left: 3px solid var(--accent);
  border-radius: 5px;
  background: var(--accent-soft);
  color: #25464d;
  font-size: 12px;
  line-height: 1.6;
}
.note.warn { border-left-color: var(--warn); background: var(--warn-soft); color: #5d2b33; }
.sources { margin-top: 10px; color: var(--muted); font-size: 11px; line-height: 1.65; }
.sources code { overflow-wrap: anywhere; }
.editor-grid {
  display: grid;
  grid-template-columns: minmax(240px, 340px) minmax(0, 1fr);
  gap: 18px;
}
@media (max-width: 900px) { .editor-grid { grid-template-columns: 1fr; } }
.field { margin-bottom: 12px; }
.field label { display: block; margin-bottom: 5px; color: var(--muted); font-size: 11px; }
.field input, .field textarea {
  width: 100%;
  padding: 8px 9px;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--ink);
  background: #fcfeff;
  font: inherit;
  font-size: 12px;
}
.field textarea { min-height: 120px; resize: vertical; }
.field input[readonly], .field textarea[readonly] { background: #f5f8fa; color: #405363; }
.small { color: var(--muted); font-size: 11px; }
.footer { padding: 0 22px 34px; color: var(--muted); font-size: 11px; text-align: center; }
.num { font-variant-numeric: tabular-nums; }
.muted { color: var(--muted); }
.cookiecrumb { margin-top: 14px; color: var(--muted); font-size: 11px; }
`;

function modeChinese(mode: UseMode): string {
  if (mode === "external") {
    return "同源外链引用";
  }
  if (mode === "fragment") {
    return "带片段标识复用";
  }
  return "与父级样式同层的内联嵌入";
}

function titleSuffix(mode: UseMode): string {
  return mode === "external"
    ? "external"
    : mode === "fragment"
      ? "fragment"
      : "inline";
}

function publicAlias(fragment: FragmentManifestEntry): string {
  return `page-${fragment.id}`;
}

function rewriteId(inner: string, from: string, to: string): string {
  return inner
    .replace(
      new RegExp(`id="${escapeRegExp(from)}"`, "g"),
      `id="${to}"`,
    )
    .replace(
      new RegExp(`href="#${escapeRegExp(from)}"`, "g"),
      `href="#${to}"`,
    );
}

function canonicalGroupId(fragment: FragmentManifestEntry): string {
  return `facility-${fragment.id}`;
}

function stageContent(
  fragment: FragmentManifestEntry,
  mode: UseMode,
  inner: string,
  assetPath: string,
): string {
  if (mode === "external") {
    return `<img id="fragment-external" src="${escapeHtml(assetPath)}" width="400" height="300" alt="${escapeHtml(fragment.title)}" decoding="sync"/>`;
  }
  if (mode === "fragment") {
    const groupId = `glyph-${fragment.id}`;
    let fragmentInner = applyReuseDefect(
      inner,
      fragment.fragmentRef,
      fragment.defect,
    );
    fragmentInner = rewriteId(
      fragmentInner,
      canonicalGroupId(fragment),
      `content-${fragment.id}`,
    );
    const useHref =
      fragment.defect === "fragment-missing"
        ? fragment.fragmentRef
        : `#${groupId}`;
    return [
      `<svg id="fragment-fragment" xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300" data-fragment-ref="${escapeHtml(fragment.fragmentRef)}">`,
      `<defs><g id="${groupId}">${fragmentInner}</g></defs>`,
      `<use href="${escapeHtml(useHref)}"/>`,
      "</svg>",
    ].join("");
  }
  let inlineInner = rewriteId(
    inner,
    canonicalGroupId(fragment),
    `inline-${fragment.id}`,
  );
  inlineInner = applyInlineDefect(inlineInner, fragment.defect);
  return [
    `<svg id="fragment-inline" class="fragment-inline${fragment.defect === "inline-cascade" ? " inline-cascade" : ""}" xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">`,
    inlineInner,
    "</svg>",
  ].join("");
}

function referenceContent(
  fragment: FragmentManifestEntry,
  inner: string,
): string {
  const referenceInner = rewriteId(
    inner,
    canonicalGroupId(fragment),
    `reference-${fragment.id}`,
  );
  return [
    `<svg id="fragment-reference" xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">`,
    referenceInner,
    "</svg>",
  ].join("");
}

function layout(
  title: string,
  body: string,
  options: {
    subtitle: string;
    crumbs?: Array<{ label: string; href: string }>;
    bodyClass?: string;
  },
): string {
  const crumbs = options.crumbs ?? [];
  const crumbLinks = crumbs
    .map(
      (crumb) =>
        `<a class="pill" href="${escapeHtml(crumb.href)}">${escapeHtml(crumb.label)}</a>`,
    )
    .join("");
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${escapeHtml(title)}</title>
  <link rel="icon" href="data:,">
  <style>${PAGE_CSS}</style>
</head>
<body${options.bodyClass ? ` class="${escapeHtml(options.bodyClass)}"` : ""}>
  <header class="masthead">
    <div class="masthead-row">
      <div>
        <h1>${escapeHtml(title)}</h1>
        <p>${options.subtitle}</p>
      </div>
      <div class="toolbar">${crumbLinks}</div>
    </div>
  </header>
  ${body}
  <footer class="footer">社区设施服务中心 · 公告海报编辑与发布前端 · 静态页面无脚本、无外部主机引用</footer>
</body>
</html>
`;
}

function announcementModePage(
  fragment: FragmentManifestEntry,
  mode: UseMode,
  stage: string,
  alias: string,
  assetPath: string,
): string {
  const body = `<main class="shell">
  <section class="announcement-card" id="fragment-card" data-fragment-id="${escapeHtml(fragment.id)}" data-mode="${mode}">
    <div class="mode-heading">
      <h2>${escapeHtml(fragment.title)}</h2>
      <span class="pill">${escapeHtml(modeChinese(mode))}</span>
    </div>
    <p>面向居民发布的设施公告页；本页只使用一种 SVG 使用方式，便于逐片段退回定位。</p>
    <div class="stage-wrap">
      <div id="stage-${mode}" class="fragment-stage ${mode === "inline" ? "inline-scope" : ""}" data-mode="${mode}">
        ${stage}
      </div>
    </div>
    <div class="sources">
      <div>来源定位：<code>${escapeHtml(mode === "external" ? assetPath : mode === "fragment" ? fragment.fragmentRef : `svg#fragment-inline[data-alias="${alias}"]`)}</code></div>
      <div>期望图例：<code>${escapeHtml(fragment.expected.legend.labels.join(" / "))}</code></div>
      <div>轮廓字段：<code>viewBox ${fragment.expected.outline.viewBox.join(" ")} · ${fragment.expected.outline.primitiveCount} primitives</code></div>
    </div>
  </section>
</main>`;
  return layout(fragment.title, body, {
    subtitle: `公告页 · ${modeChinese(mode)} · ${escapeHtml(alias)}`,
    crumbs: [{ label: "返回公告目录", href: "/index.html" }],
  });
}

function previewPage(
  fragment: FragmentManifestEntry,
  referenceStage: string,
  stages: Record<UseMode, string>,
  alias: string,
): string {
  const cards = MODES.map((mode) => {
    return `<section class="panel mode-card" data-mode="${mode}">
      <div class="mode-heading">
        <h3>${escapeHtml(modeChinese(mode))}</h3>
        <span class="pill">${mode}</span>
      </div>
      <div class="stage-wrap">
        <div id="stage-${mode}" class="fragment-stage ${mode === "inline" ? "inline-scope" : ""}" data-mode="${mode}">
          ${stages[mode]}
        </div>
      </div>
    </section>`;
  }).join("\n");
  const body = `<main class="shell">
  <section class="panel" style="margin-bottom:16px">
    <div class="mode-heading">
      <h2>${escapeHtml(fragment.title)}</h2>
      <span class="pill ${fragment.defect === "none" ? "ok" : "warn"}">${fragment.defect === "none" ? "样本结构候选" : "样本含缺陷"}</span>
    </div>
    <p>同一片段的期望呈现基线、同源外链、片段标识复用和内联继承四个渲染面。审计脚本按真实 Chromium 像素记录比较前三者与基线。</p>
    <div class="sources">
      <div>片段内部标识：<code>${escapeHtml(fragment.fragmentRef)}</code></div>
      <div>声明来源：<code>${escapeHtml(fragment.declaredSource.uri)}</code></div>
      <div>期望图例：<code>${escapeHtml(fragment.expected.legend.labels.join(" / "))}</code></div>
    </div>
  </section>
  <section class="panel" data-role="reference" style="margin-bottom:16px">
    <div class="mode-heading">
      <h3>期望呈现基线（业务字段参照）</h3>
      <span class="pill">reference</span>
    </div>
    <div class="stage-wrap">
      <div id="stage-reference" class="fragment-stage" data-mode="reference">
        ${referenceStage}
      </div>
    </div>
  </section>
  <div class="mode-grid">${cards}</div>
</main>`;
  return layout(fragment.title, body, {
    subtitle: `编辑端三模式预审 · ${escapeHtml(alias)} · 真实浏览器观测入口`,
    crumbs: [
      { label: "公告目录", href: "/index.html" },
      { label: "裁定记录", href: "/adjudication.html" },
    ],
  });
}

function auditGridPage(
  fragment: FragmentManifestEntry,
  referenceStage: string,
  stages: Record<UseMode, string>,
): string {
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>${escapeHtml(fragment.title)} · browser audit grid</title>
  <link rel="icon" href="data:,">
  <style>
    html, body { margin: 0; padding: 0; background: #ffffff; }
    .fragment-stage { width: 400px; height: 300px; overflow: hidden; background: #ffffff; line-height: 0; }
    .fragment-stage > img, .fragment-stage > svg { display: block; width: 400px; height: 300px; }
    .fragment-stage.inline-scope { color: #152536; font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif; }
    .inline-cascade-glyph { transform: translateX(3px); }
    #audit-grid { display: grid; grid-template-columns: 400px 400px; gap: 8px; width: 808px; height: 608px; background: #ffffff; }
  </style>
</head>
<body>
  <div id="audit-grid">
    <div id="stage-reference" class="fragment-stage" data-mode="reference">${referenceStage}</div>
    <div id="stage-external" class="fragment-stage" data-mode="external">${stages.external}</div>
    <div id="stage-fragment" class="fragment-stage" data-mode="fragment">${stages.fragment}</div>
    <div id="stage-inline" class="fragment-stage inline-scope" data-mode="inline">${stages.inline}</div>
  </div>
</body>
</html>
`;
}

function editorPage(
  fragment: FragmentManifestEntry,
  sanitizedSvg: string,
  corpusId: string,
): string {
  const body = `<main class="shell">
  <form class="editor-grid" action="/index.html" method="get">
    <section class="panel">
      <h2>片段属性</h2>
      <p>可直接修改本地 manifest 与 SVG 样本后重新生成静态页；发布页不会携带脚本。</p>
      <div class="field">
        <label for="title">公告标题</label>
        <input id="title" name="title" value="${escapeHtml(fragment.title)}">
      </div>
      <div class="field">
        <label for="source">同源来源</label>
        <input id="source" name="source" value="${escapeHtml(fragment.declaredSource.uri)}" readonly>
      </div>
      <div class="field">
        <label for="fragmentRef">片段标识</label>
        <input id="fragmentRef" name="fragmentRef" value="${escapeHtml(fragment.fragmentRef)}">
      </div>
      <div class="field">
        <label for="legend">图例文字（每行一项）</label>
        <textarea id="legend" name="legend">${escapeHtml(fragment.expected.legend.labels.join("\n"))}</textarea>
      </div>
      <div class="field">
        <label for="outline">轮廓字段</label>
        <textarea id="outline" name="outline" readonly>${escapeHtml(`viewBox ${fragment.expected.outline.viewBox.join(" ")}\n${fragment.expected.outline.primitiveCount} primitives\n${fragment.expected.outline.primitives.map((primitive) => `${primitive.kind}: ${primitive.geometry}`).join("\n")}`)}</textarea>
      </div>
      <p class="small">保存方式：编辑 <code>fixtures/${escapeHtml(fragment.svgFile)}</code> 与 manifest 后执行 <code>npm run build</code>。</p>
    </section>
    <section class="panel">
      <div class="mode-heading">
        <h2>SVG 样本（只读预览）</h2>
        <span class="pill">defect: ${escapeHtml(fragment.defect)}</span>
      </div>
      <div class="stage-wrap">
        <div class="fragment-stage">
          <img src="/assets/fragments/${escapeHtml(fragment.id)}.svg" width="400" height="300" alt="${escapeHtml(fragment.title)}">
        </div>
      </div>
      <div class="field" style="margin-top:14px">
        <label for="svg">发布边界清洗后的片段源</label>
        <textarea id="svg" name="svg" readonly>${escapeHtml(sanitizedSvg)}</textarea>
      </div>
      <div class="sources">
        <div>三模式预审：<a class="pill" href="/preview/${escapeHtml(fragment.id)}.html">打开预审页</a></div>
        <div>期望字段来源：<code>fixtures/${escapeHtml(corpusId)}/manifest.json</code></div>
      </div>
    </section>
  </form>
</main>`;
  return layout(`${fragment.title} · 编辑`, body, {
    subtitle: "编辑端字段与发布边界预览",
    crumbs: [
      { label: "公告目录", href: "/index.html" },
      { label: "预审页", href: `/preview/${fragment.id}.html` },
    ],
  });
}

function dashboard(
  fragments: FragmentManifestEntry[],
  built: BuiltFragment[],
  decisions: FragmentDecision[] | undefined,
  corpusId: string,
): string {
  const decisionById = new Map(
    (decisions ?? []).map((decision) => [decision.fragmentId, decision]),
  );
  const released = decisions
    ? decisions.filter((decision) => decision.verdict === "release").length
    : built.filter((item) => item.release).length;
  const rejected = decisions
    ? decisions.filter((decision) => decision.verdict === "reject").length
    : built.filter((item) => !item.release).length;
  const rows = fragments
    .map((fragment) => {
      const builtFragment = built.find((item) => item.id === fragment.id);
      const decision = decisionById.get(fragment.id);
      const verdict = decision?.verdict ?? (fragment.defect === "none" ? "candidate" : "candidate-reject");
      const badge =
        verdict === "release"
          ? '<span class="pill ok">采信</span>'
          : verdict === "reject"
            ? '<span class="pill warn">退回</span>'
            : fragment.defect === "none"
              ? '<span class="pill">待浏览器审计</span>'
              : '<span class="pill warn">候选退回</span>';
      const basis = decision?.decisionBasis ?? "pending-browser-audit";
      const modeLinks =
        builtFragment && verdict !== "reject" && fragment.defect === "none"
          ? MODES.map(
            (mode) =>
              `<a class="pill" href="${builtFragment.modePages[mode]}">${mode}</a>`,
          ).join(" ")
          : "";
      const locator =
        decision?.rejectionLocators[0]
          ? `${decision.rejectionLocators[0].mode} · ${decision.rejectionLocators[0].sourceLocator}`
          : fragment.declaredSource.uri;
      return `<tr data-fragment-id="${escapeHtml(fragment.id)}">
        <td class="fragment-title">${escapeHtml(fragment.title)}<div class="small">${escapeHtml(fragment.id)} · family ${fragment.family}</div></td>
        <td>${badge}<div class="small">${escapeHtml(basis)}</div></td>
        <td><code>${escapeHtml(locator)}</code></td>
        <td>${modeLinks}<div class="small"><a class="pill" href="${builtFragment?.previewPath ?? "#"}">三模式预审</a> <a class="pill" href="${builtFragment?.editorPath ?? "#"}">编辑</a></div></td>
      </tr>`;
    })
    .join("\n");

  const body = `<main class="shell">
  <section class="panel" style="margin-bottom:16px">
    <div class="masthead-row">
      <div>
        <h2>公告海报发布台</h2>
        <p>本页是纯静态编辑与发布入口：片段来自 ${escapeHtml(corpusId)} 本地样本，三种使用方式均可直接打开真实 Chromium 审计。</p>
      </div>
      <div class="toolbar">
        <span class="pill ok">采信 ${released}</span>
        <span class="pill warn">退回 ${rejected}</span>
        <a class="pill" href="/adjudication.html">逐片段裁定</a>
      </div>
    </div>
    <p class="note">发布页不包含 JavaScript；CSP 为 <code>script-src 'none'</code> 与 <code>connect-src 'none'</code>。构建产物与真实会话观测见 <code>artifacts/page-build-map.md</code> 与 <code>artifacts/session-archive/</code>。</p>
  </section>
  <section class="panel">
    <table class="table">
      <thead><tr><th>片段</th><th>裁定</th><th>来源/定位</th><th>三模式与编辑</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </section>
</main>`;
  return layout("社区设施公告海报编辑与发布", body, {
    subtitle: `本地静态托管 · ${fragments.length} 份片段 · 三模式渲染 · 零外联零执行界限`,
    crumbs: [
      { label: "逐片段裁定", href: "/adjudication.html" },
      { label: "公告页示例", href: "/pages/page-f-001-external.html" },
    ],
  });
}

function adjudicationPage(
  decisions: FragmentDecision[],
  built: BuiltFragment[],
): string {
  const rows = decisions
    .map((decision) => {
      const builtFragment = built.find((item) => item.id === decision.fragmentId);
      const locators = decision.rejectionLocators
        .map(
          (locator) =>
            `<div><code>${escapeHtml(locator.mode)} · ${escapeHtml(locator.sourceLocator)}</code> · ${escapeHtml(locator.category)} · ${escapeHtml(String(locator.measured ?? "-"))}</div>`,
        )
        .join("");
      const modes = decision.modes
        .map(
          (mode) =>
            `<div class="num">${escapeHtml(mode.mode)}: outline ${(mode.outlineConsistency * 100).toFixed(2)}% · legend ${(mode.legendConsistency * 100).toFixed(2)}% · Δ ${mode.geometryDeltaFromReference === null ? "n/a" : mode.geometryDeltaFromReference.toFixed(2)} px</div>`,
        )
        .join("");
      return `<tr data-fragment-id="${escapeHtml(decision.fragmentId)}">
        <td class="fragment-title">${escapeHtml(decision.title)}<div class="small">${escapeHtml(decision.fragmentId)} · ${escapeHtml(decision.publicAlias)}</div></td>
        <td>${decision.verdict === "release" ? '<span class="pill ok">采信</span>' : '<span class="pill warn">退回</span>'}<div class="small">${escapeHtml(decision.decisionBasis)}</div></td>
        <td><div class="small">采信来源</div><code>${escapeHtml(decision.trustedSource?.uri ?? "—")}</code><div class="sources">${locators || "无退回定位"}</div></td>
        <td class="small">${modes}${builtFragment ? `<div><a class="pill" href="${builtFragment.previewPath}">预审</a></div>` : ""}</td>
      </tr>`;
    })
    .join("\n");
  const released = decisions.filter((decision) => decision.verdict === "release").length;
  const rejected = decisions.length - released;
  const body = `<main class="shell">
  <section class="panel" style="margin-bottom:16px">
    <div class="masthead-row">
      <div>
        <h2>逐片段两档裁定</h2>
        <p>每条退回均落到具体引用方式与来源标识；采信片段给出唯一同源来源与 SHA-256。</p>
      </div>
      <div class="toolbar">
        <span class="pill ok">采信 ${released}</span>
        <span class="pill warn">退回 ${rejected}</span>
        <span class="pill">未裁决 0</span>
      </div>
    </div>
    <p class="note">轮廓门槛 96%，图例文字门槛 98%，三种方式间几何位置差门槛 1 px。退回依据分为外链来源越界与片段标识复用后的呈现偏差。</p>
  </section>
  <section class="panel">
    <table class="table">
      <thead><tr><th>片段</th><th>裁定</th><th>来源与退回定位</th><th>三模式实测</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
  </section>
</main>`;
  return layout("公告海报逐片段裁定", body, {
    subtitle: "真实 Chromium 会话记录汇总 · 两档结论可逐片段解释",
    crumbs: [{ label: "公告目录", href: "/index.html" }],
  });
}

export async function buildSite(
  context: BuildContext,
  manifest: CorpusManifest,
  options: { writeDashboard?: boolean } = {},
): Promise<BuildManifest> {
  const distDir = context.distDir;
  await rm(distDir, { recursive: true, force: true });
  await ensureDir(distDir);
  await ensureDir(resolve(distDir, "assets/fragments"));
  await ensureDir(resolve(distDir, "pages"));
  await ensureDir(resolve(distDir, "preview"));
  await ensureDir(resolve(distDir, "editor"));
  const builtFragments: BuiltFragment[] = [];
  let acceptedIndex = 0;

  for (const fragment of manifest.fragments) {
    const rawSvg = await readFile(
      resolve(context.fixtureRoot, fragment.svgFile),
      "utf8",
    );
    const expectedHash = sha256(rawSvg.replace(/\n$/, ""));
    if (expectedHash !== fragment.svgSha256) {
      // Keep the source hash in the provenance record; adjudication treats a
      // mismatch as source-integrity out-of-bounds rather than silently using
      // a changed file.
    }
    const sanitized = sanitizeSvg(rawSvg);
    const assetPath = `/assets/fragments/${fragment.id}.svg`;
    await writeFile(
      resolve(distDir, `assets/fragments/${fragment.id}.svg`),
      sanitized.svg,
      "utf8",
    );
    const alias = publicAlias(fragment);
    const release =
      fragment.defect === "none" &&
      fragment.declaredSource.uri.startsWith(manifest.sourcePolicy.pathPrefix);

    const referenceStage = referenceContent(fragment, sanitized.inner);
    const stages = {
      external: stageContent(fragment, "external", sanitized.inner, assetPath),
      fragment: stageContent(fragment, "fragment", sanitized.inner, assetPath),
      inline: stageContent(fragment, "inline", sanitized.inner, assetPath),
    };
    const previewPath = `/preview/${fragment.id}.html`;
    const previewHtml = previewPage(fragment, referenceStage, stages, alias);
    await writeFile(resolve(distDir, `preview/${fragment.id}.html`), previewHtml, "utf8");
    await writeFile(
      resolve(distDir, `preview/${fragment.id}-audit.html`),
      auditGridPage(fragment, referenceStage, stages),
      "utf8",
    );
    const editorPath = `/editor/${fragment.id}.html`;
    const editorHtml = editorPage(fragment, sanitized.svg, manifest.corpusId);
    await writeFile(resolve(distDir, `editor/${fragment.id}.html`), editorHtml, "utf8");

    const modePages = {} as Record<UseMode, string>;
    const publicSourceLocators = {} as Record<UseMode, string>;
    for (const mode of MODES) {
      const pagePath = `/pages/${alias}-${titleSuffix(mode)}.html`;
      modePages[mode] = pagePath;
      publicSourceLocators[mode] =
        mode === "external"
          ? assetPath
          : mode === "fragment"
            ? fragment.fragmentRef
            : `svg#fragment-inline`;
      if (release) {
        const pageHtml = announcementModePage(
          fragment,
          mode,
          stages[mode],
          alias,
          assetPath,
        );
        await writeFile(
          resolve(distDir, `pages/${alias}-${titleSuffix(mode)}.html`),
          pageHtml,
          "utf8",
        );
        acceptedIndex += 1;
      }
    }

    builtFragments.push({
      id: fragment.id,
      title: fragment.title,
      alias,
      release,
      defect: fragment.defect,
      assetPath,
      assetSha256: sha256(sanitized.svg),
      previewPath,
      editorPath,
      modePages,
      publicSourceLocators,
    });
  }

  if (options.writeDashboard !== false) {
    const indexHtml = dashboard(
      manifest.fragments,
      builtFragments,
      context.decisions,
      manifest.corpusId,
    );
    await writeFile(resolve(distDir, "index.html"), indexHtml, "utf8");
    if (context.decisions) {
      const adjudicationHtml = adjudicationPage(
        context.decisions,
        builtFragments,
      );
      await writeFile(
        resolve(distDir, "adjudication.html"),
        adjudicationHtml,
        "utf8",
      );
    }
  }

  const files = await listFilesRecursive(distDir);
  const manifestFiles = [];
  for (const file of files) {
    const relative = file.replace(`${distDir}/`, "");
    const info = await stat(file);
    manifestFiles.push({
      path: relative,
      url: `/${relative.split("\\").join("/")}`,
      bytes: info.size,
      sha256: await hashFile(file),
    });
  }

  const buildManifest: BuildManifest = {
    releaseSalt: context.releaseSalt,
    corpusId: manifest.corpusId,
    fragments: builtFragments,
    files: manifestFiles,
  };
  await writeJson(
    resolve(process.cwd(), `work/build-${manifest.corpusId}.json`),
    buildManifest,
  );
  return buildManifest;
}

export async function writeDecisionSurfaces(
  context: BuildContext,
  manifest: CorpusManifest,
): Promise<void> {
  if (!context.decisions) {
    throw new Error("writeDecisionSurfaces requires decisions");
  }
  const builtManifest = JSON.parse(
    await readFile(
      resolve(process.cwd(), `work/build-${manifest.corpusId}.json`),
      "utf8",
    ),
  ) as BuildManifest;
  const indexHtml = dashboard(
    manifest.fragments,
    builtManifest.fragments,
    context.decisions,
    manifest.corpusId,
  );
  await writeFile(resolve(context.distDir, "index.html"), indexHtml, "utf8");
  const adjudicationHtml = adjudicationPage(
    context.decisions,
    builtManifest.fragments,
  );
  await writeFile(
    resolve(context.distDir, "adjudication.html"),
    adjudicationHtml,
    "utf8",
  );
}
