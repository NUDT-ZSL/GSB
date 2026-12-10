# 步道巡查地图页双导出交付结论

- 工程目录：[`trail-patrol/`](trail-patrol/README.md)
- 正式验收报告：[`artifacts/trail/ACCEPTANCE_REPORT.md`](artifacts/trail/ACCEPTANCE_REPORT.md:1)
- 逐条资源账目：[`artifacts/trail/RESOURCE_ACCOUNT.md`](artifacts/trail/RESOURCE_ACCOUNT.md:1)
- 机器可读结果：[`artifacts/trail/acceptance-report.json`](artifacts/trail/acceptance-report.json)
- 浏览器原始记录：[`artifacts/trail/browser-results.json`](artifacts/trail/browser-results.json)、[`artifacts/trail/resource-ledger.jsonl`](artifacts/trail/resource-ledger.jsonl)、[`artifacts/trail/interaction-samples.jsonl`](artifacts/trail/interaction-samples.jsonl)

## 选型裁定

- `trail-patrol/dist-lite/`（精简导出，Build `TRAIL-LITE-S1-7a1328cba0e6`）安装到低配手持终端（390×844、DPR2、触摸）。
- `trail-patrol/dist-full/`（完整导出，Build `TRAIL-FULL-S1-7a1328cba0e6`）安装到高配巡检平板（1280×800）。
- 两套构建功能面均为 0 缺失；精简版不裁剪轨迹、标注、照片或气候能力，只采用紧凑首屏数据、按需面板分包，并移除完整版专用地形图层。

## 最终同轮观测摘要

真实 Chromium `159.0.8154.6`，CDP 档位 `187500 B/s`（1.5 Mbps）、RTT `150 ms`，每场景冷缓存独立浏览器。

| 构建 | 视口 | 首屏字节 | 可交互 | 帧 P95 | 最长停顿 | CLS 首/二次 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| lite | high | 198.44 KiB ≤260 | 1545.6 ms ≤2000 | 13.7 ms ≤50 | 25.1 ms ≤200 | 0 / 0 |
| lite | low | 198.44 KiB ≤260 | 1500.1 ms ≤2000 | 12.2 ms ≤50 | 20.1 ms ≤200 | 0 / 0 |
| full | high | 332.78 KiB ≤900 | 1517.8 ms ≤4000 | 17.2 ms ≤90 | 25.2 ms ≤350 | 0 / 0 |
| full | low | 332.78 KiB ≤900 | 1772.8 ms ≤4000 | 14.9 ms ≤90 | 46.2 ms ≤350 | 0 / 0 |

三倍规模（1800 点 / 750 照片 / 270 气候 / 120 标注）下：

- lite 首屏字节增幅 `25.31%`（限 40%）；P95 增幅高 `18.25%`、低 `41.80%`（限 50%）。
- full 首屏字节增幅 `15.09%`（限 30%）；P95 增幅高 `1.16%`、低 `-9.40%`（限 50%）。
- 8 个场景（2 条件 × 2 视口 × 基准/三倍）全部通过，必需功能缺失为 0；首屏气候分面与照片灯箱越界条目为 0。

## 复现

```bash
cd /home/liang/feedback/uid42a8691e-default-1271/trail-patrol
npm install --ignore-scripts
npm run verify
# 或分步：npm run generate && npm run typecheck && npm run build:all && npm run audit && npm run report
npm run serve
# http://127.0.0.1:43117/lite/ 与 http://127.0.0.1:43117/full/
```
