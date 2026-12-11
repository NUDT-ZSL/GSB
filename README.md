# 数学材料检索 · 可见性裁定内核

面向课程编辑的本地检索工作台。它同时回答三个问题：

1. 关键词在条目原文中命中了哪些条目、哪些 UTF-16 区间；
2. 每处命中在真实 Chromium 布局中是否可见，若不可见是折叠祖先、浮层遮挡还是样式隐藏；
3. 当前检索的 P95/最长时延、页面 JS 堆和页面进程峰值 RSS 摘要。

工作台默认内置 120 条确定性数学语料，可切换到 360 条三倍规模。所有字体、脚本和样式均为本地静态资源，检索本身不依赖网络。

![课程编辑检索与逐条可见性裁定工作台](artifacts/screenshots/desktop-overview.png)

## 运行

```bash
npm install
npm start                 # http://127.0.0.1:4173
```

其他命令：

```bash
npm run dev               # Vite 开发服务
npm run build             # TypeScript 检查 + 生产构建
npm run preview           # 预览 dist/
npm run validate          # 完整 Chromium 验收，输出 artifacts/acceptance-report.json
npm test                  # 同 validate
```

验收脚本使用 `playwright-core` 连接本机真实 Chromium。可用 `CHROME_PATH=/path/to/chrome` 指定浏览器。WSL 若缺少浏览器运行库，可安装 `libnspr4 libnss3`，或把解包后的库目录加入 `LD_LIBRARY_PATH`。

## 页面参数

| 参数 | 示例 | 说明 |
| --- | --- | --- |
| `q` | `?q=函数` | 初始关键词 |
| `scale` | `?scale=3` | `1` 为 120 条，`3` 为 360 条 |
| `size` / `entries` | `?size=360` | `360` 等价于 `scale=3` |
| `stall` | `?stall=1` | 为下一次编辑检索预置 360 ms 停顿，用于复现诊断摘要 |

## 检索语义

- 匹配为大小写不敏感的字面子串匹配。
- 同一原文中的区间从左到右、不重叠；区间采用 JavaScript 字符串 UTF-16 偏移，右端为开区间。
- 原文以每个条目所有文本块按 DOM 顺序拼接后的文本为准。审计 DOM 会逐条校验 `textContent` 与原文完全相等，不一致时拒绝给出裁定。
- 空正文、单字符公式、超长条目、重复来源编号均保留为独立条目；重复来源编号不会被去重。

正文抽取与区间计算在 `src/search.ts`，独立、无 DOM 依赖。语料与边界形态在 `src/corpus.ts`。

## 可见性裁定

检索完成后，命中条目会映射回同文档内的真实审计 DOM。每条命中使用 `Range` 获取布局矩形，并依次检查：

1. **折叠祖先隐藏**：命中位于未展开的 `<details>` 正文中；`<summary>` 自身仍算可见。
2. **样式隐藏**：`hidden`、`display:none`、`visibility:hidden/collapse`、`opacity:0`、`clip`、`clip-path`、零字号、透明文字、零缩放或 `content-visibility:hidden`。
3. **浮层遮挡**：可见 `[data-occluder]` 与命中矩形的交叠面积达到命中面积的 35%。
4. 以上均通过且存在非零布局矩形时，才标记为可见。

每条不可见结果都包含原因类别、证据、字符区间、正文块、承载区段和块内偏移。关键词顺序不会写入裁定状态，因此正序与逆序检索不会改变结论。

右侧阅读器使用与审计区相同的条目标记和 CSS。点击命中条目后，会将对应 `mark[data-hit-status="visible"]` 滚动到承载语境中；不可见命中只在说明栏标记原因，不会伪装成可见文字。

## 工作台交互

- 输入框自动防抖更新，`Enter` 或“检索”按钮立即提交。
- 左栏显示命中条目、每处命中的状态和区间；右栏显示完整承载语境与逐条核对说明。
- “运行基准”连续执行 60 次检索。
- “停顿诊断”打开可复制/下载的 JSON 摘要，包含关键词、扫描条目范围、受影响条目、检测阈值和发布判断。
- “导出裁定 JSON”导出当前关键词的完整命中、原因、时延和 JS 堆摘要。
- 顶部可切换 120/360 条；桌面与平板视口均有响应式布局。

## 浏览器接口

页面就绪后可通过 `window.__reviewKernel` 自动验收：

```js
await window.__reviewKernel.search("函数", "api");
window.__reviewKernel.getResults();
window.__reviewKernel.getMetrics();
window.__reviewKernel.getStallSummary();
window.__reviewKernel.validateRenderedTexts();

window.__reviewKernel.simulateStall(360);
await window.__reviewKernel.search("函数", "api");
window.__reviewKernel.getStallSummary();

await window.__reviewKernel.setScale(3);
const bench = await window.__reviewKernel.benchmark(60);
```

每次完成检索还会派发 `reviewkernel:search-complete` 事件，`detail` 中包含关键词、耗时、来源和完整 `SearchResult`。DOM 上可等待 `.app-shell[data-search-state="complete"]`。

## 停顿摘要

检索从提交到结果完成上屏超过 `300 ms`，或 Chromium 报告超过 `300 ms` 的 long task 时，页面会显示停顿横幅并生成 `StallSummary`。摘要包含：

- 涉及关键词；
- 扫描条目的首尾编号与数量；
- 受影响命中条目键；
- 检测阈值、耗时、触发来源；
- `hold-for-review` 发布判断与说明。

摘要同时出现在页面横幅、诊断对话框、下载 JSON 和 `getStallSummary()` 返回值中。

## 验收结果

`npm run validate` 会执行 16 项检查，最近一次结果见 `artifacts/acceptance-report.json`：

| 指标 | 120 条 | 360 条 | 界限 |
| --- | ---: | ---: | --- |
| 检索 P95 | ~49.9 ms | ~49.9 ms | 常规 ≤150 ms；三倍增幅 ≤1.5× |
| 最长检索 | ~50.0 ms | ~60.0 ms | ≤500 ms |
| 页面进程峰值 RSS | ~182 MiB | ~214 MiB | 桌面 ≤384 MiB；整体 ≤512 MiB；三倍增幅 ≤50% |
| 独立命中检查 | 29 个查询零差异 | 20 个关键词零差异 | 漏/多/区间错均为 0 |
| DOM 可见性复核 | 618 处零误标 | 501 处零误标 | 可见误标 0；可见误判 ≤5% |

页面进程 RSS 通过 Chromium `SystemInfo.getProcessInfo` 选择实际页面 renderer，再读取 `/proc/<pid>/status` 峰值；不把顶层浏览器、GPU 和辅助 renderer 相加。时延从 `search()` 或输入提交开始，到结果渲染并完成两次 paint 为止。验收还覆盖 1024×768 平板视口与 140 ms/220 KiB/s 受限网络。

## 目录

```text
src/model.ts       数据与结果类型
src/corpus.ts      确定性数学语料与边界形态
src/search.ts      大小写不敏感、非重叠区间匹配
src/dom.ts         DOM 文本映射、高亮与可见性判定
src/kernel.ts      检索、裁定与结果汇总内核
src/app.ts         编辑工作台、遥测与诊断交互
src/styles.css     响应式界面与真实隐藏/浮层样式
scripts/validate.mjs  Chromium 端到端验收
```
