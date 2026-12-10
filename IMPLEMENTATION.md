# 天文台排程片段准入与产物收敛实现说明

## 目标

为天文台观测排程平台提供一套可集成的 TypeScript 片段准入组件和 Vite 发布收敛流程。统一片段在占位符替换后，进入目标目录列表、排程面板、导出预览三个语境；合法天文内容（目标名称、赤经赤纬、坐标符号、科学上标）逐字符保真，引号/尖括号属性突破、外来元素、嵌套仪器标记和近似关闭串一律退回并给出可定位原因。

## 复现验收

```bash
npm install
npm run acceptance
```

`npm run acceptance` 依次执行：

1. `node scripts/generate-corpus.mjs` 生成 24 条基础片段和 18 个目标目录条目。
2. `tsc --noEmit` 类型检查。
3. `vite build` 构建。
4. `node scripts/converge-build.mjs` 内联 JS/CSS、生成哈希 CSP、删除 `assets/`，并扫描 `data/debug-clue-list.json` 中的调试映射线索。
5. `node --import tsx --test tests/fragment-admission.test.ts` 运行 6 组核心测试。
6. `node scripts/acceptance.mjs` 启动本地静态服务，用真实 Playwright Chromium 在受限网络、冷缓存、1440×900 下验证 DOM、性能、CLS、三倍规模和 HTTP 线索。

关键产物：

- `artifacts/acceptance-report.json`：机器可读完整验收报告。
- `reports/acceptance-summary.md`：检查项摘要。
- `artifacts/build-convergence.json`：构建产物线索扫描和内联结果。
- `artifacts/admission-report.json`：24 条片段的两档裁定与问题定位。
- `artifacts/observatory-base-restricted.png`、`artifacts/observatory-scale-3x.png`：真实浏览器截图。

单独运行：

```bash
npm run test
npm run audit
npm run build
npm run serve
node scripts/acceptance.mjs
```

## 语料规模

基础批次 `data/observatory-corpus.json`：

- 18 条 `legal-reference`：真实风格目标名称、RA/Dec 坐标串、Unicode 角度/角分秒符号、`<sup>` 或动态上标指数、站点说明和受控仪器状态。
- 6 条 `suspicious`：双引号/单引号属性突破与事件属性、`<img onerror>`/`<script>`/`<svg onload>`、嵌套仪器标记提前闭合、`</span >`/`</div >`/`</section >`/`<p>` 容器逃逸。
- 18 个 `CatalogEntry` 与 18 条合法片段一一对应。

三倍规模由 `src/core/scale.ts` 确定性扩展为 72 条片段（54 合法 + 18 可疑）和 54 个目录条目；验收页面访问 `/?profile=scale`。

`npm run generate` 同时写出静态快照 `data/corpus.scale.json`，核心测试会直接裁定该快照并核对 72/54 计数。

## 准入内核

入口桶文件为 `src/index.ts`，核心模块：

- `src/core/types.ts`：裁定、问题、位置、安全树、语境和报告类型。
- `src/core/admission.ts`：占位符物化、槽位上下文识别、批量两档裁定、分位时延测量。
- `src/core/parser.ts`：不依赖浏览器的严格 HTML 片段分词器、属性解析、白名单、层级栈、实体解码、可见文本和边界签名。
- `src/core/contract.ts`：允许标签、属性、class 令牌、仪器状态枚举和三个语境声明。
- `src/core/placement.ts`：三语境插入路径与原始位置差异审计。
- `src/core/scale.ts`：三倍规模确定性扩展。
- `src/ui/safe-render.ts`：把已准入的安全树通过 DOM API 渲染为真实节点；动态文本只走 `createTextNode`/`textContent`，不使用片段 `innerHTML`。

裁定规则：

- `public`（可公开）：占位符槽位正确，解析后只有一个 `span.obs-fragment` 根；标签、属性、class、状态枚举、目标 ID 和嵌套深度均在契约内；无事件属性、脚本协议、注释/文档声明、错配或未闭合标签。
- `return`（需退回）：任何阻断问题都会使该条退回；每条问题包含 `code`、`category`（`attribute` / `element` / `text`）、消息、修复建议、证据和基于替换后原始字符串的 `start/end/line/column/approximate` 位置。

公开数与退回数恒等于片段总数；不存在无裁定结果的条目。当前基础批次结果为 18 公开、6 退回，合法误拒 0，可疑放行 0。

## 三语境一致性

同一条合法片段使用同一份 `SafeNode[]` 安全树，在三个语境分别由 `renderFragmentTree` 构建：

- 目标目录列表：`#catalog-list > li.catalog-row > .catalog-fragment-slot`。
- 排程面板：`#schedule-list > article.schedule-card > .chart-container > .chart-annotation-slot`。
- 导出预览：`#export-sheet > article.export-row > .export-fragment-slot`。

浏览器验收逐条比较三个根节点的 `outerHTML` 和 `textContent`，并检查祖先槽位/图表容器。18 条基础对照和 54 条三倍对照均为零不一致。每条片段的排程路径与其原始提交位置一致，目录和导出路径不同；报告记录 48 个基础位置迁移证据。

## 构建产物收敛

Vite 仍负责 TypeScript 打包和 CSS 提取；`scripts/converge-build.mjs` 在构建后：

- 删除 source map 和名称命中调试文件/目录。
- 将 hash JS/CSS 内联进 `dist/index.html`，删除 `dist/assets`，使公开发布页只有一个自包含 HTML 和 `csp.json`。
- 对内联脚本和样式实际文本计算 SHA-256，生成严格 CSP：默认 `default-src 'none'`，脚本/样式只允许对应 hash，图片允许 `self` 和 data URI，禁止表单、对象、框架嵌入和外部连接。
- 用 `scripts/clue-scan.mjs` 扫描 `dist` 中给定线索清单；同时验收脚本通过 HTTP 重新获取发布页并复查线索。扫描器另用临时 planted clue 自检，避免“零命中”来自扫描器失效。

当前线索清单 `data/debug-clue-list.json` 覆盖内部目标目录全局映射、仪器配置调试映射、内部路径、环境变量常量、调试 JSON 文件名和 sourceMappingURL。最终 `dist` 与 HTTP 复查均为 0 命中。

## 性能与浏览器指标

最新报告（环境为 Node v20.19.5、Playwright Chromium 1255）：

- 基础受限冷缓存：CDP 接收 69,851 字节，Performance/Navigation 统计约 70,151 字节，远低于 800 KiB。
- 基础 `data-interactive-at` 约 0.50 s，低于 2.3 s；实测 CLS 约 0.0022，低于 0.1。
- 三倍规模：72 片段/54 目录行，ready 约 0.52 s，低于 3.2 s；边界、保真、零放行保持。
- 逐片段裁定 P95 中位时延基础与三倍均约 0.10 ms，比值 1，低于 2 倍上限。

验收使用 CDP `Network.setCacheDisabled` 和 `Network.emulateNetworkConditions`（150 ms 延迟、约 220 KB/s 下载），并通过 `PerformanceObserver` 收集 `layout-shift`。

## 集成建议

后端或编辑端可直接调用：

```ts
import { adjudicateBatch } from './src/index.js';

const report = adjudicateBatch(fragments, 'base');
for (const result of report.results) {
  if (result.decision === 'public') renderSafeTree(result.safeTree, document);
  else showIssues(result.issues);
}
```

若平台已有自己的渲染器，可只使用 `adjudicateFragment` 返回的 `safeTree`/`visibleText`/`boundarySignature`；不要把替换后的原始字符串传给 `innerHTML`。
