# 云栖麓谷 · 园林种植设计图纸工作台

面向苗圃现场的低带宽平板与绘图桌两档视口，打开某园林项目的种植设计图纸页：
首屏即见图纸画布与苗木清单摘要，随后通过缩放、拖动逐分区查看植被配置、地形标高与日照条件注记、
构件规格与图标；并内置一套真实 Chromium 验收脚本，对题面全部时延、字节、请求、位移、
内容一致性、资源复用与三倍规模/内存指标进行同一构建、同一批数据上的共同度量。

技术栈：**TypeScript + Vite（零运行时框架）+ Vitest + Playwright Core（真实 Chromium）**。

## 快速开始

```bash
npm install            # 仅安装 devDependencies（playwright-core 不下载浏览器，复用本机 Chromium 缓存）
npm run generate       # 由固定种子重新生成 base / triple 两组数据集与图标（已随工程提供生成结果）
npm run build          # generate + tsc --noEmit + vite build（产物在 dist/，public/ 数据与图标会复制进去）
npm run serve          # 本地静态服务 http://127.0.0.1:46120 （node scripts/server.mjs）

npm test               # Vitest：相机数学 + 数据集形态/三倍倍数/逐条回查（9 项）
npm run smoke          # 快速真实浏览器冒烟（base/tablet，约 15 秒，输出 reports/smoke-result.json 与截图）
npm run acceptance     # 完整验收矩阵：npm run build 后运行 scripts/acceptance.mjs
```

直接运行验收器（已构建时）：

```bash
node scripts/acceptance.mjs                 # 默认 11 次/单元，base+triple × tablet+desk × normal+restricted
ACCEPT_REPEATS=3 node scripts/acceptance.mjs
ACCEPT_SCALES=base ACCEPT_VIEWPORTS=tablet ACCEPT_LINKS=normal,restricted node scripts/acceptance.mjs
```

可选压力场景：`ACCEPT_RESTRICTED_TOUR=1 npm run acceptance` 会额外在受限网络画像下
对每个视口/规模再跑一轮 56/168 次真实手势巡回（默认关闭；主验收的 r3 已在常规网络下
对两档视口与两组规模做同等强度采样）。静态服务对 JS/CSS/JSON/SVG 按需 gzip
（`Accept-Encoding: gzip`），与现场低带宽主机上的压缩传输一致。

验收产物：

- `reports/acceptance-report.json`：全部样本、分位、预算、CLS、错配明细、资源账目、内存与逐条 PASS/FAIL。
- `reports/acceptance-summary.md`：可直接阅读的指标表与失败项。
- `reports/screenshots/`：首屏、密林区、失败分区等证据截图（该目录不入库）。

环境约定（本机已验证，脚本自动处理）：

- Chromium：`/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`，可用 `CHROME_PATH` 覆盖；
  缺少系统库时通过 `LD_LIBRARY_PATH=/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu` 启动。
- 中文字体使用本机已装的 `Noto Sans SC / WenQuanYi Micro Hei`（验收器以 `HOME=/home/liang` 启动浏览器以可见字体），
  页面**不下载任何 Web 字体**，从根上消除“字体就绪后整片跳位”。
- 验收网络画像（CDP `Network.emulateNetworkConditions`）：
  常规 `latency=8ms, 4MB/s`；受限 `latency=150ms, 220KB/s`（另在脚本中保留 `harsh` 档常量）。
- 视口：苗圃平板 `1024×768`（另测 `820×1180` 竖屏响应式）；绘图桌 `1920×1080`。
- 静态服务端口默认 `46120`（验收器主服务与内存单元均自动选取空闲端口），可用 `ACCEPT_PORT` 固定。

最近一次 `npm run acceptance`（同一构建、同一批数据、每单元 11 次重复，真实 Chromium + CDP 网络画像）
结果为 **120/120 检查通过、退出码 0**，完整数据见 `reports/acceptance-report.json` 与
`reports/acceptance-summary.md`。关键实测（在与多个并行任务共享、负载较高的本机取得，仍有充裕余量）：

| 指标（题面界限） | 实测区间 |
| --- | --- |
| 首屏可读 p95，常规（≤1.7s） | 153–251 ms |
| 首屏可读 p95，受限（≤3.1s，最长 ≤4.2s） | 962–1036 ms（n=11 时 p95 取最大样本） |
| 首屏脚本/样式/图标字节（≤400 KiB） | 18.55 KiB（gzip 后线网字节） |
| 首屏请求条目（≤24）/ 其中图标+字体（≤12） | 6 / 4（字体 0） |
| 拖动呈现 p95（≤500 ms） | 293–492 ms（每单元 56/168 次真实手势） |
| 拖动呈现最长（≤1.8s）/ >900ms 停顿占比（≤5%） | ≤1445 ms；最高 3/168 = 1.8% |
| 累计布局位移 CLS（≤0.02）/ 位移注记比例（≤1%） | ≤0.0067；0/421（基准）、0/1263（三倍） |
| 注记文本/构件规格/苗木清单错配 | 0（画布覆盖层 DOM + 分区详情 DOM + 清单 DOM 逐条比对） |
| 会话图标/字体重复请求 | 0；每分区去重唯一图标 ≤ 6（≤8）；预算类请求 23 ≤ 24+8N |
| 三倍/基准受限首屏 p95 增长（≤1.5×） | 平板 1.08×、绘图桌 1.01× |
| 页面渲染进程峰值 RSS（≤448 MiB） | 基准 259.6 MiB、三倍 398.0 MiB |
| 失败分区标识（r8） | 基准 1 个、三倍 3 个图标缺失分区：红虚线边界+斜纹+徽章+图例+详情横幅+回退标记全部可辨认 |

## 数据集（随工程提供，确定性可再生成）

生成器：`scripts/generate-data.mjs`（固定种子，重复执行字节级稳定）。

```
public/data/
  manifest.json                 # 两组规模的总数与图标目录
  base/
    project.json                # 项目元数据 + 48 条苗木清单 + 8 个分区摘要（几何/计数/失败引用）
    zones/<zoneId>.json         # 每分区注记与构件明细（按需懒加载的分片）
  triple/
    project.json                # 24 分区 + 144 条苗木清单（均为 base 的 3 倍）
    zones/<zoneId>.json         # 1263 条注记 + 174 个构件（均为 base 的 3 倍）
public/icons/*.svg              # 19 个构件图标（手写 SVG，单文件约 1KB）
```

基准规模覆盖题面全部形态：

| 形态 | 分区 | 数据 |
| --- | --- | --- |
| 仅有图纸、无注记 | `Z02-LAWN` 中央草坪区 | 0 注记 / 2 构件 |
| 只有一条注记 | `Z03-PATH` 园路花境区 | 1 注记 / 3 构件 |
| 同一分区数百条注记 | `Z04-DENSE` 密林背景区 | 320 注记 / 24 构件（网格锚点） |
| 图标引用缺失 | `Z07-WATER` 滨水湿地区 | 2 个被引用但不生成的 SVG → 真实 404 |
| 多字节中文 + 超长规格串 | 全区，重点 `Z01/Z04/Z08` 与苗木清单 | 单条最长 300+ 字规格 |
| 首屏可读分区（无需图层切换） | `Z01-ENTRANCE` 入口形象区 | 6 注记 / 4 构件，初始相机直接定位到可读缩放 |

三倍组按同一套 archetype 实例化 3 份：分区 8→24、注记 421→1263、构件 58→174、清单 48→144，
边界形态等比保留（3 个无注记区、3 个单注记区、3 个 320 注记密林区、3 个图标缺失区）。

数据 schema：`garden-plan-data/v1`（清单）与 `garden-zone/v1`（分片），
`src/data/schema.ts` 提供运行时校验；Vitest 与验收器都以磁盘上的同一批 JSON 作为真值逐条比对。

## 工程结构与达标策略

- `index.html`：单页骨架（顶栏、画布区、苗木清单侧栏、分区导航、资源账目抽屉）；favicon 为内联 data URI，不产生请求。
- `src/main.ts`：按 `?dataset=base|triple` 启动 `Workbench`。
- `src/engine/camera.ts`：世界坐标↔屏幕坐标、以光标为锚的缩放、平移、全图适配、边界约束、多边形命中。
- `src/engine/renderer.ts`：Canvas 2D 绘制图纸底图（网格、分区多边形、台地等高线、日照弧、水面线、
  缺失分区红色虚线边界 + 斜纹失败填充、分区名胶囊）；DPR 上限 2，rAF 合并重绘。
- `src/engine/labels.ts`：`#world-layer` 以单一 `transform: translate+scale` 承载全部地图注记与构件图标；
  注记用世界坐标 `left/top` 锚定、固定宽度卡片（右侧/左侧自适应翻转），不做异步占位替换；
  挂载后复核布局尺寸位移。
- `src/engine/icons.ts`：图标 URL 会话内只 `fetch` 一次并缓存结果（成功内联 SVG、失败缓存为失败），
  同一已访问分区/同一图标在本次会话绝不重复请求；缺失图标渲染固定尺寸的红色警示回退标记。
- `src/engine/audit.ts`：资源账目（分类/字节/时刻）、`layout-shift` 观测、交互时延样本、分位统计。
- `src/engine/workbench.ts`：数据加载编排、首屏就绪契约、指针/滚轮交互、视口相交懒加载、
  首屏后 1.2s 仅预取后续 2 个分区的有界预取、分区详情浮层、资源抽屉、`window.__GARDEN__` 自动化 API。
- `src/ui/panels.ts`：全量苗木清单（所有条目均在 DOM，无截断）、分区导航状态、分区详情
  （构件规格 + 全部注记的可读列表）、资源账目表格。
- `scripts/server.mjs`：零依赖静态服务，正确 MIME、路径穿越防护、`/icons`、`/data` 与哈希资源缓存头、`/__health`。
- `scripts/acceptance-lib.mjs` / `acceptance.mjs` / `smoke.mjs`：真实 Chromium 度量与判定。

### 对业务要求的对应

1. **首屏可读时延**：首屏关键路径只有 `index.html + 1 个 JS + 1 个 CSS + project.json（清单/分区摘要）
   + 首屏分区 1 个分片 + 该分区 4 个图标`；就绪信号为 `<html data-app-ready="true">` 且
   `data-first-render-at` 写入 `performance.now()`。初始相机直接把 `Z01-ENTRANCE` 放到约 0.82–1.15× 可读档，
   不切换任何图层即有 6 条中文注记与 4 个图标可读；苗木清单 48/144 行一次性全量渲染。
2. **首屏预算**：构建产物 JS≈34 KiB、CSS≈14.7 KiB（gzip 后约 12.2/4.0 KiB），首屏脚本/样式/图标合计约 52 KiB、
   6 条请求、其中图标 4 条、字体 0 条，远低于 400 KiB / 24 条 / 图标字体 12 条；数据 JSON 属数据集输入，
   验收报告同时单列其字节以便核查。未内联任何分区注记或图标。
3. **拖动缩放时延**：相机变换只作用于合成层 transform，Canvas 底图 rAF 重绘；分区分片按视口相交懒加载、
   图标全局去重缓存、相邻分区有界预取；验收以真实 `mouse.wheel/down/move/up` 手势按 7 类操作/分区采样
   （基准 56 次、三倍 168 次），p95/最长/超 900ms 停顿占比全部判定。
4. **布局位移**：不使用 Web 字体（系统 CJK 立即可用），图标槽位固定尺寸且图标在注记节点挂载前解析，
   注记卡片一次性以最终文本挂载、无“回退方块/占位矩形→替换”；CLS 由浏览器 `layout-shift` 与应用侧
   逐注记尺寸复核双重统计（实测 CLS≈0.0067，位移注记 0/421）。
5. **内容零错配**：验收器从磁盘数据集取真值，分别比对画布覆盖层注记 DOM、分区详情中的注记/构件规格 DOM、
   苗木清单 DOM 的 id 与完整文本（含多字节中文与 300+ 字规格串），并核对数量；不隐藏分区、不截断、不只取前若干条。
6. **资源归属与复用**：每条脚本/样式/图标/字体请求按 URL 分类入账；巡回会话内图标/字体 URL 重复请求数为 0；
   每分区去重后唯一图标引用 ≤ 8；总会话预算类请求 ≤ `24 + 8×分区数`。
7. **三倍规模**：同一构建切换 `?dataset=triple` 即 3× 数据；验收对三倍重复 r1/r2/r4/r5/r6 全部判定，
   并计算受限网络 p95 相对基准倍数（≤1.5）；内存用 `ps` 采样渲染进程 RSS 峰值（基准实测≈233 MiB，上限 448 MiB）。
8. **失败分区**：`Z07-WATER`（三倍为 3 个实例）的缺失图标产生真实 404，画布以红色虚线边界、斜纹填充、
   红色“失败分区·图标资源缺失”徽章、左下角图例、导航红 dot/“图标缺失”标签、详情红色横幅与回退警示标记
   共同区分；该分区 40 条注记与 8 个构件仍全部可读且比对一致，其余分区不受影响。

## 自动化 API（供验收/辅助工具使用）

页面暴露 `window.__GARDEN__`：`whenReady()`、`whenZoneSettled(id)`、`getCamera()`、`getStageRect()`、
`projectWorldToScreen(x,y)`、`getManifest()`、`getShard(id)`、`getOverlaySnapshot()`、`getDetailSnapshot(id)`、
`getNurserySnapshot()`、`getAudit()`、`getCls()`、`measureLayoutStability()`、`recordInteraction(sample)`、
`getMemory()`、`selectZone(id)`。根元素就绪契约：`<html data-app-ready="true" data-first-render-at="<ms>">`。

## 说明

- 本工程不依赖任何外部网络服务；运行时不请求 Google Fonts、CDN 或第三方接口。
- 未提交 `dist/`、`.tmp/`、`reports/screenshots/`（见 `.gitignore`）；`reports/*.json|*.md` 为验收证据。
- 重新生成数据后请重新 `npm run build`，以保证 `dist/data` 与 `public/data`、验收真值三者同批。
