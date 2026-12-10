# 拉伸试验记录上传预览台（GSB）

材料试验室收样高峰后的拉伸试验记录 CSV 批量导入预览台。工程把“CSV 字段按同源格式说明还原为期望文本”“字段级两档裁定（可预览 / 需隔离重录）”“逐字符渲染且零字段派生结构”“500 条规模下的时延与内存界限”“重复导入与滚动后稳定”“可回读的隔离依据与原始字段”全部落在同一个纯 TypeScript 处理内核与 React 页面上，并用真实 Chromium 的 Playwright 验收逐项目核对。

## 快速运行

```bash
npm install
npm run generate     # 确定性生成 50/500 两档 CSV 与期望预言（种子 20261211）
npm run build        # 生成数据 + tsc 类型检查 + vite 构建 dist/ + 构建 Node 内核 dist-core/
npm run serve        # 本地静态托管 dist/，地址 http://127.0.0.1:4181/
```

浏览器打开 `http://127.0.0.1:4181/`，点击“载入 50 条样例”或“载入 500 条样例”；也可以用“导入本地 CSV”选择任意符合 `docs/field-format.md` 的 CSV，或直接把 CSV 文件拖进页面。

## 验收命令

```bash
npm run check        # 全量 TypeScript 类型检查（含测试）
npm run test:unit    # node:test 内核单测（解析等价、判定、阈值、审计上限、确定性）
npm run bench        # 500 条逐记录时延分布 + 独立进程峰值内存，越界即退出非零
npm run test:e2e     # 构建后用真实 Chromium 跑 tests/app.spec.ts（自动启动 4181 静态服务）
npm run acceptance   # 依次执行 check → unit → build → bench → playwright 全链路
```

本机已缓存 Playwright 1.65.2 对应的 Chromium 1255（`~/.cache/ms-playwright`）。`playwright.config.ts` 会优先使用 Playwright 默认浏览器路径；若当前运行用户的 `HOME` 下没有浏览器，自动回退到 `/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`，并把本机已解包的 Chromium 依赖库目录 `/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu` 加入浏览器进程的 `LD_LIBRARY_PATH`。在其他机器上首次运行可执行 `npx playwright install chromium`。

## 数据与同源规范

- 字段格式说明（需求 7 的同源文档）：`docs/field-format.md`，页面内“字段格式说明”弹窗以原文逐字展示同一份文件（经 Vite `?raw` 打包，测试断言弹窗文本与磁盘文件完全相等）。
- 样例数据：`public/data/tensile_records_50.csv`（50 条精编用例：30 合法 + 20 隔离）与 `public/data/tensile_records_500.csv`（前 50 条与 50 档逐行相同，追加 450 条：420 合法 + 30 隔离；合计 450 可预览、50 隔离、64 条依据）。
- 期望预言：`data/oracle/tensile_records_50.expected.json`、`data/oracle/tensile_records_500.expected.json` 保存生成时的逐字段期望文本、期望结论与期望类别；`data/manifest.json` 记录计数与用例索引。
- 重新生成：`npm run generate`。生成器使用固定种子与显式用例标签，重复运行产物一致。

50 条档覆盖：引号包裹多行、CRLF 与字段内换行、首尾空格、制表符、`U+0001/U+0007/U+000B/U+0000` 控制字符、多字节样品名、Unicode 上下标与希腊字母/单位/结构式（`H₂SO₄`、`Rₚ₀.₂`、`N/mm²`、`CH₃–CH₂–OH`、`[–CH₂–CH₂–]ₙ` 等）、实体字面量，以及 `<script>`、`<img onerror>`、`<svg/onload>`、注释、`javascript:`/`vbscript:`/`data:text/html`、`{{ }}`/`${ }`/`<% %>`/`[[ ]]` 等全部五类隔离判定。

## 架构

- `src/core/csv.ts`：单遍 RFC 4180 兼容扫描器。引号字段内换行/制表/控制字符原样保留，`""` 还原为 `"`，记录每个字段在源文本中的精确区间；提供互逆的 `serializeCsv`。期望文本即“CSV 还原后的字段值”，不做 trim、空白折叠或实体解码。
- `src/core/spec.ts`：六列规范表头与别名、五类判定类别元数据、审计回读上限 `AUDIT_CAP = 48`。
- `src/core/classify.ts`：字段级、类别化检测。只识别明确的危险/越界形态（非法控制字符、标记结构、事件属性、脚本协议、模板标记）；合法结构式、上下标、希腊字母与单位符号按语法特征放行，不做宽字符黑名单。
- `src/core/process.ts`：逐记录裁定并记录每条记录的处理耗时，汇总 p50/p95/p99/max；产生按记录顺序排列的依据与有界审计页。
- `src/session.ts`：框架无关的会话状态（导入、筛选、定位、重复校验），React 用 `useSyncExternalStore` 订阅。
- `src/App.tsx` 与 `src/components/`：表格每个字段单元格只含一个 `[data-cell-text]` 文本节点，值全程经 React 文本插值渲染；CSS `white-space: pre-wrap` 保留多行与空白。任何字段值都不进入 `innerHTML`、`dangerouslySetInnerHTML`、事件属性或 URL。隔离行/字段有可辨认的隔离样式，详情抽屉给出类别依据与只读还原文本/CSV 源片段回读，审计面板与 `getAuditPage` 提供有上限的批量依据回读。
- `scripts/serve.mjs`：零依赖静态服务，托管 `dist/`，正确的 CSV/JS MIME 与 `nosniff` 头，端口 `4181`。
- `scripts/bench.mjs`、`scripts/measure-mem.mjs`、`scripts/build-core.mjs`：Node 侧性能/内存证据与内核打包。

## 浏览器调试接口

页面暴露只读调试快照，便于自动化核对（Playwright 验收即基于该接口与真实 DOM 双重比对）：

```js
window.__TENSILE_PREVIEW__.snapshot()
// { apiVersion, sourceName, total, headers, counts, categoryCounts, timing, memory,
//   auditCap, auditTotal, auditReturned, audit[], records[{ index, recordNo, rowVerdict,
//     cells(按表头的逐字符文本), fieldVerdicts, reasons, elapsedMs }] }

await window.__TENSILE_PREVIEW__.importText('x.csv', csvText) // 直接喂入 CSV 文本并刷新页面
await window.__TENSILE_PREVIEW__.loadDataset('500')           // 拉取 /data/tensile_records_500.csv
window.__TENSILE_PREVIEW__.getRecord(31)                     // 按记录序号取完整裁定
window.__TENSILE_PREVIEW__.getFieldRaw(31, '备注')            // { decoded, sourceFragment } 逐字符回读
window.__TENSILE_PREVIEW__.getAuditPage(0, 48)                // 有上限的依据分页（单页 ≤ 48）
window.__TENSILE_PREVIEW__.probeDom()                         // 字段单元格内元素/事件属性/危险标签审计
window.__TENSILE_PREVIEW__.repeatCheck()                      // 同文本再处理一次并比对
```

## 实测结果（本机，500 条档）

- 逐记录裁定时延：p95 约 0.03–0.05 ms，最长约 0.7 ms，远低于 p95 ≤ 12 ms、max ≤ 40 ms 的界限（见 `artifacts/bench-500.json`）。
- 批量处理峰值内存：独立 Node 进程单次处理 500 条，`ru_maxrss` 约 59 MiB，低于 96 MiB。
- 结论计数稳定为 450 可预览 / 50 需隔离；450 条合法记录误隔离数为 0；64 条依据类别分布与生成预言一致。
- Playwright 真实 Chromium 7 个用例全部通过：500 条全单元格与预言逐字符相等、字段单元格零派生元素/零事件属性/零危险标签、重复导入与多轮滚动后快照与 DOM 完全一致、50 条文件导入逐字符一致、抽屉回读与源片段精确、审计分页上限、说明文档同源、通过台账导出 30 条。

## 需求对应

1. 逐字符等价 + 零字段派生结构：`tests/app.spec.ts` 用 Oracle 比对全部 3000 个字段单元格的 `textContent`，并审计 `probeDom()` 与全表 `on*` 属性/`script` 标签。
2. 合法结构式零误隔离：单元测试的 10 组合法样本与 E2E 对 450 条合法记录的断言；判定器为精确形态检测，既不一律拒绝也不一律放行。
3. 500 条时延：内核逐条计时并在 E2E/bench 中断言 p95 与 max 界限，且与等价、保留结论在同一批数据上同时校验。
4. 内存：`scripts/measure-mem.mjs` 以独立进程 `resourceUsage().maxRSS` 计量，`npm run bench` 越界失败；低占用工作点同时满足更严的 12 ms 档，无需启用 24 ms 互换。
5. 稳定性与依据上限：纯函数处理、`repeatCheck`、E2E 双导入与滚动前后 DOM 深比较；批量依据回读固定 48 条/页，单记录依据按序号完整可查。
6. 拒绝依据摘要：每条依据含记录序号（行号与 `记录序号` 值）、实际字段名、类别代码与中文、证据片段；审计面板可点击定位。
7. 同源字段格式说明：`docs/field-format.md` 覆盖取值范围、允许字符与合法书写形式，并在页面内原文展示。
8. 隔离态与原始回读：隔离行/字段样式可辨认，抽屉内只读文本区回读还原文本与 CSV 源片段，E2E 断言与源数据逐字符对应；“导出通过台账”只导出 `pass` 记录。
