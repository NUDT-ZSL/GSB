# 天文台站低带宽排程前端 · 交付与效能裁定说明

本工作区从零交付：一套 TypeScript + Vite 的观测排程前端（4 条路由）、确定性排程样例数据、
本地静态托管服务，以及一套由**真实 Chromium + CDP 网络节流**驱动的逐路由效能审计与账目生成器。
最新一次完整审计的结论与逐项数字以 `artifacts/audit-summary.md`、`artifacts/verdict.json` 为准
（由 `npm run audit` 从当次真实浏览器加载记录重新生成）。

## 一键复现

```bash
npm install            # 仅 devDependencies：vite / typescript / playwright（不下载浏览器，使用本机缓存 Chromium）
npm run verify         # 生成样例数据 -> tsc 类型检查 -> vite build -> 真实 Chromium 全矩阵审计 + 账目
# 或分步：
npm run gen:data       # 重新生成 public/data 与 src/data/generated/plan-data.ts（固定种子，逐字节确定）
npm run typecheck
npm run build
npm run serve          # 仅启动静态托管（127.0.0.1:4319，history 回退 + gzip + 突发分块）
npm run audit          # 启动自带静态服务(4321) 并运行完整浏览器矩阵，输出 artifacts/
```

本机已缓存 Chrome for Testing 159（`~/.cache/ms-playwright/chromium-1255`），审计通过
`CHROME_PATH` 自动发现并使用仓库内 `runtime/chromium-libs`；若在全新环境安装依赖，可加
`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install` 跳过浏览器下载，再按上文“浏览器依赖”准备 Chromium。

调试过滤：`ONLY=windows,targets VIEWPORTS=desktop PHASES=primary node scripts/audit.mjs`
（`PHASES` 可选 `primary,sweep,switch,warm,scale,reports`；`SCALE=0` 跳过规模场景）。

浏览器依赖：审计自动使用 `/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`
（Chrome for Testing 159），并把仓库内 `runtime/chromium-libs/`（NSS 等 16 个随库）加入
`LD_LIBRARY_PATH`、把 `runtime/fonts/wqy-microhei.ttc` 安装到 fontconfig 用户字体目录。
在其它机器上可设置 `CHROME_PATH=/path/to/chrome`，或执行 `npx playwright install chromium`
并由审计按 Playwright 默认路径发现。

## 路由清单（`public/data/routes.json`）

| 路由 | 路径 | 形态 | 首屏可读正文 |
| --- | --- | --- | --- |
| 观测窗口表 | `/windows`（`/` 客户端替换到此） | eager，关键渲染全部在入口 chunk | 24 个当晚窗口行：时间/窗口号/目标/仪器/约束标签/状态 + 图表控件条 + 轻量 SVG 时间轴 |
| 目标目录条目 | `/targets` | 懒加载 chunk | 先渲染窗口馈源携带的 24 个当晚可排目标行，随后全量目录 120（规模 360）到达并补齐 |
| 图表区 | `/charts` | 懒加载 chunk | 本地 SVG 甘特图 + 窗口-目标文本对照清单（无图表库） |
| 交互控件台 | `/controls` | 懒加载 chunk | 窗口选择/上下个/状态过滤 + 可点选窗口列表 + 高亮反馈明细 |

## 针对题面痛点的架构决策

- **关键正文走关键路径**：基线 24 个窗口计划（含目标摘要与约束）内联进入口脚本
 （`src/data/generated/plan-data.ts`，计入脚本字节），入口 JS gzip 后约 10 KiB、CSS gzip 后约 4 KiB；
  最低档（512 kbps / RTT 300 ms）下 `readableAt` 约 0.9 s。
- **两类“重资源”显式延后且可核对**：图表区脚本 `assets/full-chart-*.js` 与全量目标目录
  `data/targets-full.*.json` 在首条窗口记录渲染（`whenFirstContent`）后经 `requestIdleCallback`
  才发起；审计断言 `readableAt < 两者 responseEnd`。
- **控件与正文同一次渲染绑定**：窗口 chip、`<select>`、上/下一个按钮、行点击均在表格渲染时绑定；
  高亮只改 class/背景/`box-shadow`/SVG `transform`/`data-*`，不触发布局；真实输入响应约 1–3 ms。
- **零 CLS 布局契约**：`body` 为 `100dvh` flex 列、`main#route-outlet` 内部滚动（`scrollbar-gutter: stable`），
  页头/页脚固定不随内容高度移动；表格使用 `table-layout:fixed` + 列宽类 + 固定高度滚动区
  （`overflow-y:scroll` 预留滚动条）；图表/控件/明细均预留固定高度；系统字体栈（含文泉驿）无 webfont 抖动。
- **路由切换只加 1 个请求**：次级路由各自为独立懒 chunk，CSS 合并为单个首屏样式（`cssCodeSplit:false`），
  共享状态/数据在入口 chunk；切换时保留旧视图直到新 chunk 就绪并显示顶部进度条，无整页空白/骨架回退。
- **规模与突发分块**：`scripts/serve.mjs` 对 `windows.scale3.jsonl?burst=large` 按 12 行/突发块
  分组写入并留组间间隔；审计以 `__SCHED_RUNTIME__={dataset:'scale3',burst:'large'}` 注入同一构建产物，
  并用 `feed:'stream'` 的基线 JSONL 对照做 1.4× 比例判定（同传输路径、同类观测）。

## 网络档位与视口（`public/data/network-tiers.json`，可切换）

| 档位 | 下行 | 上行 | RTT | CDP `downloadThroughput` |
| --- | ---: | ---: | ---: | ---: |
| `station-low`（判定最低档） | 512 kbps | 256 kbps | 300 ms | 65 536 B/s |
| `station-mid` | 2 Mbps | 512 kbps | 120 ms | 262 144 B/s |
| `campus-high` | 10 Mbps | 2 Mbps | 40 ms | 1 310 720 B/s |

视口：`desktop` 1440×900、`tablet` 768×1024（台站平板竖屏）。CDP
`Network.emulateNetworkConditions` 在 `page.goto` 前生效，覆盖文档与全部子资源。

## 度量口径（审计探针与应用埋点分离）

- `readableAt`：审计 `addInitScript` 注入的探针用 MutationObserver+rAF 判定路由主表达到批次行数
  （windows/targets=8、charts=6、controls=6）且每行 `[data-field]` 文本非空、控件存在的最早页面时钟。
- `coverageAt`/行覆盖：达到样例首屏窗口行 95%（基线 23/24；规模 69/72）；行计数取首屏初始渲染 DOM，
  无虚拟列表卸载、无隐藏表格。
- 字节：以 CDP `Network.loadingFinished.encodedDataLength` 为实际传输字节（gzip wire），
  并附 ResourceTiming 原始/解压字节与 dist 产物大小。
- CLS：`layout-shift` 条目求和，主指标剔除 `hadRecentInput`；逐条记录位移源描述并判定是否位于
  `#window-table` 内。冷启动=全新 BrowserContext；二次访问=同上下文再次导航。
- 切换：以点击导航前 CDP 请求 ID 集合为基线统计新增请求；用时取导航点击事件时间戳到目标路由
  达到 95% 行阈值的页面时钟差。
- 交互：Playwright 真实鼠标点击（CDP 输入），页面内 capture 监听记录 `event.timeStamp`，
  MutationObserver 记录高亮反馈时刻；同时核对选中行/标记/明细的实际界面状态。

## 证据与账目布局（`artifacts/`）

- `audit-summary.md`：总账目：总体两档裁定、8 条业务要求逐项判定、关键数字矩阵、口径与有界性说明。
- `verdict.json` / `accounts/route-accounts.json`：总体 `PASS_RELEASE/RETURN_FIX` 与逐路由裁定。
- `accounts/routes/{windows,targets,charts,controls}.md`：每条路由一份可回看账目——
  资源归属/字节分解表、各资源相对 `readableAt` 的先后、时序里程碑、交互响应、CLS 位置、退回核对、
  平板与各带宽档观测、切换账目、判定明细。
- `accounts/ledger.jsonl`：每行一次运行/切换的有界总账（规模=固定矩阵，不随异常路由数增长）。
- `browser-runs/<runId>.json`：该次真实浏览器加载的原始记录（CDP 资源表、标记、CLS 条目、交互、截图路径）。
- `screenshots/<runId>.png`：各路由/档位首屏实测截图。
- `audit-results.json`：全部结构化结果与 64+ 项判定明细；`server-events.jsonl`：静态服务请求/突发块事件。

## 数据与产物对应

- 样例数据由 `scripts/generate-data.mjs` 以固定种子 `0x5eed1239` 生成：基线 24 窗口 / 120 目标，
  三倍规模 72 窗口 / 360 目标；窗口记录内嵌目标摘要与 3–4 条约束（高度/月距/视宁/云量/风速）。
- 同一 `dist/` 构建产物在全部档位、视口与规模条件下被同一审计进程访问；`audit-results.json.build`
  记录 git SHA 与入口/CSS 文件名哈希，保证“构建产物—浏览器记录—账目”可对应。
