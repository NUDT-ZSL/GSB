# 盲文版面预览工程交付说明

本工程从零实现 TypeScript + Vite 盲文排版预览页，并由真实 Chromium 159、CDP 网络节流和本地静态服务完成复验。最终结论为 **PASS**，权威证据是 `artifacts/acceptance-report.md` 与 `artifacts/acceptance-report.json`。

## 复验命令

```bash
npm install
npm test
npm run build
npm run acceptance
```

人工预览：`npm run serve` 后打开 `http://127.0.0.1:8131/`。验收器为每场景启动独立静态服务和全新 Chromium profile，使用 CDP 设置 6 Mbps 或 1 Mbps、RTT 150 ms，并禁用缓存。Chromium 可用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定。

## 样例与资源

工作区初始只有任务说明，未发现题述样例和资源，因此由 `scripts/generate-sample.mjs` 确定性生成并固化：

- `public/data/batch-240/`：240 条盲文条目、60 条注音、12 页；首块含前 24 条，其余分片加载。
- `public/data/batch-720/`：同批三倍扩展，720 条、36 页。
- `operations/ime-sequences.json`：84 个 IME 会话，即 60 个候选选择上屏和 24 个取消组合。
- `public/resources/fonts/braille-subset.woff2`：覆盖 U+2800–U+283F，3764 B；来源见 `public/resources/fonts/FONT-PROVENANCE.txt`。
- `public/resources/legend/dot-matrix-legend.svg`：首屏点阵图例；`pagination-legend.svg` 仅在展开后懒加载。
- `vendor/fonts/wqy-microhei.ttc`：仅供验收 Chromium 的 fontconfig 渲染中文，不被页面请求，不计入网络资源字节。

## 最终指标（构建 `mxgr205n`）

| 轮次 | 首正确点阵 | 未样式化窗口 | 字体+图例传输 | IME p95/max | 超 60ms | CLS | 行跳变 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 6 Mbps/150ms/240 行 | 554.1 ms | 0 ms | 5111 B | 24.5/34.3 ms | 0/84 | 0 | 0 |
| 1 Mbps/150ms/240 行 | 709.9 ms | 0 ms | 5111 B | 24.6/33.1 ms | 0/84 | 0 | 0 |
| 1 Mbps/150ms/720 行 | 733.2 ms | 0 ms | 5111 B | 24.4/33.4 ms | 0/84 | 0 | 0 |

三倍对照：首条目时刻倍率 1.323（≤1.55）；IME p95 倍率 0.996（≤1.65）；关键资源字节倍率 1.000（≤1.40）。主轮候选阶段 p95=15.9 ms，取消阶段 p95=25.4 ms；521 次 compositionupdate 帧样本 p95=29.0 ms、max=33.5 ms。

## 验收依据

- R1：CSS Grid 六点点阵独立于字体；首条目 72/72 点位通过类名、计算样式和几何自检；同轮记录首正确时刻、FCP、字体生效和未样式化窗口。
- R2：首屏仅请求盲文子集字体和点阵图例，RT 实际传输合计 5111 B（4.991 KiB），低于 420 KiB；分页图例首屏请求数和字节均为 0，展开后才请求。
- R3/R7：`scripts/acceptance.mjs` 回放本地 IME 记录，标准 composition 事件驱动真实页面；逐会话和逐更新样本写入 `artifacts/raw/ime-events-*.jsonl` 与 `ime-update-samples-*.jsonl`，可区分输入处理和点阵重排。
- R4：预览只切换固定格位 `is-on` 类名，候选条和图例预留尺寸；字体加载不触发整页重建或滚动重置；CLS、几何位移和 E001 行跳变均为 0。
- R5：720 行批渲染全部 DOM 行和 51912 个圆点，执行相同 84 个 IME 事件，未减少条目或跳过组合。
- R6：`artifacts/acceptance-report.md` 的资源时序表与 `artifacts/raw/network-*.json` 给出字体、图例、分页图例的发起方和抵达时间。最终字体/图例均早于 FCP；旧故障中缺字方框对应盲文字体迟到或争抢，整页重排和丢行对应字体 ready 后全量重渲染及选中/滚动重置。
- R8：报告记录 `buildId`、源码/样例/资源/dist 哈希；页面 API 返回同一构建信息；验收服务当前 `dist`，每轮冷 profile、禁缓存，6 Mbps 与 1 Mbps 可重复执行。

## 证据索引

- `artifacts/acceptance-report.md`、`artifacts/acceptance-report.json`：完整报告与门禁。
- `artifacts/acceptance-final.log`、`artifacts/build-release-final.log`：最终运行和构建日志。
- `artifacts/raw/network-*.json`：CDP/Resource Timing/服务端网络归属。
- `artifacts/raw/ime-events-*.jsonl`、`ime-update-samples-*.jsonl`：组合/取消逐事件观测。
- `artifacts/raw/server-requests-*.jsonl`、`console-*.jsonl`：服务请求和浏览器控制台。
- `artifacts/screenshots/`：首条目、IME 终态和图例卡片截图。
- `artifacts/archive-early-runs/`：早期调试产物，不参与最终裁定。

## 主要源码

- 应用与启动：`src/main.ts`
- 盲文编码与点阵视图：`src/braille-codec.ts`、`src/braille-view.ts`
- IME 控制与回放：`src/ime-controller.ts`、`src/ime-replay.ts`
- 观测统计：`src/observation.ts`
- 样式与入口：`src/styles.css`、`index.html`
- 生成、服务、验收：`scripts/generate-sample.mjs`、`scripts/serve.mjs`、`scripts/acceptance.mjs`
- 数据测试：`tests/sample-integrity.test.mjs`
