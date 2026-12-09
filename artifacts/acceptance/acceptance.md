# 分拨中心多标签前端推送验收报告

- 生成时间：2026-12-09T21:52:39.544Z
- 推送裁定：**FULL_ROLLOUT_ALL_STATION_TIERS**
- 同轮总判定：✅ 通过
- 结论：真实 Chromium 同轮验证通过：1/3/6 标签页在三档网络、RTT、DPR 与视口组合下首屏、共享下载、交互、内存和复现性均满足界限，可全量推送全部工位。

## 构建与托管对应

- 构建标识：`SC-35f58e63ab3c`
- 源码指纹：`35f58e63ab3ca2d9a785d68c4e6a6af3324275d3429fa13f5b6124ec9eb844d9`
- 产物指纹：`8106ff092d20e23c91a253058efd5dc837b10a10ac56c5f8f51bf78116071b32`
- 构建文件核对：127/127 个产物哈希一致
- 实际托管来源：`http://127.0.0.1:44222/`（响应头 `X-Build-Id: SC-35f58e63ab3c`）
- 页面页脚构建标识：`SC-35f58e63ab3c`
- 真实浏览器：Chromium 159.0.8154.6（headless，CDP browser PID `1207891`）
- 浏览器启动参数：`--no-sandbox --disable-dev-shm-usage --no-proxy-server --disable-gpu --disable-software-rasterizer --process-per-site --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows --disable-features=BackForwardCache,Translate,OptimizationHints`
- 内存口径：以 CDP SystemInfo 返回的 browser 进程为根，枚举 /proc 后代进程并合计 VmRSS/stat RSS；逐 150ms 采样取每轮峰值。
- 进程模型说明：同一来源工作台的六个同源标签使用 --process-per-site 共享渲染进程，作为值班工位托管浏览器配置的一部分记录。

## 观测档位

| 档位 | 带宽 | RTT | DPR | 视口 | 并发 |
| --- | --- | --- | --- | --- | --- |
| 弱网值班工位 / 1280x720 / DPR 1.0 | 1.5 Mbps | 160 ms | 1 | 1280×720 | 1/3/6 页 |
| 标准值班工位 / 1920x1080 / DPR 1.25 | 5 Mbps | 80 ms | 1.25 | 1920×1080 | 1/3/6 页 |
| 高清调度工位 / 1440x900 / DPR 1.5 | 10 Mbps | 40 ms | 1.5 | 1440×900 | 1/3/6 页 |

## 同轮指标矩阵

| 档位/并发 | 首屏最大 | 重复请求比 | 重复字节比 | 核心交互 P95/最大 | 功能 | 图表 | 内存峰值 | 裁定 |
| --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |
| 弱网值班工位 / 1280x720 / DPR 1.0 / 1页 | 1290.4 ms | 0.00% | 0.00% | 195.1 ms / 195.1 ms | 一致 | 1/1 | — | ✅ |
| 弱网值班工位 / 1280x720 / DPR 1.0 / 3页 | 1329.1 ms | 0.00% | 0.00% | 195.8 ms / 196.5 ms | 一致 | 1/1 | — | ✅ |
| 弱网值班工位 / 1280x720 / DPR 1.0 / 6页 | 1344.9 ms | 0.00% | 0.00% | 198.6 ms / 204.5 ms | 一致 | 2/2 | 816.5 MiB | ✅ |
| 标准值班工位 / 1920x1080 / DPR 1.25 / 1页 | 446.0 ms | 0.00% | 0.00% | 113.0 ms / 113.0 ms | 一致 | 1/1 | — | ✅ |
| 标准值班工位 / 1920x1080 / DPR 1.25 / 3页 | 483.3 ms | 0.00% | 0.00% | 113.3 ms / 113.4 ms | 一致 | 1/1 | — | ✅ |
| 标准值班工位 / 1920x1080 / DPR 1.25 / 6页 | 489.8 ms | 0.00% | 0.00% | 115.1 ms / 132.2 ms | 一致 | 2/2 | — | ✅ |
| 高清调度工位 / 1440x900 / DPR 1.5 / 1页 | 214.0 ms | 0.00% | 0.00% | 63.7 ms / 63.7 ms | 一致 | 1/1 | — | ✅ |
| 高清调度工位 / 1440x900 / DPR 1.5 / 3页 | 228.5 ms | 0.00% | 0.00% | 77.7 ms / 77.9 ms | 一致 | 1/1 | — | ✅ |
| 高清调度工位 / 1440x900 / DPR 1.5 / 6页 | 292.7 ms | 0.00% | 0.00% | 87.0 ms / 101.6 ms | 一致 | 2/2 | — | ✅ |

阈值：首屏可读 ≤ 2500 ms；共享重复比例 ≤ 5%；切换/轨迹 P95 ≤ 800 ms 且最大 ≤ 2000 ms；浏览器进程峰值 ≤ 900 MiB。

## 多轮复现

复现稳定性判定：✅ 一致

| 重复轮 | 首屏最大 | 重复比 | 交互 P95 | 交互最大 | 内存峰值 | 场景通过 | 内存收敛 |
| ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 1 | 1344.9 ms | 0.00% | 198.6 ms | 204.5 ms | 816.5 MiB | ✅ | ✅ |
| 2 | 1364.8 ms | 0.00% | 205.7 ms | 206.8 ms | 828.5 MiB | ✅ | ✅ |
| 3 | 1342.0 ms | 0.00% | 206.3 ms | 209.2 ms | 827.3 MiB | ✅ | ✅ |

波动范围：首屏 22.8 ms（容许 300.0 ms）；交互 P95 7.7 ms（容许 150.0 ms）；内存 12.1 MiB（容许 100.0 MiB）。

## 跨标签资源归属

### weak-station-720p-dpr1-t1-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 weak-station-720p-dpr1-r0-t1-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - weak-station-720p-dpr1-r0-t1-1-dashboard / dashboard：start=529.3 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 weak-station-720p-dpr1-r0-t1-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - weak-station-720p-dpr1-r0-t1-1-dashboard / dashboard：start=1291.3 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| weak-station-720p-dpr1-r0-t1-1-dashboard | dashboard | 1290.4 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |

### weak-station-720p-dpr1-t3-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 weak-station-720p-dpr1-r0-t3-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - weak-station-720p-dpr1-r0-t3-1-dashboard / dashboard：start=534.0 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 weak-station-720p-dpr1-r0-t3-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - weak-station-720p-dpr1-r0-t3-1-dashboard / dashboard：start=1300.3 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| weak-station-720p-dpr1-r0-t3-1-dashboard | dashboard | 1299.3 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t3-2-track | track | 1319.3 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t3-3-dock | dock | 1329.1 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |

### weak-station-720p-dpr1-t6-r0-memory-wave1

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 weak-station-720p-dpr1-r0-t6-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - weak-station-720p-dpr1-r0-t6-1-dashboard / dashboard：start=538.5 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 weak-station-720p-dpr1-r0-t6-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - weak-station-720p-dpr1-r0-t6-1-dashboard / dashboard：start=1330.6 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| weak-station-720p-dpr1-r0-t6-1-dashboard | dashboard | 1329.8 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t6-2-track | track | 1318.8 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t6-3-dock | dock | 1344.8 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t6-4-dashboard | dashboard | 1344.9 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t6-5-track | track | 1343.7 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| weak-station-720p-dpr1-r0-t6-6-dock | dock | 1344.8 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |

内存逐轮峰值：

| 轮次 | 峰值 MiB | 关闭后 MiB | 采样数 |
| ---: | ---: | ---: | ---: |
| 1 | 816.5 | 309.3 | 51 |
| 2 | 790.6 | 308.8 | 19 |
| 3 | 799.9 | 306.0 | 20 |
| 4 | 786.1 | 304.9 | 21 |
| 5 | 786.6 | 306.7 | 19 |
| 6 | 786.9 | 306.8 | 20 |

收敛判定：第3→6轮增长 -12.9 MiB，后期斜率 -3.83 MiB/轮，已收敛。

### standard-station-1080p-dpr125-t1-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 standard-station-1080p-dpr125-r0-t1-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - standard-station-1080p-dpr125-r0-t1-1-dashboard / dashboard：start=201.3 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 standard-station-1080p-dpr125-r0-t1-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - standard-station-1080p-dpr125-r0-t1-1-dashboard / dashboard：start=446.8 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| standard-station-1080p-dpr125-r0-t1-1-dashboard | dashboard | 446.0 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |

### standard-station-1080p-dpr125-t3-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 standard-station-1080p-dpr125-r0-t3-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - standard-station-1080p-dpr125-r0-t3-1-dashboard / dashboard：start=209.9 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 standard-station-1080p-dpr125-r0-t3-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - standard-station-1080p-dpr125-r0-t3-1-dashboard / dashboard：start=457.7 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| standard-station-1080p-dpr125-r0-t3-1-dashboard | dashboard | 457.0 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t3-2-track | track | 483.3 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t3-3-dock | dock | 483.0 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |

### standard-station-1080p-dpr125-t6-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 standard-station-1080p-dpr125-r0-t6-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - standard-station-1080p-dpr125-r0-t6-1-dashboard / dashboard：start=215.0 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 standard-station-1080p-dpr125-r0-t6-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - standard-station-1080p-dpr125-r0-t6-1-dashboard / dashboard：start=490.4 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| standard-station-1080p-dpr125-r0-t6-1-dashboard | dashboard | 489.6 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t6-2-track | track | 486.7 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t6-3-dock | dock | 486.6 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t6-4-dashboard | dashboard | 489.8 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t6-5-track | track | 485.9 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| standard-station-1080p-dpr125-r0-t6-6-dock | dock | 484.7 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |

### hidpi-dispatch-1440p-dpr15-t1-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 hidpi-dispatch-1440p-dpr15-r0-t1-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - hidpi-dispatch-1440p-dpr15-r0-t1-1-dashboard / dashboard：start=104.6 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 hidpi-dispatch-1440p-dpr15-r0-t1-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - hidpi-dispatch-1440p-dpr15-r0-t1-1-dashboard / dashboard：start=214.7 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| hidpi-dispatch-1440p-dpr15-r0-t1-1-dashboard | dashboard | 214.0 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |

### hidpi-dispatch-1440p-dpr15-t3-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 hidpi-dispatch-1440p-dpr15-r0-t3-1-dashboard，下载 113.7 KB，重复请求比例 0.00%。
  - hidpi-dispatch-1440p-dpr15-r0-t3-1-dashboard / dashboard：start=109.5 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 hidpi-dispatch-1440p-dpr15-r0-t3-1-dashboard，下载 2.8 KB，重复请求比例 0.00%。
  - hidpi-dispatch-1440p-dpr15-r0-t3-1-dashboard / dashboard：start=229.2 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| hidpi-dispatch-1440p-dpr15-r0-t3-1-dashboard | dashboard | 228.5 | ✅ | 13/6 | 160.4 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t3-2-track | track | 226.9 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t3-3-dock | dock | 226.6 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |

### hidpi-dispatch-1440p-dpr15-t6-r0

- `shared-batch-core` `/data/batches.core.json`：请求 1 次，来源标签 hidpi-dispatch-1440p-dpr15-r0-t6-2-track，下载 113.7 KB，重复请求比例 0.00%。
  - hidpi-dispatch-1440p-dpr15-r0-t6-2-track / track：start=121.8 ms，bytes=116387
- `shared-chart-resource` `/assets/dispatch-chart-DiIL2uqs.js`：请求 1 次，来源标签 hidpi-dispatch-1440p-dpr15-r0-t6-2-track，下载 2.8 KB，重复请求比例 0.00%。
  - hidpi-dispatch-1440p-dpr15-r0-t6-2-track / track：start=294.0 ms，bytes=2860

| 标签 | 角色 | 可读 ms | 内容一致 | 条目/月台 | 首屏字节 | 交互后字节 | 错误 |
| --- | --- | ---: | --- | ---: | ---: | ---: | --- |
| hidpi-dispatch-1440p-dpr15-r0-t6-1-dashboard | dashboard | 292.7 | ✅ | 13/6 | 43.9 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t6-2-track | track | 285.7 | ✅ | 13/6 | 159.8 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t6-3-dock | dock | 287.8 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t6-4-dashboard | dashboard | 287.3 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t6-5-track | track | 288.8 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |
| hidpi-dispatch-1440p-dpr15-r0-t6-6-dock | dock | 285.0 | ✅ | 13/6 | 43.3 KB | 13.0 KB | 0 |

## 证据文件

- `artifacts/acceptance/results.json`：完整机器可读结果
- `artifacts/acceptance/network-ledger.jsonl`：浏览器网络请求与资源角色记录
- `artifacts/acceptance/tab-observations.jsonl`：按标签页的可读时刻、Resource Timing 字节与交互样本
- `artifacts/acceptance/interactions.jsonl`：边缘到可见更新样本
- `artifacts/acceptance/memory-rounds.jsonl`：六轮开闭环内存峰值
- `artifacts/acceptance/server-access.jsonl`：实际托管来源访问日志
- `artifacts/acceptance/build-attestation.json`：构建产物哈希与托管响应头核对
- `artifacts/acceptance/screenshots/`：真实 Chromium 截图
