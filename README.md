# 再材 · 可再利用建筑材料目录

面向移动端现场选材的 Vite + TypeScript 单页应用。目录常驻 DOM，材料详情按路由分块按需取得；同一构建内返回目录不重新加载页面，并保留筛选、列表顺序和滚动位置。

## 运行

```bash
npm install
npm run dev        # 开发服务，默认 http://127.0.0.1:4173
npm run build      # 类型检查 + 生成样例数据 + 构建 dist/
npm run serve      # 托管 dist/，支持 SPA 路由与缓存验证
npm run test:e2e   # 构建后运行 Playwright 验收
```

Playwright 首次运行前如需浏览器系统依赖：

```bash
npx playwright install chromium
npx playwright install-deps chromium
```

## 样例数据

`scripts/generate-data.mjs` 生成 42 条材料，覆盖 6 类材质、多规格材料、重复图片引用、空结果组合与单条结果组合。生成结果位于：

- `src/generated/catalog.ts`：随主包下发的目录索引。
- `public/data/materials/<id>.json`：按材料拆分的详情分块。
- `public/data/revisions/<id>.json`：小体积版本探针。
- `public/data/version.json`：构建级版本清单。

可直接用于验收的两组筛选：

- 单条结果：材质“玻璃” + 规格 `1000×2000×6`，仅保留 `m22`。
- 空结果：材质“玻璃” + 规格 `200×100×40`，结果为 0。

## 关键实现

- **导航不重载**：材料卡片是真实 `/materials/<id>` 链接，点击后通过 History API 切换视图；目录 DOM 不销毁，返回时同步恢复 `scrollY` 和筛选状态。
- **分块复用与更新**：详情按材料读取独立 JSON，内存 LRU 最多保留 8 份，并通过 Cache Storage 跨整页重载保留分块副本。再次进入时用 `HEAD` 的 `ETag` / `X-Data-Revision` 核验；版本未变直接复用，版本变化则重新取得并替换旧规格，绝不静默沿用旧值。
- **请求失败降级**：详情请求最多重试 3 次；仍失败时使用固定尺寸的“待核验”占位，目录与其他材料继续可操作。
- **布局稳定**：图片声明宽高与固定宽高比，卡片、可信度面板、库存区和规格表预留稳定尺寸。实测往返及筛选过程 CLS 为 0。
- **静态资源复用**：Service Worker 对带内容版本的图片和构建资源采用缓存优先；版本探针与材料分块绕过静态缓存，保证新版本可见。
- **可信度呈现**：详情页逐项显示“目录索引 / 材料资料 / 现场图片”的来源状态（本地复用、本次新取得、尚未就绪、可能已过期、资料缺失），并提供“采信本次查阅 / 暂不采信”的现场决定。核验未完成或资料过期时不能采信。
- **状态同步**：目录汇总可信度随筛选更新；材料版本变化会原地更新卡片库存与规格，并在目录隐藏时保留滚动锚点。

## 缓存头

本地 `scripts/serve.mjs` 按资源语义设置：

- `/assets/*`、`/images/*`：`public, max-age=31536000, immutable`
- `/data/materials/*`、`/data/revisions/*`：`no-cache`，并返回内容哈希 `ETag` 与 `X-Data-Revision`
- `/data/version.json`：`no-store`
- `index.html`：`no-cache`

## 验收观测

页面暴露只读调试快照，便于自动化读取：

```js
window.__GSB__.snapshot()
```

快照包含当前路由、筛选、可见条目顺序、滚动位置、CLS、返回首帧耗时、当前导航重复传输字节、详情可信状态与缓存条目数。

本地服务提供仅用于验收的控制端点：

```text
PUT  /__control/materials/:id   替换材料 JSON（用于模拟新版本）
POST /__control/failure         配置某路径临时失败
DELETE /__control/failure       清除失败注入
POST /__control/reset           恢复样例材料
```

## 实测结果

在 390×844 移动视口、真实 Chromium、常用及受限带宽下：

- 目录 → 详情 → 返回：筛选、条目顺序、`scrollY` 完全一致。
- 返回首帧 95 分位约 `71 ms`，低于 `300 ms`。
- 往返累计布局位移 `0`，低于 `0.1`。
- 内容未变时再次进入详情，材料分块 GET 字节为 `0`；仅发生零正文的版本 `HEAD`。
- 连续比较 42 条材料时，渲染进程 RSS 峰值在多轮运行中约 `187–225 MiB`，低于 `256 MiB`；相对首次详情导航后的峰值约增长 `19%–35%`，低于 `40%`。详情缓存上限固定为 8 份。
- 版本替换后详情显示新库存，返回目录后卡片同步新库存且筛选与位置不变。
- 单条结果、空结果、整页重载复用、失败分块、版本替换、采信交互与内存上限均由 `tests/app.spec.ts` 覆盖。
