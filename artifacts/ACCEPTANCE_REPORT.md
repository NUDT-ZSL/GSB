# 海报画布联合验收报告

- UID: `42a8691e-default-1250`
- 构建 ID: `7d2063b926bf6efe`
- 生成时间: 2026-12-09T21:48:08.456Z
- 总体结论: **全部通过**

## 要求裁定

| 编号 | 要求 | 结论 | 关键证据 |
| --- | --- | --- | --- |
| R9 | 要求9 构建产物与真实 Chromium 观测对应 | 通过 | artifacts/build-correspondence.json<br>artifacts/server-requests.jsonl<br>dist/build-manifest.json |
| R1 | 要求1 两档 DPR/视口首屏完整可辨且≤2.5s | 通过 | artifacts/poster-matrix.json<br>artifacts/screenshots/ |
| R2 | 要求2 连续拖拽缩放延迟与卡顿率 | 通过 | artifacts/poster-draw-records.jsonl<br>artifacts/poster-matrix.json |
| R7 | 要求7 绘制分位、最大值、超阈与三类开销归因 | 通过 | artifacts/poster-draw-records.jsonl<br>artifacts/poster-draw-summary.json |
| R3 | 要求3 后备缓冲像素上限与 100% 清晰度 | 通过 | artifacts/poster-buffer-ledger.jsonl<br>artifacts/poster-ledger-summary.json<br>artifacts/poster-matrix.json |
| R4 | 要求4 共享链接第二会话逐项一致 | 通过 | artifacts/poster-session-comparison.jsonl<br>artifacts/poster-session-summary.json<br>dist/share/ |
| R5 | 要求5 三倍语料首屏、延迟与内存趋势 | 通过 | artifacts/poster-matrix.json<br>artifacts/poster-memory.json<br>artifacts/poster-draw-summary.json |
| R6 | 要求6 缩放/DPR 缓冲账目可回看且受条数约束 | 通过 | artifacts/poster-buffer-ledger.jsonl<br>artifacts/poster-ledger-summary.json |
| R8 | 要求8 编辑/共享逐项对照记录受上限约束 | 通过 | artifacts/poster-session-comparison.jsonl<br>artifacts/poster-session-summary.json |
| CAPS | 记录总量上限 | 通过 | policy/evaluation-policy.json |

## 真实 Chromium 矩阵

| 档位 | 首屏 ms | 可见片段 | p95 ms | max ms | 超阈/样本 | 缓冲 | /视口像素 | 100%清晰 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| base-tablet-dpr1 | 259 | 80/80 | 13.7 | 15.9 | 0/81 | 1280×858 | 1.396484 | 通过 |
| base-tablet-dpr2 | 238.6 | 80/80 | 16.1 | 16.6 | 0/81 | 1448×970 | 1.78599 | 通过 |
| base-desktop-dpr1 | 282.5 | 80/80 | 16 | 16.7 | 0/81 | 1800×1023 | 1.420833 | 通过 |
| base-desktop-dpr2 | 335.8 | 80/80 | 16 | 16.4 | 0/81 | 2036×1157 | 1.817633 | 通过 |
| triple-tablet-dpr1 | 322 | 240/240 | 13.7 | 16.4 | 0/81 | 1280×858 | 1.396484 | 通过 |
| triple-tablet-dpr2 | 332.3 | 240/240 | 13.766 | 15.2 | 0/81 | 1448×970 | 1.78599 | 通过 |
| triple-desktop-dpr1 | 336.6 | 240/240 | 16.2 | 16.6 | 0/81 | 1800×1023 | 1.420833 | 通过 |
| triple-desktop-dpr2 | 355.7 | 240/240 | 14.9 | 16.1 | 0/81 | 2036×1157 | 1.817633 | 通过 |

首屏阈值 2500 ms；交互 p95 阈值 150 ms（三倍语料 200 ms）；单样本最大阈值 600 ms；超 150 ms 卡顿比例上限 5%；后备缓冲像素/视口 CSS 像素上限 2。

## 绘制开销归因

| 开销 | 样本帧 | p50 ms | p95 ms | max ms | 累计 ms |
| --- | --- | --- | --- | --- | --- |
| 文字块重排 | 1107 | 0 | 7.9 | 30.6 | 1228.3 |
| SVG 重绘 | 1107 | 0 | 3.8 | 13.2 | 541.2 |
| 画布合成 | 1107 | 0.5 | 15 | 29.3 | 2213.2 |
| 单帧总耗时 | 1107 | 0.6 | 23.4 | 70.8 | 3982.7 |

超阈延迟记录数: **0**。明细见 `artifacts/poster-draw-records.jsonl`，汇总见 `artifacts/poster-draw-summary.json`。

## 共享会话对照

| 语料 | 序列终态 | 对照行 | 不一致 | 相机/缓冲/视口 | 裁定 |
| --- | --- | --- | --- | --- | --- |
| base | 一致 | 80 | 0 | true/true/true | 零差异 |
| triple | 一致 | 240 | 0 | true/true/true | 零差异 |

逐项 320 行见 `artifacts/poster-session-comparison.jsonl`；每条覆盖图层顺序、z/orderIndex、位置、屏幕矩形、样式、清晰度指标与 32×32 像素指纹。

## 三倍规模与内存

- 中位首屏倍率: `1.192`（上限 1.4）
- 浏览器进程树峰值 RSS: `1236.35 MiB`（上限 1536 MiB）
- 三倍连续 8 轮 RSS 增长: `5.63 MiB`，斜率 `0.219 MiB/轮`
- 矩阵浏览器峰值: `1236.35 MiB`；共享/内存浏览器峰值: `1236.21 MiB`

## 记录账目上限

| 记录 | 实际条数 | 上限 | 状态 |
| --- | --- | --- | --- |
| bufferAccounts | 153 | 220 | 约束内 |
| drawRecords | 1125 | 2200 | 约束内 |
| sessionComparisonRows | 320 | 512 | 约束内 |
| serverRequestEvents | 94 | 2000 | 约束内 |

## 复现方式

```bash
npm install
npm run verify
```

`npm run verify` 依次执行 TypeScript 严格检查、确定性语料生成、tsc 构建、本地静态服务 + Playwright/Chromium 矩阵审计和独立验收。所有资源均在本地，不依赖外部账号或在线站点。

## 证据文件

- `artifacts/acceptance.json` / `artifacts/acceptance.md`: 机器与人类可读最终裁定。
- `artifacts/poster-matrix.json`: 8 个真实 Chromium 档位会话、首屏、延迟、缓冲和错误记录。
- `artifacts/poster-buffer-ledger.jsonl` / `poster-ledger-summary.json`: 每次缩放与 DPR 切换账目。
- `artifacts/poster-draw-records.jsonl` / `poster-draw-summary.json`: 单次绘制、分位、超阈与三类开销。
- `artifacts/poster-session-comparison.jsonl` / `poster-session-summary.json`: 编辑与共享会话逐项对照。
- `artifacts/poster-memory.json`: RSS 峰值与连续轮次趋势。
- `artifacts/build-correspondence.json` / `server-requests.jsonl` / `dist/build-manifest.json`: 构建产物、哈希、托管请求与浏览器对应关系。
- `artifacts/screenshots/`: 各档位首屏/终态及共享会话截图。
