# 海报画布性能预算与会话一致性裁定工程

本工程从零实现本地静态托管的海报编辑页，并用真实 Chromium/Playwright 在同一次 `npm run verify` 中裁定首屏可辨、交互预算、后备缓冲、共享会话一致性、三倍语料和内存趋势。原题面归档于 `docs/TASK_PROMPT.md`。

题面未随工作区提供独立语料、序列和数值阈值，因此 `policy/evaluation-policy.json` 与 `policy/usage-sequence.json` 显式冻结输入和口径；生成器产出 80 个基准片段、240 个三倍片段（精确 3 倍），序列含 8 组拖拽、8 次缩放、2 次 DPR 切换和 1 次图层置顶。

## 最近验收结果

构建 ID `7d2063b926bf6efe`，`node scripts/acceptance.mjs` 独立复核结果为 **10/10 通过**：

- 两档视口（`1024×768`、`1440×900`）× 两档 DPR（1、2）基准首屏：238.6–335.8 ms，80/80 片段可见，阈值 2500 ms。
- 三倍语料首屏：322.0–355.7 ms，240/240 可见；同档倍率 1.059–1.393，中位 1.192，上限 1.4。
- 连续序列每档 81 个交互样本：p95 13.7–16.2 ms、最大 16.7 ms、`>150 ms` 为 0；阈值 p95≤150 ms、max≤600 ms、卡顿率≤5%。
- 主画布最大后备缓冲 `2036×1157`，对 CSS 视口像素比 1.817633、对舞台区域比 1.99984，均不超过 2。
- 100% 缩放可见文字/线宽清晰度判定全部通过；共享会话 80+240 行逐项对照零不一致。
- 三倍 8 轮缩放/拖拽进程树 RSS 峰值 1236.35 MiB（策略上限 1536 MiB），轮次增长 5.63 MiB、斜率 0.219 MiB/轮。
- 记录条数：缓冲 153/220、绘制 1125/2200、对照 320/512、请求 94/2000。

入口报告：`artifacts/acceptance.md`、`artifacts/ACCEPTANCE_REPORT.md`、`artifacts/browser-audit.md`、`artifacts/performance-report.md`；机器结论见 `artifacts/acceptance.json`。

## 复现

```bash
npm install
npm run verify
```

`verify` 依次运行 `tsc --noEmit`、语料生成、`tsc` 构建、真实 Chromium 审计和独立验收。分步命令：

```bash
npm run generate
npm run typecheck
npm run build
npm run serve
npm run audit
npm run acceptance
```

审计启动 `http://127.0.0.1:4173/` 并在结束后关闭服务。审计后可打开：

- `http://127.0.0.1:4173/?scale=base`
- `http://127.0.0.1:4173/?scale=triple`
- `http://127.0.0.1:4173/?share=session-base`
- `http://127.0.0.1:4173/?share=session-triple`

运行时只引用 `dist` 内本地资源；审计记录的外部 HTTP(S) 请求、页面错误均为 0。

## 实现要点

- `src/web/main.ts`：Canvas 2D 渲染器、相机变换、指针命中/拖拽、工具栏缩放/图层操作、固定片段层缓存、清晰度分析、像素指纹和 `window.__posterLab` 观测 API。
- 像素策略：DPR 1 使用 1.25 倍后备缩放，DPR 2 使用 `sqrt(2)`，再按 `canvasPixels <= 2 × stageCssPixels` 收缩；缩放不无限扩大主缓冲。
- 层缓存按 `backingScale × cameraZoom` 复用同一 canvas，缩放/DPR 变化时重绘，拖拽帧只合成；避免每轮新增画布导致内存累积。
- SVG 由生成器输出合法 XML data URL，104 个 SVG 全部通过 XML 解析；本地打包 Noto Sans/Serif SC 字体。
- `scripts/audit.mjs`：Playwright 驱动本机 Chromium，执行真实鼠标拖拽、按钮缩放和持久 CDP DPR 切换；覆盖 8 个矩阵会话、两个共享 BrowserContext 对照和三倍内存轮次。
- 共享文档由编辑会话导出到 `dist/share/session-<tier>.json`，第二个全新上下文加载同一构建；逐片段比较顺序、位置、屏幕矩形、样式、清晰度和像素哈希。
- `scripts/serve.mjs`：零依赖静态服务器，记录请求 JSONL；`scripts/build.mjs` 生成源码/产物 SHA-256 与构建 ID；`scripts/acceptance.mjs` 重算分位、预算、一致性、内存和记录上限。

## 目录与证据

- `policy/evaluation-policy.json`：阈值、视口、DPR、语料档位、记录上限和渲染预算。
- `policy/usage-sequence.json`：确定性使用序列。
- `scripts/generate-corpus.mjs`：语料、SVG 和序列期望终态。
- `corpus/`：生成语料与期望编辑结果；`dist/`：当前构建和托管产物。
- `artifacts/poster-buffer-ledger.jsonl`：每次缩放/DPR 切换的缓冲宽高、像素总量和可见区域账目。
- `artifacts/poster-draw-records.jsonl`、`poster-draw-summary.json`：输入延迟、单次绘制分位、超阈记录和文字/SVG/合成归因。
- `artifacts/poster-session-comparison.jsonl`、`poster-session-summary.json`：编辑/共享逐项对照。
- `artifacts/poster-matrix.json`、`poster-memory.json`、`browser-audit.json`：浏览器矩阵、错误、RSS 趋势。
- `artifacts/build-correspondence.json`、`server-requests.jsonl`、`dist/build-manifest.json`：构建产物、哈希、托管请求和浏览器对应关系。
- `artifacts/screenshots/`：各档位首屏/终态、共享对照和内存轮次截图；探针图在 `artifacts/probes/`。
- `runtime/chromium-libs/`：本机 Chromium 所需 NSS/NSPR 库，审计自动注入 `LD_LIBRARY_PATH`。

## 环境

验证环境为 WSL Ubuntu 26.04、Node.js 20.19.5、TypeScript 5.9.3、Playwright 1.65.2、Chromium `159.0.8154.6`（`/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`）。审计会按 `CHROMIUM_PATH`、策略候选路径和 Playwright 缓存目录查找浏览器。无需外部账号、在线站点或付费资源；仅 `npm install` 访问 npm registry。
