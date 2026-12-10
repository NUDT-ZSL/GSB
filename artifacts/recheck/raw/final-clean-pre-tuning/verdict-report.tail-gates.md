# 盲文版面预览 · 独立重跑实测裁定

生成时间：2026-12-10T05:25:16.923Z

## 裁定：❌ 不可交付

当前复核构建未通过：scale3-growth-desktop-fast、ax-group-page-switch-current、burst-control-p95-narrow-throttled；AX不一致=0；行一致性失败=0。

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
| desktop-fast/empty | 21 | 135.4 | 343.2 | 0/0 | 37301 | 65906 | 0 | ✅ |
| desktop-fast/single | 21 | 172.4 | 183.1 | 18/10 | 54460 | 83065 | 0 | ✅ |
| desktop-fast/p600 | 21 | 155.5 | 190.3 | 18/12 | 104863 | 12419509 | 0 | ✅ |
| desktop-fast/scale3 | 21 | 226.1 | 238.4 | 18/12 | 204320 | 37570629 | 0 | ✅ |
| narrow-throttled/empty | 21 | 1195.3 | 1254.5 | 0/0 | 37301 | 65906 | 0 | ✅ |
| narrow-throttled/single | 21 | 1548.7 | 1586.7 | 18/10 | 54460 | 83065 | 0 | ✅ |
| narrow-throttled/p600 | 21 | 1596.3 | 1666.2 | 18/12 | 104863 | 12419509 | 0 | ✅ |
| narrow-throttled/scale3 | 21 | 1459.8 | 1747.8 | 18/12 | 204320 | 37570629 | 0 | ✅ |

## 无障碍树与操作归因

- 当前核心操作：n=244，AX 反射 p95=141.9ms，max=344.9ms，>400ms=0（0.00%）。
- AX 工作量占比：0.789%（限值 35%）。
- 控件逐项一致性：不一致 0 项；行逐行一致失败 0 组。
- 切换版面页：n=80，p95=228.8ms，max=344.9ms，>180=8，>400=0。
- 修改行距：n=84，p95=104.4ms，max=123.1ms，>180=0，>400=0。
- 修改缩进：n=80，p95=62.6ms，max=86.7ms，>180=0，>400=0。

## 3 倍规模突发

- desktop-fast：CLS=0（限值0.1）；控件 p95=135.9ms（限值250）；爆发后 DOM 行=24/24，可见=15，截断=false。
- narrow-throttled：CLS=0（限值0.1）；控件 p95=273.2ms（限值250）；爆发后 DOM 行=24/24，可见=0，截断=false。

## 遗留对照与归因

- legacy narrow-throttled/empty：实际 805060B / 预算 65906B（超预算=true）；首屏时刻 8140.5ms（>2200=true）；字体组=764084，贴图组=7160，全量数据组=571。
- legacy narrow-throttled/single：实际 833276B / 预算 83065B（超预算=true）；首屏时刻 13568.7ms（>2200=true）；字体组=764084，贴图组=7160，全量数据组=11628。
- legacy desktop-fast/empty：实际 805060B / 预算 65906B（超预算=true）；首屏时刻 360.8ms（>2200=false）；字体组=764084，贴图组=7160，全量数据组=571。
- legacy 序列：总 n=61，p95=264.1ms；切换页 p95=316.5ms、max=330.4ms，超180=18；行距 p95=133ms；缩进 p95=164.6ms。
- 归因口径：资源归属（实际请求了清单外/非首屏必要的完整字体、全量贴图或 full.json）、布局抖动（整行重建、滚动/阅读行重置、CLS）、无障碍状态刷新滞后（输入后 CDP AX 名称/状态匹配时间超过 180ms，或应用延迟同步 ARIA）。

## 可复核证据

- 机器裁定：`artifacts/recheck/verdict-report.json`
- 逐操作归因：`artifacts/recheck/attribution-records.jsonl`
- 首屏原始记录：`artifacts/recheck/raw/firstpaint-current.jsonl`、`firstpaint-legacy.jsonl`
- 序列原始记录：`artifacts/recheck/raw/sequence-current-*.jsonl`、`sequence-legacy-*.jsonl`
- AX 快照：`artifacts/recheck/snapshots/ax-current-*-final.json` 与 `.txt`
- 截图：`artifacts/recheck/screenshots/`
- 资源台账：`artifacts/recheck/resource-ledger.json`
- 复跑命令：`cd recheck && npm run build && ACCEPT_QUICK=0 node scripts/acceptance.mjs`（快速：`ACCEPT_QUICK=1 node scripts/acceptance.mjs`）

## 闸门明细

- [x] fp-time-desktop-fast/empty：135.4 — n=21 median=100.1 max=343.2
- [x] fp-bytes-desktop-fast/empty：37301 — batch=403 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/empty：0/0 — totalRows=0
- [x] fp-failures-desktop-fast/empty：0 — []
- [x] fp-time-desktop-fast/single：172.4 — n=21 median=133.1 max=183.1
- [x] fp-bytes-desktop-fast/single：54460 — batch=17562 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/single：18/10 — totalRows=20
- [x] fp-failures-desktop-fast/single：0 — []
- [x] fp-time-desktop-fast/p600：155.5 — n=21 median=134.7 max=190.3
- [x] fp-bytes-desktop-fast/p600：104863 — batch=12354006 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/p600：18/12 — totalRows=24
- [x] fp-failures-desktop-fast/p600：0 — []
- [x] fp-time-desktop-fast/scale3：226.1 — n=21 median=154.5 max=238.4
- [x] fp-bytes-desktop-fast/scale3：204320 — batch=37505126 critical=4063 slack=61440
- [x] fp-rows-desktop-fast/scale3：18/12 — totalRows=24
- [x] fp-failures-desktop-fast/scale3：0 — []
- [x] fp-time-narrow-throttled/empty：1195.3 — n=21 median=1182.5 max=1254.5
- [x] fp-bytes-narrow-throttled/empty：37301 — batch=403 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/empty：0/0 — totalRows=0
- [x] fp-failures-narrow-throttled/empty：0 — []
- [x] fp-time-narrow-throttled/single：1548.7 — n=21 median=1385.8 max=1586.7
- [x] fp-bytes-narrow-throttled/single：54460 — batch=17562 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/single：18/10 — totalRows=20
- [x] fp-failures-narrow-throttled/single：0 — []
- [x] fp-time-narrow-throttled/p600：1596.3 — n=21 median=1392.3 max=1666.2
- [x] fp-bytes-narrow-throttled/p600：104863 — batch=12354006 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/p600：18/12 — totalRows=24
- [x] fp-failures-narrow-throttled/p600：0 — []
- [x] fp-time-narrow-throttled/scale3：1459.8 — n=21 median=1387.2 max=1747.8
- [x] fp-bytes-narrow-throttled/scale3：204320 — batch=37505126 critical=4063 slack=61440
- [x] fp-rows-narrow-throttled/scale3：18/12 — totalRows=24
- [x] fp-failures-narrow-throttled/scale3：0 — []
- [x] scale-order-desktop-fast-empty：median 100.1 vs 134.7; p95 135.4 vs 155.5 — n=21/21
- [x] scale-order-desktop-fast-single：median 133.1 vs 134.7; p95 172.4 vs 155.5 — n=21/21
- [ ] scale3-growth-desktop-fast：145.4% (226.1ms vs 155.5ms) — 同一构建、同一数据修订、冷上下文
- [x] scale-order-narrow-throttled-empty：median 1182.5 vs 1392.3; p95 1195.3 vs 1596.3 — n=21/21
- [x] scale-order-narrow-throttled-single：median 1385.8 vs 1392.3; p95 1548.7 vs 1596.3 — n=21/21
- [x] scale3-growth-narrow-throttled：91.4% (1459.8ms vs 1596.3ms) — 同一构建、同一数据修订、冷上下文
- [x] ax-latency-p95-current：141.9 — n=244 max=344.9
- [x] ax-over400-current：0/244=0.00% — over180=8
- [x] ax-share-current：0.789% (135.7ms/17189ms) — axApp=页面同步ARIA属性耗时；axReflect=输入到CDP AX树匹配
- [ ] ax-group-page-switch-current：p95=228.8 max=344.9 over400=0 — n=80
- [x] ax-group-line-spacing-current：p95=104.4 max=123.1 over400=0 — n=84
- [x] ax-group-indent-current：p95=62.6 max=86.7 over400=0 — n=80
- [x] ax-consistency-current：0 — audits=56 controls/items=1120
- [x] row-consistency-current：0 — desktop-fast/rr1:18/18 match=true；desktop-fast/rr2:18/18 match=true；narrow-throttled/rr1:18/18 match=true；narrow-throttled/rr2:18/18 match=true
- [x] burst-cls-desktop-fast：0 — entries=0
- [x] burst-control-p95-desktop-fast：135.9 — n=46 max=154.7
- [x] burst-no-truncation-desktop-fast：15/24 DOM=24 — 46次ArrowRight后全页24行仍在DOM
- [x] burst-cls-narrow-throttled：0 — entries=0
- [ ] burst-control-p95-narrow-throttled：273.2 — n=46 max=352.9
- [x] burst-no-truncation-narrow-throttled：0/24 DOM=24 — 46次ArrowRight后全页24行仍在DOM
