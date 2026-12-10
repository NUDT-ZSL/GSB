# 数字展陈媒体视图 · 交付与真实 Chromium 验收说明

## 结论

当前工程已在同一实际 Chromium 159.0.8154.6 会话中完成标准 12 条语料 40 轮、三倍 36 条语料 40 轮的真实进出观测，全部业务闸门通过；验收器还读取浏览器内 `window.__GSB_BRIDGE__` 的 buildId/profile，确认页面确实由当前双 profile 构建产物提供。最终权威运行：

- Run ID：`gsb-media-20261210090444-c5860e`
- Build ID：`gsb-media-20261210090439-28c25e`
- 报告：`artifacts/verdict.md`
- 机器裁定：`artifacts/acceptance.json`
- 逐轮台账：`artifacts/runs/gsb-media-20261210090444-c5860e/round-ledger.jsonl`（80 行）
- 完整汇总：`artifacts/runs/gsb-media-20261210090444-c5860e/summary.json`

最终关键读数：

| 闸门 | 界限 | 实测 |
|---|---:|---:|
| 标准首屏脚本+样式+首屏可见媒体 | ≤ 320 KB | 245.48 KB（CDP 实际传输 251,369 字节） |
| 标准首屏可读内容块 | 7/7 | 7/7 |
| 40 轮缺失内容块 | 0 | 0（标准、三倍均为 0） |
| 画布尺寸相对首轮偏差 | ≤ 2 px | 0 px（后备 1280×720，CSS 实测 894×504，双视口恒定） |
| 页面元素/监听驻留单调性 | 不得单调增长 | DOM 恒定 407（标准）/695（三倍），监听恒定 1；`monotonicGrowth=false` |
| 标准第 5→40 轮根进程 RSS 增幅 | ≤ 48 MB | -0.08 MB；进程树 +17.52 MB |
| 标准 GC 后堆对象增幅 | ≤ 20% | +2.13%（86,794 → 88,646），分离 DOM 节点 0 |
| 标准后半段切换 p95 | ≤ 400 ms | 105.6 ms |
| 标准后半段切换最大值 | ≤ 1,200 ms | 106.8 ms |
| 三倍首屏体积增幅 | ≤ 40% | +7.43%（263.71 KB） |
| 三倍 p95 / 标准 p95 | ≤ 1.6× | 1.180×（124.6 / 105.6 ms） |
| 三倍渲染与内存界限 | 不放宽 | 缺失 0、Δ=0；根 RSS -1.63 MB；堆对象 +1.81%（94,558 → 96,273）；分离 DOM 0 |
| 体积/时延互换 | 规则成立 | 未使用互换；原始闸门直接通过 |

长会话固定 `1 Mbps / RTT 400 ms`；奇数轮使用大屏 `1920×1080`，偶数轮使用平板 `1024×768`。另在同一浏览器中用全新上下文和 CDP 网络条件完成 `1Mbps-RTT200`、`1Mbps-RTT400`、`3Mbps-RTT200`、`3Mbps-RTT400` 四组冷载记录。

## 工程结构

- `src/App.tsx`：常驻展厅总览外壳 + 按需挂载的媒体全屏覆盖层。
- `src/components/Overview.tsx`：总览、展陈条目和图表预览；媒体视图打开时隐藏但不销毁外壳。
- `src/components/MediaView.tsx`：七个可核对内容块、画布舞台、图表、12/36 条媒体库和返回操作。
- `src/lib/media-stage-controller.ts`：进入时创建图片、解码、绘制首帧并启动单个 RAF 循环；退出时取消 RAF、清空图片引用并注销控制器。
- `src/lib/audit-bridge.ts`：浏览器内构建身份、轮次、切换时间和驻留计数桥。
- `src/lib/content-check.ts`：内容块可见性、画布几何和像素非空/方差核对。
- `scripts/generate-corpus.mjs`：确定性生成 12 条标准语料与 36 条三倍语料及指纹。
- `scripts/generate_assets.py`：用本地 PIL 和中文字体生成每条约 480/960/1440 三档 JPG。
- `scripts/static-server.mjs`：同端口托管 `dist-standard` 与 `dist-scale`，带 MIME、不可变缓存和 JSON 请求日志。
- `scripts/audit.mjs`：Playwright Core 驱动真实 Chromium、CDP 弱网、网络字节采集、80 轮交互、GC/堆快照/RSS、逐轮台账、报告和归档裁剪。
- `scripts/build-all.mjs`、`scripts/write-build-manifest.mjs`：统一构建 ID、类型检查、双 Vite 构建和产物/语料哈希清单。

## 关键修复判断

工作区预置的旧台账 `artifacts/round-ledger.json` 与 `artifacts/audit-results.json` 显示，上一版画面保持已经为 0 缺失、0 px 偏差，但第 13/26/39/40 轮出现切换尖峰，且堆对象第 5→40 轮增长 21.65%。本轮重建时通过堆快照定位到反复卸载整个总览树会放大自动化/CDP 句柄与 Blink 节点驻留；最终采用“总览外壳常驻、媒体视图彻底释放”的边界：

1. 总览外壳不随每轮媒体进出而重建，避免同一只读列表/图表树反复挂载和被驱动句柄短期持有。
2. 媒体视图每次进入都是全新 React 挂载；每次退出执行完整 cleanup，释放 RAF、`Image`、控制器和监听。
3. 不预取全部媒体；每轮只使用首条 `exhibit-01-960.jpg`，其余条目仅存在于语料数据和列表中。
4. 不禁用动效；画布 RAF、移动光点、波形和扫描线在每轮真实运行，审计逐轮采样像素方差。
5. 切换时延以页面内 `performance.now()` 从点击处理器到可读条件成立计算；审计只轮询并独立复核，不把轮询开销计入业务时延。

中间失败运行 `artifacts/runs/gsb-media-20261210084340-52f59c/verdict.md` 保留了修复前“渲染/时延通过、堆增长超标”的对照证据；最终运行的堆快照分离节点计数为 0，浏览器内嵌 buildId/profile 与本次构建一致。

## 复现方式

环境已具备 Node v20.19.5、npm 10.8.2、Vite 5.4.21、React 18.3.1、Playwright Core 1.65.2、Chromium 159.0.8154.6、PIL 和文泉驿字体。若在新环境执行：

```bash
npm install
npm run verify
```

`npm run verify` 会依次执行：

1. 生成确定性语料和 144 张多分辨率媒体；
2. TypeScript 严格类型检查；
3. 构建 `dist-standard` 与 `dist-scale` 并写 `build-manifest.json`；
4. 启动本地静态服务和真实 Chromium；
5. 完成四组网络冷载、标准 40 轮、三倍 40 轮、GC/内存/时延/规模闸门；
6. 写 `artifacts/verdict.md`、`artifacts/acceptance.json`、`round-ledger.jsonl` 和归档索引。

也可分步执行：

```bash
npm run build
node scripts/audit.mjs --rounds=40
```

浏览器启动自动注入 `/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu` 作为 `LD_LIBRARY_PATH`，并为每次运行生成独立 `fontconfig/fonts.conf` 指向本地中文字体。

## 要求对应证据

- 要求 1：四组网络冷载表、CDP `Network` 字节统计、`summary.json.networkMatrix`、首屏截图和 `build-manifest.json`。
- 要求 2：80 行 `round-ledger.jsonl`，每轮含 7 个块检查、缺失数、后备/CSS 尺寸、Δpx、像素统计、DOM/监听/控制器/RAF 计数。
- 要求 3：第 5/40 轮 GC 后 CDP 堆快照节点数、`/proc` 进程树 RSS、JS heap；最终标准/三倍均满足。
- 要求 4：后半段 rounds 21–40 的 p95/max，取自与内存采样相同的长会话；最终标准 p95=105.6 ms、max=106.8 ms。
- 要求 5：`dist-scale` 36 条语料、36 条媒体目录和 3× 动效密度；体积增长 7.43%、p95 比值 1.180，渲染/内存界限未放宽。
- 要求 6：`exchange.used=false`；原始 320 KB/400 ms 闸门直接满足，未使用互换。
- 要求 7：`artifacts/verdict.md` 含标准与三倍各 40 行逐轮回看；本次异常数为 0，明确记录操作类型和双视口档位。
- 要求 8：构建身份哈希、语料指纹、浏览器版本/PID/可执行文件、浏览器内 buildId/profile、实际端口 URL、网络条件、服务器请求日志和 `artifacts/archive/archive-index.json`；最终归档保留 6 个 run、总量约 12.6 MB（上限 16 MiB），异常证据上限 24 文件/4 MB。

## 归档边界

逐轮台账只保存计数、文本长度、可见性、几何、像素统计、时延和内存摘要；不保存每次媒体解码或每一帧渲染明细。截图仅保存首屏/冷载证据和 CJK 探针；最终运行无异常，因此没有异常截图目录。验收器每次结束按运行时间保留最多 6 个 run，并在超过 16 MiB 时从最旧运行开始裁剪。
