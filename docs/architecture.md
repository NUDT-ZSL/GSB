# 烘焙批次核对工作台实现说明

## 运行

```bash
npm install
npm run generate   # 生成 public/data/roast-samples/*.json 与 artifacts/sample-manifest.json
npm run dev        # http://127.0.0.1:4187
npm run build      # 生成样本、TypeScript 检查、Vite 生产构建到 dist/
npm run test       # Vitest 纯内核与几何/台账测试
npm run e2e        # Playwright + 本机 Chromium，运行 tests/workbench.spec.ts
npm run acceptance # 构建、Vitest、真实 Chromium 矩阵与内存/持久化验收
npm run serve      # 零依赖静态托管 dist/，默认 http://127.0.0.1:4187
```

## 样本形态

| 查询参数 | 形态 | 行数 | 边界与压力覆盖 |
| --- | --- | ---: | --- |
| `?sample=empty` | 空表格 | 0 | 完整列头、空状态、无导航行 |
| `?sample=single` | 仅一批次 | 1 | 中文豆名、616 字长备注、完整曲线 |
| `?sample=base` | 数千批次 | 3000 | 29 条 300 字以上长备注，中文多字节文本 |
| `?sample=triple` | 约三倍规模 | 9000 | 79 条长备注；前 3000 个稳定批次 ID 与 base 完全一致 |

样本由 `src/core/samples.ts` 的固定种子模型生成；`scripts/generate-samples.ts` 会把四种形态写入 `public/data/roast-samples/`。运行时不请求外部服务，也不依赖私有数据。

支持别名：`dataset=...`、`shape=...`；`empty/none/0`、`single/one/1`、`base/standard/thousands/3000`、`triple/3x/scale3x/9000`。筛选参数为 `date`、`bean`、`process`、`status`。

## 性能与无障碍设计

- 虚拟表格只挂载视口附近约 13–24 个行节点，行使用固定高度（桌面 92 px、触屏平板 96 px）和固定 CSS Grid 列轨；长备注在 DOM 中保留完整文本，视觉上按行高截断，详情侧栏展示全文。
- 方向键导航在同一个同步事件处理中完成索引钳制、滚动量计算、窗口 reconcile、活动行 `tabindex` 切换和 `row.focus()`；不使用异步虚拟列表渲染或延迟呈现。
- 行以稳定 `batch.id` 为键复用 DOM；窗口滑动时只新增/移除边缘行，已有行不重建。活动行始终在当前窗口中，焦点不会落到被回收的节点。
- 使用原生 `role="table"/"row"/"cell"` 与 `aria-rowindex`、`aria-colindex`、roving `tabindex`；屏幕阅读器焦点行与几何可见行来自同一个目标批次。
- 不加载远程字体或图片；使用系统中文回退栈。生产 JS/CSS 合计约 57 KiB（未 gzip），首屏无外部请求。
- 帧间隔由 `scripts/acceptance.mjs` 在真实 Chromium 中用 `requestAnimationFrame` 采样；播报-稳定时差同时记录同步布局稳定时间和双 rAF 呈现时间。

## 台账与交接

- `src/core/ledger.ts` 以批次编号为台账条目主键，保存豆种、处理法、状态、行位置、交接起始行、备注和时间。
- localStorage 键按样本形态隔离光标/筛选，但读取时合并其他形态中的批次条目；`base` 与 `triple` 的前 3000 个 ID 稳定一致，因此扩行后按 ID 回指，不会按行号错配。
- 导航光标以 180 ms 防抖写入，状态变更立即写入，`pagehide` 再刷新；页面暴露 `window.__ROAST__.flush()` 供自动化确定性落盘。
- 台账弹窗支持 CSV（带 BOM，Excel 可直接打开）和 JSON 导出，以及按批次定位。

## 自动化证据

- `tests/*.test.ts`：13 个 Vitest 用例覆盖样本计数、长中文备注、ID 稳定性、曲线/重量一致性、虚拟窗口、百分位、台账恢复和跨三倍 ID 解析。
- `tests/workbench.spec.ts`：6 个 Playwright 用例覆盖四形态、直接 URL 样本状态、桌面/平板逐步零不一致、筛选空结果、详情台账、重载恢复和三倍 ID 回指。
- `artifacts/acceptance-report.json`：由 `npm run acceptance` 生成，包含 16 组首屏网络/视口矩阵、10 组连续导航矩阵、base/triple 渲染进程 RSS 和持久化场景。

最终本机复跑还包含 1 个直接 `?sample=triple` 按钮状态同步用例，因此 Playwright 共 6 个用例；Vitest 共 13 个用例。最终报告中所有导航不一致为 0，播报-稳定 p95 最大值 33.0 ms、单次最大值 45.5 ms，帧间隔 p95 最大值 16.8 ms，每百行 >32 ms 帧次数为 0；共享网络首屏可交互最大 613.2 ms，CLS 最大 0.00149；triple 渲染进程 RSS/HWM 为 311.8/313.5 MiB，低于 320 MiB 上限。
