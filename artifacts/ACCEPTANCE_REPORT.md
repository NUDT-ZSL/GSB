# 连锁茶饮自助点单大屏 · 可复核观测与裁定

## 裁定

**DELIVERABLE — 可作为当天开门营业的点单依据推送**

本次验收由当前工作区的 TypeScript/Vite 工程构建 `tea-kiosk-a136f9ee48ab`，由零依赖本地静态服务托管 `dist/`，并使用真实 Chromium `159.0.8154.6`（`/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`）在全新 BrowserContext 中完成。结论对应固定种子 `20261210` 的 `12` 款基准饮品、`36` 款三倍扩展集、108 个分层杯图与 `95920` 字节中文字体子集。

全部机器闸门与内容零错配核对通过。

## 矩阵结果

| 场景 | 网络 | 视口 | 首屏可辨 ms | 时限 ms | 首屏图片 KiB | 非可见占比 | 主线程图片占用 ms | 切换最大可读 ms | 帧间隔 P95 ms | 新增图片请求 | 错配 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| store-broadband__kiosk-portrait | 门店宽带 | 大屏竖屏 1080x1920 | 208.8 | 1800 | 22.36 | 0 | 0.213 | 314.0 | 16.8 | 12 | 0 |
| store-broadband__tablet-portrait | 门店宽带 | 平板竖屏 820x1180 | 166.4 | 1800 | 22.36 | 0 | 0.091 | 314.1 | 16.8 | 12 | 0 |
| mobile-lte__kiosk-portrait | 移动标准网 | 大屏竖屏 1080x1920 | 492.8 | 3200 | 22.36 | 0 | 0.125 | 314.2 | 16.8 | 12 | 0 |
| mobile-lte__tablet-portrait | 移动标准网 | 平板竖屏 820x1180 | 435.1 | 3200 | 22.36 | 0 | 0.162 | 314.3 | 16.7 | 12 | 0 |
| mobile-weak__kiosk-portrait | 移动弱网 | 大屏竖屏 1080x1920 | 2081.2 | 3200 | 22.36 | 0 | 0.281 | 314.2 | 16.7 | 12 | 0 |
| mobile-weak__tablet-portrait | 移动弱网 | 平板竖屏 820x1180 | 2058.8 | 3200 | 22.36 | 0 | 0.257 | 313.9 | 16.8 | 12 | 0 |
| triple-broadband-portrait | 门店宽带 | 大屏竖屏 1080x1920 | 185.9 | 1800 | 22.36 | 0 | 0.202 | 328.4 | 16.7 | 14 | 0 |
| triple-weak-tablet | 移动弱网 | 平板竖屏 820x1180 | 2034.8 | 3200 | 22.36 | 0 | 0.278 | 314.4 | 16.8 | 14 | 0 |

阈值口径：门店宽带首屏 ≤1800 ms；移动标准网/移动弱网 ≤3200 ms；首屏图片 ≤900 KiB、非首屏可见图片字节占比 ≤10%、渲染主线程图片占用 ≤650 ms；基准会话连续 22 次切换，每次目标可读 ≤700 ms、帧间隔 P95 ≤40 ms、新增图片请求 ≤60、内容错配 0。

## 三倍规模与内存

- 三倍场景构建：185.9 ms（基准同档 208.8 ms，劣化 0.8903×，上限 2×）。
- 三倍连续切换最大可读：328.4 ms（上限 1000 ms），P95 帧间隔 16.7 ms，错配 0。
- 弱网 + 平板三倍会话：可见 2034.8 ms，最大切换可读 314.4 ms，P95 帧间隔 16.8 ms。
- 浏览器进程树峰值 RSS：基准 1029.34 MiB → 三倍 1035.93 MiB，增幅 0.64%（上限 40%）；三倍全轮 70 次切换错配 0。

## 资源与归因账目

- 逐资源台账：`artifacts/audit/resource-ledger.jsonl`（下载时刻、Resource Timing 字节、响应结束、应用解码/绘制时刻、饮品与档位绑定）。
- CDP 网络台账：`artifacts/audit/network-cdp.jsonl`；服务端访问日志：`artifacts/audit/server-requests.jsonl`。
- CDP Trace 解码事件：`artifacts/audit/decode-ledger.jsonl`（含线程名；本环境 Chromium 将 WebP 解码放在 ThreadPoolForegroundWorker，渲染主线程直接解码为 0，主线程图片绘制占用仅亚毫秒至数毫秒）。
- 截图帧像素判定与联系表：`artifacts/audit/visual/`、`artifacts/audit/contact-sheets/`、`artifacts/audit/screenshots/`。

主要资源按体积：

- `store-broadband__kiosk-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 91.0 ms，应用解码 —，绑定 —
- `store-broadband__tablet-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 85.1 ms，应用解码 —，绑定 —
- `mobile-lte__kiosk-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 267.8 ms，应用解码 —，绑定 —
- `mobile-lte__tablet-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 264.9 ms，应用解码 —，绑定 —
- `mobile-weak__kiosk-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 1542.5 ms，应用解码 —，绑定 —
- `mobile-weak__tablet-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 1530.2 ms，应用解码 —，绑定 —
- `triple-broadband-portrait` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 84.0 ms，应用解码 —，绑定 —
- `triple-weak-tablet` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 1533.1 ms，应用解码 —，绑定 —
- `memory-base-rss` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 16.8 ms，应用解码 —，绑定 —
- `memory-triple-rss` `/fonts/kiosk-cn.woff2`：95920 B，Resource Timing 结束 16.2 ms，应用解码 —，绑定 —
- `memory-triple-rss` `/assets/drinks/TEA-017/card.webp`：12708 B，Resource Timing 结束 5739.5 ms，应用解码 3.10 ms，绑定 TEA-017
- `store-broadband__kiosk-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 1940.6 ms，应用解码 3.80 ms，绑定 TEA-005
- `store-broadband__tablet-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 1897.2 ms，应用解码 4.40 ms，绑定 TEA-005
- `mobile-lte__kiosk-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 2539.3 ms，应用解码 3.40 ms，绑定 TEA-005
- `mobile-lte__tablet-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 2276.9 ms，应用解码 3.20 ms，绑定 TEA-005
- `mobile-weak__kiosk-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 4945.5 ms，应用解码 3.70 ms，绑定 TEA-005
- `mobile-weak__tablet-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 4651.7 ms，应用解码 2.60 ms，绑定 TEA-005
- `triple-broadband-portrait` `/assets/drinks/TEA-005/card.webp`：12638 B，Resource Timing 结束 2048.6 ms，应用解码 3.10 ms，绑定 TEA-005

迟到归因结论：本批首屏只请求四张推荐卡片的 480 px `thumb.webp`，总字节远低于 900 KiB；价格与名称由本地 WOFF2 子集和固定布局立即承载，图片到达后由真实截图同源像素匹配确认可辨。切换详情只请求当前/相邻的 800 px `card.webp`，不前置全部饮品图；慢网下若出现迟到，可按 Resource Timing 的排队/响应区间与 Trace 解码线程时长区分“下载排队”和“解码占用”。

## 会话位置与内容对应

`artifacts/audit/session-correspondence.jsonl` 逐条记录当前位置、方向、前后饮品编号、目标编号、DOM 活动卡片、图片槽位绑定、当前 src、价格、配料文本、矩形、可读耗时和 parity。覆盖情况：

- `store-broadband__kiosk-portrait`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `store-broadband__tablet-portrait`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `mobile-lte__kiosk-portrait`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `mobile-lte__tablet-portrait`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `mobile-weak__kiosk-portrait`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `mobile-weak__tablet-portrait`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `triple-broadband-portrait`：24 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `triple-weak-tablet`：24 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `memory-base-rss`：22 条切换对应，覆盖 12 个饮品编号，错配 0 条
- `memory-triple-rss`：70 条切换对应，覆盖 36 个饮品编号，错配 0 条

切走再返回的 22 次基准序列为右移 11 次到末位后左移 11 次回首位；每条返回记录都重新核对活动槽位 `data-drink-id`、`img.dataset.boundId`、价格和全部配料，错配数为 0。双槽位动画提交后才把进入槽位标记为 `.is-active`，可区分“进入视口时绑定”和“旧图复用”两个阶段。

## 收敛措施

- 首屏固定 4 张推荐卡，保留大尺寸杯图框与 ≥34 px 价格字号，未减少卡片、未缩小可辨尺寸、未降低价格字号。
- 杯图按 480/800/1200 三档确定性生成；首屏仅下载 480 px 缩略图，详情使用 800 px 卡片图并预取相邻一张。
- 中文字体按本批全部用字子集化为 93.7 KiB WOFF2（95920 B），HTML preload，CSS `font-display: swap`，布局预留固定尺寸避免价格行跳位。
- 轮播使用两个视口大小槽位和 transform 关键帧，移除全屏 `backdrop-filter` 模糊；修复后真实 Chromium 帧间隔 P95 为 16.8 ms。
- 不采用“一次性前置全部饮品图与字体”的策略；该策略会把非首屏资源纳入关键路径，在门店宽带下也会拉长首屏等待。

## 复核入口

```bash
npm run generate:assets
npm run typecheck
npm run build
npm run audit
npm run report
```

机器裁定：`artifacts/verdict.json`；完整浏览器结果：`artifacts/audit/results.json`。

## 环境与素材来源说明

本任务工作区的基线 Git 提交仅包含任务书 `README.md` 与 `artifacts/workspace.json`，未挂载题述既有 TypeScript 工程或饮品素材目录。为给出可复核裁定，本次在同一工作区按题面业务口径从零固化了固定种子饮品目录、杯型 WebP 素材、中文字体子集、Vite/TypeScript 前端和 Playwright/CDP 验收器；所有浏览器访问的 `dist/` 均由当前源码构建，数据与图片哈希记录在 `artifacts/asset-manifest.json` 和 `artifacts/audit/build-attestation.json`。因此本报告结论对应本次待推送构建 `tea-kiosk-a136f9ee48ab` 与同一批观测素材。
