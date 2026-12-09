# 分拨中心多标签值班工作台 · 构建与真实浏览器推送验收

本工程从固定种子生成分拨批次数据，实现看板、包裹轨迹检索、装卸区状态三个同源视图，并用真实本地 Chromium + Playwright 完成 1/3/6 标签页、三档网络/设备组合、六轮开闭环内存和三轮复现验收。

**最终裁定：`FULL_ROLLOUT_ALL_STATION_TIERS`，可推送全部受测工位档位。**

- 最终构建标识：`SC-35f58e63ab3c`
- 源码指纹：`35f58e63ab3ca2d9a785d68c4e6a6af3324275d3429fa13f5b6124ec9eb844d9`
- 产物指纹：`8106ff092d20e23c91a253058efd5dc837b10a10ac56c5f8f51bf78116071b32`
- 完整报告：`artifacts/acceptance/acceptance.md`
- 可扫描工作台报告：`artifacts/acceptance/workbench-report.html`
- 机器结果：`artifacts/acceptance/results.json`

## 一键复现

```bash
npm install
npm run verify
```

`npm run verify` 依次执行：固定种子数据生成、TypeScript 类型检查、Vite 生产构建、esbuild 打包验收器、真实 Chromium 矩阵验收、Markdown/HTML 报告生成。

仅启动人工查看的托管服务：

```bash
npm run build
npm run serve -- --port 43173 --bandwidth 1.5 --rtt 160
# 打开 http://127.0.0.1:43173/#/dashboard
# 轨迹：http://127.0.0.1:43173/#/track
# 装卸：http://127.0.0.1:43173/#/dock
```

当前 WSL 环境若 Chromium 缺少 `libnss3`/`libnspr4`，验收器会自动复用本机 `~/.local/chrome-libs` 或相邻工程的 Chromium 库目录，并通过 `LD_LIBRARY_PATH` 启动；中文字体使用随工程固化的 `runtime/fonts/wqy-microhei.ttc` 和验收器生成的 `artifacts/acceptance/fontconfig.conf`。

## 数据与边界

- 固定种子：`20261210`，生成 12 个批次、134 条批次条目引用、120 个唯一包裹、120 个轨迹文件、960 条轨迹事件。
- 空批次：`B-20261209-03`、`B-20261210-07`；空批次仍完整展示归属、0 条摘要和 6 个装卸区记录。
- 相邻批次重复包裹：`PKG-00007` 同时被 `B-20261209-04` 与 `B-20261209-05` 引用；`PKG-00012` 同时被 `B-20261210-08` 与 `B-20261210-09` 引用。
- 并列时间戳：`PKG-00007` 的 seq 4/5 均为 `2026-12-09T08:12:00+08:00`；规范顺序为时间倒序、同时间按事件序号倒序，验收断言前两位 seq 为 `[5, 4]`。

生成逻辑在 `src/data/fixture.ts`，排序与摘要规则在 `src/data/model.ts`，生成脚本在 `scripts/generate-data.ts`。

## 首屏与共享资源约束

- 首屏关键区域 `critical-overview` 同时包含当前批次 ID、批次归属、包裹条目摘要、装卸区状态和构建 ID；探针要求文本、尺寸、可见性和数据期望值全部通过后才记录 `firstReadableMs`。
- 轨迹结果按包裹号拆为 `/data/traces/<packageId>.json`，仅在提交检索后请求；图表渲染器是独立懒加载 chunk `/assets/dispatch-chart-*.js`，首屏阶段不下载。
- 跨标签共享批次数据由 `src/workbench/broker.ts` 协调：短 Web Lock 选举来源标签、`BroadcastChannel` 发布核心数据、`localStorage` 按构建 ID 缓存同上下文后续波次。
- 图表模块只由一个图表 Leader 标签动态导入并渲染 SVG，再通过 BroadcastChannel RPC 返回给其他标签；因此同一轮中 `batches.core.json` 与 `dispatch-chart-*.js` 的浏览器 Resource Timing/网络归属均为 1 次。
- `scripts/server.ts` 提供静态产物、`/api/dock-status` 刷新接口、RTT 延迟和全局带宽令牌桶整形；网络条件不是只写在配置里，而是作用于真实本地 HTTP 响应。

## 验收矩阵（最终同轮结果）

| 工位档位 | 带宽 / RTT / DPR / 视口 | 并发 | 首屏最大可读 | 共享重复请求比 | 核心交互 P95 / 最大 | 结果 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| 弱网值班工位 | 1.5 Mbps / 160 ms / 1.0 / 1280×720 | 1 | 1290.4 ms | 0.00% | 195.1 / 195.1 ms | 通过 |
| 弱网值班工位 | 同上 | 3 | 1329.1 ms | 0.00% | 195.8 / 196.5 ms | 通过 |
| 弱网值班工位 | 同上 | 6 | 1344.9 ms | 0.00% | 198.6 / 204.5 ms | 通过 |
| 标准值班工位 | 5 Mbps / 80 ms / 1.25 / 1920×1080 | 6 | 489.8 ms | 0.00% | 115.1 / 132.2 ms | 通过 |
| 高清调度工位 | 10 Mbps / 40 ms / 1.5 / 1440×900 | 6 | 292.7 ms | 0.00% | 87.0 / 101.6 ms | 通过 |

全部 9 个“3 档网络设备组合 × 1/3/6 并发”场景均通过；每个场景的功能核对包含批次切换、边界批次、轨迹排序、装卸刷新、控制台错误和网络失败检查。

全量样本统计（含三轮六页复现）：

- 批次切换 210 次，全部成功；P95 `59.0 ms`，最大 `86.4 ms`。
- 轨迹查询 168 次，全部成功；P95 `204.5 ms`，最大 `209.2 ms`。
- 装卸区刷新 42 次，全部返回与固定种子逐字段一致；P95 `199.9 ms`，最大 `201.3 ms`。
- 阈值为切换/轨迹 P95 ≤ 800 ms、最大值 ≤ 2000 ms；实测有充足余量。

## 内存与复现

六页连续开闭环协议执行 3 轮独立重复，每轮不少于 6 个开关波次，共 18 个内存轮次。采样以 CDP `SystemInfo.getProcessInfo` 的 browser 进程为根，枚举 `/proc` 后代进程 RSS，每 150 ms 取峰值。

- 三轮六页 wave1 峰值：`816.5 / 828.5 / 827.3 MiB`，均低于 `900 MiB`。
- 18 轮全局峰值：`828.5 MiB`。
- 首轮之后各轮稳定在约 `786–799 MiB`；主验收轮第 3→6 轮峰值增长 `-12.9 MiB`，后期斜率 `-3.83 MiB/轮`，判定收敛。
- 三轮波动：首屏最大 `22.8 ms`、核心交互 P95 `7.7 ms`、内存峰值 `12.1 MiB`；裁定三次均为 `FULL_ROLLOUT_ALL_STATION_TIERS`。

验收浏览器记录为 Chromium `159.0.8154.6`，启动参数包含 `--process-per-site --disable-gpu --no-proxy-server --disable-dev-shm-usage` 等；完整参数和内存口径见 `artifacts/acceptance/browser.json` 与报告“构建与托管对应”。

## 证据与归属文件

- `artifacts/acceptance/results.json`：总结果、9 个矩阵场景、三轮复现、内存摘要、构建证明和裁定。
- `artifacts/acceptance/acceptance.md`：人读验收报告。
- `artifacts/acceptance/workbench-report.html`：可在浏览器打开的跨标签工作台报告。
- `artifacts/acceptance/network-ledger.jsonl`：Playwright 捕获的请求、标签、角色、URL、资源类型、状态和响应字节。
- `artifacts/acceptance/tab-observations.jsonl`：每个标签的可读时刻、DOM 核对、Resource Timing、首屏/交互后字节和样本。
- `artifacts/acceptance/interactions.jsonl`：边缘到可见更新的逐条样本。
- `artifacts/acceptance/memory-rounds.jsonl`：18 个开闭环轮次的 RSS 峰值、关闭后 RSS 和高占用进程。
- `artifacts/acceptance/server-access.jsonl`：本地托管服务的实际请求日志、整形档位、状态和字节。
- `artifacts/acceptance/build-attestation.json`：127/127 个 dist 文件哈希、托管响应头 `X-Build-Id`、页面构建标识一致性。
- `artifacts/acceptance/conflicts.json`：共享资源重复冲突清单；本轮为空。
- `artifacts/acceptance/screenshots/`：真实 Chromium 截图。

## 代码结构

- `src/main.ts`：工作台 UI、路由、交互计时和图表挂载。
- `src/workbench/broker.ts`：跨标签核心数据与图表共享协调。
- `src/charts/dispatch-chart.ts`：零依赖懒加载 SVG 图表渲染器。
- `src/data/fixture.ts`：固定种子数据生成器与边界数据。
- `src/data/model.ts`：稳定排序、摘要和可读判定。
- `scripts/build.ts`：生成构建 ID、运行类型检查与 Vite 构建、输出产物清单。
- `scripts/server.ts` / `scripts/serve.ts`：带弱网整形的静态与 API 托管。
- `scripts/audit.ts` / `scripts/audit-utils.ts`：Playwright 矩阵、网络归属、交互、内存和判定。
- `scripts/report.ts`：Markdown/HTML 工作台报告。
- `config/observation-profiles.json`：并发档位、网络、RTT、DPR、视口和阈值。

原始任务书归档在 `docs/TASK_PROMPT.md`。
