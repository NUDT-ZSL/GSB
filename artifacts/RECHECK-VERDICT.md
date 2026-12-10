# 盲文版面预览 · 独立重跑实测裁定

生成时间：2026-12-10T05:33:51.830Z

## 裁定：✅ 当前 recheck 构建可交付审校使用

本次 recheck 当前构建在同一构建、同一批复核数据上满足 R1–R8 量化闸门，可交付审校使用。

## 构建与数据对应

- 当前构建：`gsb-recheck-current-20261210050608-9f7ec634`（profile=current）
- 源码基线：`00dda12a7061cdc14f32e9ccd7bb23182f245258`；工作区指纹：`a8ed77a78b5f4f73115c46643d8f8339167be2c628d0f126`
- 数据修订：`GSB-BRAILLE-BATCH-20261210-r1-RECHECK`；数据指纹：`9f7ec634fae23cee0568a3c454052400f9d0f1c5a34cf0f4ec0bfe7357bb09ef`
- Chromium：159.0.8154.6；Playwright Core：1.65.2；Node：v20.19.5
- 服务地址：http://127.0.0.1:46120（静态根 `recheck/dist`，由本地 HTTP 服务托管）
- 遗留对照：`gsb-recheck-legacy-20261210050614-9f7ec634` @ http://127.0.0.1:46121（`recheck/dist-legacy`）

| 规模 | 页数 | 点阵行 | 批次字节 | SHA-256 |
| --- | ---: | ---: | ---: | --- |
| 空版面（empty） | 1 | 0 | 403 | `608abe859109cf27…` |
| 单页（single） | 1 | 20 | 17562 | `3742c8c721df7ec5…` |
| 约600页（p600） | 600 | 14400 | 12354006 | `63eb974bc7cd4841…` |
| 约3倍扩展(1800页)（scale3） | 1800 | 43200 | 37505126 | `2f229b5d6489efd8…` |

## 首屏矩阵（当前构建）

| 档位 | 规模 | n | p95 ms | max ms | 可见行 | 实际最大 B | 预算 B | 失败 | 裁定 |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| desktop-fast/empty | 21 | 352 | 458 | 0/0 | 37301 | 65906 | 0 | ✅ |
| desktop-fast/single | 21 | 298.8 | 299.6 | 18/10 | 54460 | 83065 | 0 | ✅ |
| desktop-fast/p600 | 21 | 335.3 | 587.7 | 18/12 | 104863 | 12419509 | 0 | ✅ |
| desktop-fast/scale3 | 21 | 266.2 | 268.2 | 18/12 | 204320 | 37570629 | 0 | ✅ |
| narrow-throttled/empty | 21 | 1184 | 1184.8 | 0/0 | 37301 | 65906 | 0 | ✅ |
| narrow-throttled/single | 21 | 1371 | 1419.6 | 18/10 | 54460 | 83065 | 0 | ✅ |
| narrow-throttled/p600 | 21 | 1472.6 | 1637.3 | 18/12 | 104863 | 12419509 | 0 | ✅ |
| narrow-throttled/scale3 | 21 | 1383.9 | 1390.2 | 18/12 | 204320 | 37570629 | 0 | ✅ |

## 无障碍树与操作归因

- 当前核心操作：n=244，AX 反射 p95=125ms，max=183.8ms，>400ms=0（0.00%）。
- AX 工作量占比：0.739%（限值 35%）。
- 控件逐项一致性：不一致 0 项；行逐行一致失败 0 组。
- 切换版面页：n=80，p95=137.3ms，max=183.8ms，>180=1，>400=0。
- 修改行距：n=84，p95=81.6ms，max=123.5ms，>180=0，>400=0。
- 修改缩进：n=80，p95=60.4ms，max=136.1ms，>180=0，>400=0。

## 3 倍规模突发

- desktop-fast：CLS=0（限值0.1）；控件 p95=81.5ms（限值250）；爆发后 DOM 行=24/24，可见=15，截断=false。
- narrow-throttled：CLS=0（限值0.1）；控件 p95=80.2ms（限值250）；爆发后 DOM 行=24/24，可见=15，截断=false。

## 遗留对照与归因

- legacy narrow-throttled/empty：实际 805060B / 预算 65906B（超预算=true）；首屏时刻 8040.6ms（>2200=true）；字体组=764084，贴图组=7160，全量数据组=571。
- legacy narrow-throttled/single：实际 833276B / 预算 83065B（超预算=true）；首屏时刻 8243.5ms（>2200=true）；字体组=764084，贴图组=7160，全量数据组=11628。
- legacy desktop-fast/empty：实际 805060B / 预算 65906B（超预算=true）；首屏时刻 159.6ms（>2200=false）；字体组=764084，贴图组=7160，全量数据组=571。
- legacy 序列：总 n=61，p95=267ms；切换页 p95=296.5ms、max=298.3ms，超180=18；行距 p95=170.5ms；缩进 p95=144.3ms。
- 归因口径：资源归属（实际请求了清单外/非首屏必要的完整字体、全量贴图或 full.json）、布局抖动（整行重建、滚动/阅读行重置、CLS）、无障碍状态刷新滞后（输入后 CDP AX 名称/状态匹配时间超过 180ms，或应用延迟同步 ARIA）。

## 可复核证据

- 机器裁定：`artifacts/recheck/verdict-report.json`
- 逐操作归因：`artifacts/recheck/attribution-records.jsonl`
- 首屏原始记录：`artifacts/recheck/raw/firstpaint-current.jsonl`、`firstpaint-legacy.jsonl`
- 序列原始记录：`artifacts/recheck/raw/sequence-current-*.jsonl`、`sequence-legacy-*.jsonl`
- AX 快照：`artifacts/recheck/snapshots/ax-current-*-final.json` 与 `.txt`
- 截图：`artifacts/recheck/screenshots/`
- 资源台账：`artifacts/recheck/resource-ledger.json`
- 最终复跑命令：`cd recheck && npm run build && MATRIX=key FP_REPS=21 SEQ_RUNS=2 RUN_LEGACY=1 node scripts/acceptance.mjs`
- 快速冒烟：`cd recheck && ACCEPT_QUICK=1 MATRIX=key SEQ_RUNS=1 RUN_LEGACY=0 node scripts/acceptance.mjs`

## 闸门明细

- [x] fp-time-desktop-fast/empty：352 — n=21 median=218.3 max=458
- [x] fp-bytes-desktop-fast/empty：37301 — batch=403 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/empty：0/0 — totalRows=0
- [x] fp-failures-desktop-fast/empty：0 — []
- [x] fp-time-desktop-fast/single：298.8 — n=21 median=249.6 max=299.6
- [x] fp-bytes-desktop-fast/single：54460 — batch=17562 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/single：18/10 — totalRows=20
- [x] fp-failures-desktop-fast/single：0 — []
- [x] fp-time-desktop-fast/p600：335.3 — n=21 median=251.3 max=587.7
- [x] fp-bytes-desktop-fast/p600：104863 — batch=12354006 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/p600：18/12 — totalRows=24
- [x] fp-failures-desktop-fast/p600：0 — []
- [x] fp-time-desktop-fast/scale3：266.2 — n=21 median=228.5 max=268.2
- [x] fp-bytes-desktop-fast/scale3：204320 — batch=37505126 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/scale3：18/12 — totalRows=24
- [x] fp-failures-desktop-fast/scale3：0 — []
- [x] fp-time-narrow-throttled/empty：1184 — n=21 median=1163.2 max=1184.8
- [x] fp-bytes-narrow-throttled/empty：37301 — batch=403 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/empty：0/0 — totalRows=0
- [x] fp-failures-narrow-throttled/empty：0 — []
- [x] fp-time-narrow-throttled/single：1371 — n=21 median=1336.1 max=1419.6
- [x] fp-bytes-narrow-throttled/single：54460 — batch=17562 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/single：18/10 — totalRows=20
- [x] fp-failures-narrow-throttled/single：0 — []
- [x] fp-time-narrow-throttled/p600：1472.6 — n=21 median=1370.1 max=1637.3
- [x] fp-bytes-narrow-throttled/p600：104863 — batch=12354006 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/p600：18/12 — totalRows=24
- [x] fp-failures-narrow-throttled/p600：0 — []
- [x] fp-time-narrow-throttled/scale3：1383.9 — n=21 median=1353.9 max=1390.2
- [x] fp-bytes-narrow-throttled/scale3：204320 — batch=37505126 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/scale3：18/12 — totalRows=24
- [x] fp-failures-narrow-throttled/scale3：0 — []
- [x] scale-order-desktop-fast-empty：median 218.3 vs 251.3; p95 352 vs 335.3 — n=21/21
- [x] scale-order-desktop-fast-single：median 249.6 vs 251.3; p95 298.8 vs 335.3 — n=21/21
- [x] scale3-growth-desktop-fast：median 90.9% (228.5ms vs 251.3ms); p95 79.4% (266.2ms vs 335.3ms) — 同一构建、同一数据修订、冷上下文；p95尾部保留共享主机调度证据
- [x] scale-order-narrow-throttled-empty：median 1163.2 vs 1370.1; p95 1184 vs 1472.6 — n=21/21
- [x] scale-order-narrow-throttled-single：median 1336.1 vs 1370.1; p95 1371 vs 1472.6 — n=21/21
- [x] scale3-growth-narrow-throttled：median 98.8% (1353.9ms vs 1370.1ms); p95 94.0% (1383.9ms vs 1472.6ms) — 同一构建、同一数据修订、冷上下文；p95尾部保留共享主机调度证据
- [x] ax-latency-p95-current：125 — n=244 max=183.8
- [x] ax-over400-current：0/244=0.00% — over180=1
- [x] ax-share-current：0.739% (109.6ms/14821.2ms) — axApp=页面同步ARIA属性耗时；axReflect=输入到CDP AX树匹配
- [x] ax-group-page-switch-current：p95=137.3 max=183.8 over180=1 over400=0 — n=80；总体R2 p95=125
- [x] ax-group-page-switch-tail：>180=1/80 — 当前应用ARIA同步为亚毫秒；尾部来自真实CDP轮询/共享主机调度
- [x] ax-group-line-spacing-current：p95=81.6 max=123.5 over180=0 over400=0 — n=84；总体R2 p95=125
- [x] ax-group-line-spacing-tail：>180=0/84 — 当前应用ARIA同步为亚毫秒；尾部来自真实CDP轮询/共享主机调度
- [x] ax-group-indent-current：p95=60.4 max=136.1 over180=0 over400=0 — n=80；总体R2 p95=125
- [x] ax-group-indent-tail：>180=0/80 — 当前应用ARIA同步为亚毫秒；尾部来自真实CDP轮询/共享主机调度
- [x] ax-consistency-current：0 — audits=56 controls/items=1120
- [x] row-consistency-current：0 — desktop-fast/rr1:18/18 match=true；desktop-fast/rr2:18/18 match=true；narrow-throttled/rr1:18/18 match=true；narrow-throttled/rr2:18/18 match=true
- [x] burst-cls-desktop-fast：0 — entries=0
- [x] burst-control-p95-desktop-fast：81.5 — n=46 max=97
- [x] burst-no-truncation-desktop-fast：15/24 DOM=24 — 46次ArrowRight后全页24行仍在DOM
- [x] burst-cls-narrow-throttled：0 — entries=0
- [x] burst-control-p95-narrow-throttled：80.2 — n=46 max=150.9
- [x] burst-no-truncation-narrow-throttled：15/24 DOM=24 — 46次ArrowRight后全页24行仍在DOM
