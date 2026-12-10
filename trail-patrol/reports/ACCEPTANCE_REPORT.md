# 步道巡查地图页双导出验收与选型报告

- 生成时间：2026-12-10T03:04:12.530Z
- 工程目录：`/home/liang/feedback/uid42a8691e-default-1271/trail-patrol`
- 观测浏览器：159.0.8154.6（真实 Chromium，可执行文件 `/home/liang/.feedback/runtime-home/8b239732c913d82edea04be3c5347b9c26ca4c011ad01f34f2d0cd42a78465b1/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`）
- 网络档位：CDP `Network.emulateNetworkConditions`，1.5 Mbps = 187500 B/s、RTT 150 ms；每场景独立浏览器与冷缓存上下文。
- 验收总判定：✅ 全部通过（8/8 浏览器场景通过；4/4 个“条件×视口”三倍增幅组合通过；越界首屏条目 0；构建对应核验 全部通过）。

## 选型裁定

**裁定：`dist-lite`（精简导出）安装到低配手持终端；`dist-full`（完整导出）安装到高配巡检平板。**

- 精简版保留全部巡护必需能力，但首屏只有文档、核心入口、React 运行时与样式共 4 个请求，不含完整版 137,566 bytes 的地形图层；在低配 390×844、DPR2、触屏视口下首屏 198.44 KiB、可交互 1500.1 ms、帧 P95 12.2 ms、最长 20.1 ms、CLS 0/0。
- 完整版在高配 1280×800 视口下首屏 332.78 KiB、可交互 1517.8 ms、帧 P95 17.2 ms、最长 25.2 ms、CLS 0/0；其额外高细节地形层与大屏视野匹配，适合高配平板。
- 两套构建在高配与低配视口下均满足各自阈值，功能缺失均为 0；分配依据是低配设备的网络/CPU/内存余量和精简版更小的首屏与尾延迟，而不是裁剪巡护能力。
- 三倍数据后，低配精简 P95 增幅 41.80%、首屏字节增幅 25.31%；高配完整 P95 增幅 1.16%、首屏字节增幅 15.09%，均满足第 6 条。

| 终端视口 | 构建 | 首屏字节（限制） | 可交互（限制） | 帧 P95（限制） | 最长停顿（限制） | 超 50/90 ms 样本占比 | CLS 首次/二次 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 高配巡检平板视口 `1280×800` DPR1 | 精简导出 `dist-lite` | 198.44 KiB（≤260） | 1545.6 ms（≤2000） | 13.7 ms（≤50） | 25.1 ms（≤200） | 0.00% | 0.0000/0.0000（≤0.10） | 达标 |
| 低配手持终端视口 `390×844` DPR2 | 精简导出 `dist-lite` | 198.44 KiB（≤260） | 1500.1 ms（≤2000） | 12.2 ms（≤50） | 20.1 ms（≤200） | 0.00% | 0.0000/0.0000（≤0.10） | 达标 |
| 高配巡检平板视口 `1280×800` DPR1 | 完整导出 `dist-full` | 332.78 KiB（≤900） | 1517.8 ms（≤4000） | 17.2 ms（≤90） | 25.2 ms（≤350） | 0.00% | 0.0000/0.0000（≤0.10） | 达标 |
| 低配手持终端视口 `390×844` DPR2 | 完整导出 `dist-full` | 332.78 KiB（≤900） | 1772.8 ms（≤4000） | 14.9 ms（≤90） | 46.2 ms（≤350） | 0.00% | 0.0000/0.0000（≤0.10） | 达标 |

## 观测对象与当前工程对应

本次被浏览器访问的四份产物均由当前 `trail-patrol` 工程的 `scripts/build-all.mjs` 调用同一 Vite + React + TypeScript 源码构建；构建矩阵写入 `artifacts/trail/build-matrix.json`。审计脚本启动 `scripts/serve.mjs`，以同源本地静态服务托管 `dist-lite`、`dist-full` 及三倍规模变体。

| 构建键 | 条件 | 规模 | 托管前缀 | Build ID | 源码指纹 | 产物指纹 | 文件数 | 产物总字节 |
| --- | --- | ---: | --- | --- | --- | --- | ---: | ---: |
| lite | lite | ×1 | `/lite/` | `TRAIL-LITE-S1-7a1328cba0e6` | `7a1328cba0e6` | `bf479be83b5d` | 511 | 1159355 |
| full | full | ×1 | `/full/` | `TRAIL-FULL-S1-7a1328cba0e6` | `7a1328cba0e6` | `3da3be832af4` | 512 | 1296951 |
| lite-3x | lite | ×3 | `/lite-3x/` | `TRAIL-LITE-S3-bbf48fd54f46` | `bbf48fd54f46` | `0db3853707d5` | 1511 | 3099376 |
| full-3x | full | ×3 | `/full-3x/` | `TRAIL-FULL-S3-bbf48fd54f46` | `bbf48fd54f46` | `b86b54d0aea6` | 1512 | 3236972 |

浏览器文档响应头 `X-Build-Id`、`X-Export-Condition`、`X-Data-Scale` 与页面页脚 `[data-testid="build-badge"]` 的 `data-build-id` 全部等于上表 Build ID；二次导航后页脚 Build ID 仍一致。每个场景的 `firstScreen.provenancePass=true`，因此可确认浏览器访问产物确由当前工程构建。

## 同轮浏览器指标矩阵

下表为同一轮 Playwright + 真实 Chromium 观测；交互样本来自连续 Shift 拖动缩放、连续拖动平移、打开设施照片路段筛选、展开首图并连续切换 12 张照片的真实输入会话。统计在页面内记录输入事件时间与下一帧绘制完成时间，原始样本见 `interaction-samples.jsonl`。

| 场景 | 条件 | 规模 | 视口宽 | 视口高 | 首屏 KiB/限制 | 可交互 ms/限制 | P95 ms/限制 | 最长 ms/限制 | 超阈样本占比 | CLS 首次/二次 | 必需缺失 | 判定 |
| --- | --- | ---: | ---: | ---: | --- | --- | --- | --- | --- | --- | ---: | --- |
| lite-high-tablet | 精简 | ×1 | 1280 | 800 | 198.44/260 | 1545.6/2000 | 13.7/50 | 25.1/200 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| lite-low-handheld | 精简 | ×1 | 390 | 844 | 198.44/260 | 1500.1/2000 | 12.2/50 | 20.1/200 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| full-high-tablet | 完整 | ×1 | 1280 | 800 | 332.78/900 | 1517.8/4000 | 17.2/90 | 25.2/350 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| full-low-handheld | 完整 | ×1 | 390 | 844 | 332.78/900 | 1772.8/4000 | 14.9/90 | 46.2/350 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| lite-3x-high-tablet | 精简 | ×3 | 1280 | 800 | 248.65/260 | 1860.0/2000 | 16.2/50 | 34.9/200 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| lite-3x-low-handheld | 精简 | ×3 | 390 | 844 | 248.65/260 | 1825.6/2000 | 17.3/50 | 23.3/200 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| full-3x-high-tablet | 完整 | ×3 | 1280 | 800 | 382.99/900 | 2008.7/4000 | 17.4/90 | 33.8/350 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |
| full-3x-low-handheld | 完整 | ×3 | 390 | 844 | 382.99/900 | 1775.4/4000 | 13.5/90 | 17.3/350 | 0.00%（0/141） | 0.0000/0.0000 | 0 | ✅ |

超阈样本按对应导出条件的单帧阈值（精简 50 ms、完整 90 ms）逐条统计：

- 全部场景均无超过对应 P95 单帧阈值的样本。

所有场景首次导航与二次访问的 Layout Shift 事件数均为 0，累计 CLS 均为 0。

## 三倍规模稳定性

数据生成器将轨迹点、设施照片、标注同比例扩至三倍（600→1800、250→750、40→120；气候 90→270），未隐藏照片或削减轨迹点；画布每帧仍绘制全部轨迹点，页面状态 `renderedPoints` 在浏览器中分别等于 1800。

| 导出条件 | 终端视口 | 首屏字节增幅（限制） | P95 增幅（限制） | 三倍功能缺失 | 判定 |
| --- | --- | --- | --- | ---: | --- |
| lite | high-tablet | 25.31%（≤40%） | 18.25%（≤50.00%） | 0 | ✅ |
| full | high-tablet | 15.09%（≤30%） | 1.16%（≤50.00%） | 0 | ✅ |
| lite | low-handheld | 25.31%（≤40%） | 41.80%（≤50.00%） | 0 | ✅ |
| full | low-handheld | 15.09%（≤30%） | -9.40%（≤50.00%） | 0 | ✅ |

## 预算与资源账目

首屏资源逐条账目（字节、角色、是否属于首个可见轨迹视图）见 `artifacts/trail/RESOURCE_ACCOUNT.md` 与机器可读 `artifacts/trail/resource-account.json`；原始浏览器请求逐条记录见 `artifacts/trail/resource-ledger.jsonl`。

首屏归属结论：

- 精简导出首屏仅含 HTML、核心 JS、React Runtime、CSS；`lite` 与 `lite-3x` 请求数均为 4，字节分别为 198.44 KiB 与 248.65 KiB。
- 完整导出首屏额外请求与首个轨迹视图直接相关的 `map/terrain-full.svg`（137,566 bytes）；`full` 与 `full-3x` 请求数均为 5，字节分别为 332.78 KiB 与 382.99 KiB。
- 气候分面 JS/数据（`ClimatePanel`、`climate-data`）和设施照片目录、缩略图、灯箱大图均在用户点击入口后才动态加载；首屏 forbidden 条目数在全部 8 个场景均为 0。
- 精简构建产物目录中不包含 `map/terrain-full.svg`，其 Service Worker 预缓存清单也不含地形层；完整构建才包含并请求该地图层。

## 功能面对照账目

| 观测场景 | 轨迹显示 | 标注创建/编辑 | 设施照片查看 | 气候分面 | 断网可读 | 位置保持 | 必需缺失数 |
| --- | --- | --- | --- | --- | --- | --- | ---: |
| lite-high-tablet | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| lite-low-handheld | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| full-high-tablet | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| full-low-handheld | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| lite-3x-high-tablet | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| lite-3x-low-handheld | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| full-3x-high-tablet | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |
| full-3x-low-handheld | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 0 |

关键操作证据：

- 轨迹：所有场景 `renderedPoints` 等于当前规模 600/1800；Shift+拖动缩放、拖动平移和滚轮缩放均改变视图变换；切换气候分面再关闭后，地图 `scale/offsetX/offsetY` 与 canvas 布局盒完全不变。
- 标注：每个场景实际新建标题含 `验收新增标注-<scenario>-...` 的标注并保存；编辑首条种子标注为 `护栏紧固复查-已复核`；`localStorage` 键 `trail-patrol-annotations:<condition>:scale-<scale>` 包含写入内容。
- 照片：选择“西岭段”后浏览器计数为基准 42 / 250 条记录、三倍 125 / 750 条记录；虚拟列表只挂载可见缩略图；点击首张并连续切换 12 张灯箱照片，`lightbox-image` 均完成解码（`complete && naturalWidth>0`）。
- 气候：打开后渲染 6 个 `climate-facet`，基准显示 90 条、三倍显示 270 条；降雨/气温切换实际重绘 SVG。
- 离线：完成在线操作后启用 Service Worker；通过 `context.setOffline(true)` 断网，在当前页新建 `离线会话标注-...`，随后离线重载页面仍进入 ready、渲染全部轨迹点，并能在标注面板读到在线新建与离线新建的标注。

## 有限权衡与越界说明

题目允许的放宽组合（完整字节上浮至 1050 KiB 换 TTI≤3.5 s、TTI 放宽至 4.5 s 换字节≤800 KiB；精简 P95 放宽至 65 ms 换字节≤200 KiB）在本次结果中均**未启用**：两套构建直接满足第 2、3、4 条原始严格界限，因此不需要使用任何权衡额度。

越界条目说明：

- 首屏气候分面图/数据资源越界：0 条。
- 首屏设施照片灯箱大图资源越界：0 条；照片缩略图与目录也不在首屏请求中。
- 必需功能缺失：基准与三倍、高配与低配共 8 个场景均为 0。
- CLS 超过 0.10：0 次（首次/二次均为 0）。
- 最长停顿突破精简 200 ms / 完整 350 ms：0 次。
- 帧超阈样本比例突破 2%：0 个场景。

## 复现方式

```bash
cd /home/liang/feedback/uid42a8691e-default-1271/trail-patrol
npm install --ignore-scripts
npm run generate
npm run typecheck
npm run build:all
npm run audit
npm run report
```

也可直接运行 `npm run verify` 串联生成、类型检查、四组构建、浏览器矩阵和报告。Chromium 缺少 NSS 库时，脚本会把工程内 `runtime/chromium-libs/usr/lib/x86_64-linux-gnu` 加入 `LD_LIBRARY_PATH`。

## 证据文件

- `artifacts/trail/browser-results.json`：74304 bytes
- `artifacts/trail/scenario-results.jsonl`：46516 bytes
- `artifacts/trail/resource-ledger.jsonl`：97172 bytes
- `artifacts/trail/interaction-samples.jsonl`：249793 bytes
- `artifacts/trail/cls-events.jsonl`：0 bytes
- `artifacts/trail/server-access.jsonl`：68198 bytes
- `artifacts/trail/build-matrix.json`：716751 bytes
- `artifacts/trail/resource-account.json`：133378 bytes
- `artifacts/trail/RESOURCE_ACCOUNT.md`：28072 bytes
- `artifacts/trail/acceptance-report.json`：由本次 `npm run report` 生成
- `artifacts/trail/ACCEPTANCE_REPORT.md`：由本次 `npm run report` 生成
- `artifacts/trail/server.log`：432 bytes
- `artifacts/trail/screenshots/`：每个场景的首屏、气候面板和离线状态截图。
- `trail-patrol/README.md`：工程结构与运行说明。

