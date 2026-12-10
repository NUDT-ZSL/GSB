# 雪场运营调度看板

面向缆车站与雪道入口的山间信号环境，提供雪道开放清单、缆车等待曲线和雪道安全告警流的统一值班看板。工程使用 **TypeScript + Vite + 零运行时框架**，以稳定 ID、幂等同步账本、IndexedDB/Service Worker 和确定性本地数据保证断连恢复后的口径一致、告警不重不漏，并保留调度员的筛选与展开工作位。

## 快速运行

```bash
npm install
npm run build
npm run serve
```

打开 <http://127.0.0.1:4188/?scenario=base>。服务器默认监听 `127.0.0.1:4188`，使用 gzip/Brotli 和正确 MIME；也可以使用 `npm run dev` 启动 Vite 开发服务器。

其他数据档：

- `/?scenario=base`：60 条雪道、12 部缆车的基准档。
- `/?scenario=large`：180 条雪道、36 部缆车的约 3 倍规模档。
- `/?scenario=edge`：4 条雪道的边界全集，包含 5/30/180 秒时间线、多次状态变更、重复告警 ID、解除/撤销和超长描述。
- `/?scenario=single`：单雪道、单缆车。
- `/?scenario=empty`：空看板。

数据档也可通过页面右上角“数据档”切换；切换会进入对应查询参数，不影响同一数据档内的恢复状态保持。

## 自动化验收

```bash
npm run acceptance
```

该命令会重新生成数据、类型检查、构建、内联首屏资源，然后用 Playwright Core 驱动本地 Chromium 执行 `scripts/acceptance.mjs`。报告写入：

- `reports/acceptance-report.json`：完整机器可读结果。
- `reports/acceptance-summary.md`：摘要与关键指标。

常用环境变量：

- `CHROME_PATH=/path/to/chrome`：指定 Chromium；默认使用本机 Playwright 缓存中的 Chromium。
- `ONLY=first`、`ONLY=outage`、`ONLY=perf`、`ONLY=memory`、`ONLY=retention`：只运行指定阶段，多个阶段用逗号分隔。
- `OUTAGE_CASES=edge:5000,edge:30000,edge:180000,base:5000,base:30000,large:5000`：自定义中断用例。
- `MEMORY_CYCLES=4`：base/large 各自连续断连恢复轮数。

轻量浏览器冒烟：

```bash
npm run serve &
SCENARIO=edge npm run smoke
```

离线刷新/IndexedDB 快照回退检查：

```bash
npm run serve &
npm run check:reload
```

## 本地数据与边界覆盖

`scripts/generate-data.mjs` 是确定性生成器，输出到 `public/data/<scenario>/`：

| 数据档 | 雪道 | 缆车 | 初始告警 | 恢复投递 | 覆盖边界 |
| --- | ---: | ---: | ---: | ---: | --- |
| `empty` | 0 | 0 | 0 | 0 | 空看板确定空态 |
| `single` | 1 | 1 | 1 | 3 | 单雪道、重复投递、解封收束 |
| `edge` | 4 | 3 | 2 | 15 | 多次状态变更、重复 ID、撤销、约 1.9k 字超长描述、180 s 时间线 |
| `base` | 60 | 12 | 10 | 12 | 基准规模、区域归属、重复标识、超长告警、5/30/180 s 变更 |
| `large` | 180 | 36 | 12 | 5 | 约 3 倍规模、扩容恢复、内存与字节比 |

每个 `recovery.json` 都内嵌 `expectations["5000" | "30000" | "180000"]`，包含该中断截止时刻的雪道状态、缆车等待值、唯一告警 ID、广播数、重复投递数、解除/撤销 ID 和归属问题数。验收脚本独立读取这些期望并与浏览器内核、DOM 三方比对。

## 同步与一致性设计

- 首屏只请求内联后的 HTML 文档和当前档 `overview.json`；完整 `details.json` 在首帧后按需加载，`sw.js` 在首屏标记后注册。
- `SyncEngine` 监听 `offline`/`online`，并以 200 ms 轮询 `navigator.onLine` 作为事件遗漏兜底；降级开始即显示可辨横幅、降级原因、上次成功同步时刻和降级开始时刻。
- 恢复时拉取 `recovery.json`，按本次真实降级区间 `cutoffMs` 过滤事件；雪道状态、缆车曲线和告警均通过稳定 ID 合并。
- `DashboardStore` 使用 `Map<id, entity>` 和有序 ID 列表，不依赖数组下标；恢复后调用同一渲染层，不刷新页面、不重建 Workbench。
- 告警投递按 `deliveryId` 去重；同一 `alert.id` 的相同版本重复投递只计数，不生成第二张卡片或第二次广播。新告警 ID 只产生一条播报账本和一个 aria-live 文本；同一告警的版本更新在原卡片内呈现状态与 `resolution` 收束块。
- 已解除/撤销告警始终在原卡片内显示独立“收束结论”，包含结论类型、说明、处置人和时间，不会并入相邻告警。
- 所有告警的 `trail/lift/zone` 归属都经过校验；区域筛选使用 `zoneId`，与雪道数据一致。
- IndexedDB 保存 Workbench、同步日志和最近成功快照。断连状态下刷新时，Service Worker 提供外壳回退，数据层使用最近快照启动并进入降级提示。

## 同步记录留存

“同步记录”抽屉展示成功同步、降级开始、降级收束、错误和归并条目。`SyncLogStore` 的硬上限为：

- 最多 `2000` 条；
- 序列化估算最多 `8 MiB`；
- 超限时按时间旧者分批归并为 `compaction` 摘要；
- 每次归并都保护当前最新 `success` 与最新 `degraded-end` 锚点，不丢弃最近一次成功同步和最近一次恢复。

验收中的 `seedSyncLogs(2500)` 会主动压测该路径，并检查条数、字节和两个锚点。

## 性能与内存

- 不使用 React/Vue 等运行时框架；列表使用事件委托和一次性字符串渲染，详情按 ID 精确更新。
- 60/180 条雪道均保留在 DOM 中，不用分页或虚拟滚动削减首屏条目；单行结构轻量，筛选为同步纯函数。
- 缆车曲线每部只有一个 SVG `polyline`/`path`，没有图表库和高频动画。
- 告警描述使用 `white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; max-height: none`，超长文本完整撑开卡片，告警区独立滚动。
- 日志抽屉只渲染最新 180 条，完整账本留在 IndexedDB/内存 Store。
- 连续中断恢复复用同一 Store、DOM 容器和定时器；事件 ID、投递 ID、日志条数均有边界。

## 最近一次完整实测环境与结果

环境为 WSL Ubuntu 26.04、Node.js 20.19.5、TypeScript 5.9.3、Vite 7.1.7、Playwright Core 1.65.2 与本机 Chromium 159（Playwright `chromium-1255`）。最终一轮完整 `npm run acceptance` 的结果为 `225/225` 检查通过、退出码 `0`：

- 首屏矩阵覆盖 5 个数据档 × 桌面/手持两视口 × 常规/受限两网络；常规首屏可读最大约 `266 ms`，受限网络（150 ms 延迟、约 220 KB/s 下行）最大约 `470 ms`。
- 首屏 Resource Timing 传输字节最大约 `24.5 KiB`（压缩传输口径），远低于 `1.2/1.5 MiB`；断连前非必要资源字节为 `0`，资源归属未知数为 `0`。
- 三倍档/基准档首屏传输字节比为 `1.132`，低于 `1.4`。
- 5/30/180 s 中断恢复后，雪道与缆车口径期望差异均为 `0`；edge 180 s 的 6 条唯一告警各一张卡片、重复投递计数与期望一致，超长描述完整长度为 `1919` 字符。
- 恢复后从 `context.setOffline(false)` 返回至 `data-recovery-count` 渲染完成的实测约 `44–100 ms`，远低于 `2.5 s`；内核应用渲染约 `2.4–8.1 ms`。
- 基准筛选/详情各 120 次采样：筛选 p95 `63.8 ms`、展开 p95 `53.3 ms`，最大 `97.5 ms`；三倍档筛选 p95 `53.0 ms`、展开 p95 `57.9 ms`，最大 `78.9 ms`，均低于 `180/240 ms` p95 与 `800 ms` 上限。
- 性能阶段采样的页面渲染进程峰值 RSS 约 `277 MiB`，满足 `280 MiB` 放宽内存档与 `420 MiB` 严格档；连续 4 轮中断恢复的轮内峰值 base 约 `212 MiB`、large 约 `229 MiB`，GC 后稳定 RSS 未单调上升，large 远低于 `640 MiB`。
- 日志压测播种 2500 条后归并为 `1706` 条、约 `0.58 MiB`，最新成功同步与最新恢复锚点均保留。

不同机器的浏览器基线和调度噪声会有波动；上述数值用于说明实现余量，权威结果以 `reports/acceptance-report.json` 为准。

## 目录结构

```text
index.html                  首屏外壳、三栏语义结构、同步记录抽屉
src/main.ts                 装配、事件接线、window.__SKI__ 验收 API、SW 注册
src/types.ts                领域模型与同步协议类型
src/scenario-config.ts      五个本地数据档 URL
src/core/dashboard-store.ts 稳定 ID 合并、幂等告警/播报账本、一致性快照
src/core/sync-engine.ts     网络状态机、恢复同步、重试、快照持久化
src/core/workbench.ts       筛选与展开状态、IDB 持久化
src/lib/idb.ts              IndexedDB kv/log 封装
src/lib/sync-log.ts         2000 条/8 MiB 同步日志归并
src/lib/resource-audit.ts   首屏资源三分类与字节账目
src/ui/renderer.ts          三栏渲染、SVG 曲线、详情时间线、一致性报告
src/styles.css              响应式深色值班看板样式
public/sw.js                外壳/导航缓存，数据请求始终走真实网络
public/data/                随工程交付的本地 JSON 数据与期望
scripts/generate-data.mjs    数据生成入口
scripts/generator-utils.mjs  确定性生成工具
scripts/scenarios-core.mjs  empty/single/edge 场景
scripts/scenarios-scale.mjs  base/large 场景
scripts/server.mjs          压缩静态服务器与 /__health
scripts/inline-assets.mjs   将生产 JS/CSS 内联进 index.html
scripts/acceptance.mjs      全量浏览器验收
scripts/acceptance-lib.mjs  服务器、Chromium、节流、RSS 采样
scripts/smoke.mjs           单场景冒烟
scripts/snapshot-reload-check.mjs  离线刷新/IDB 快照回退检查
```

## 页面诊断 API

浏览器控制台或验收脚本可使用 `window.__SKI__`：

- `getState()`：连接状态、筛选、展开 ID、完整 Store、广播账本、同步日志与报告。
- `getAudit()`：资源分类、首屏字节、非必要比例和每条资源记录。
- `getConsistency()`：DOM 行/曲线/详情/告警卡片与 Store 的错挂报告。
- `applyFilter(patch)`、`expandTrail(id)`：带两帧等待的交互时延采样。
- `waitForDetails()`：按需加载完整巡检资料。
- `simulateOutage(ms)`：页面级确定性降级/恢复演练。
- `seedSyncLogs(count)`：同步日志留存归并压测。
- `openSyncDrawer()`、`closeSyncDrawer()`：打开同步记录。
