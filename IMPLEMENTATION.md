# 谱系志稿汇总核对台

本工程在当前空基线仓库中交付了一套可复现的 Node.js + TypeScript + 原生静态页面 + 真实 Chromium 验收系统。它覆盖世系表 HTML 片段的行列归属、跨行/跨列合并、列顺序声明、表头分组、脚注分隔与注释包裹、重复世系合并、变异片段准入、字节级退回依据、性能/内存门限和公开标注页。

当前工作区初始只有任务说明 `README.md`，没有挂载额外语料或参照文件。因此工程内置固定种子的确定性语料生成器，并在生成 HTML 的同时产出独立结构参照 `corpus/genealogy-reference-*.json`；验收器再用独立解析管线和真实 Chromium DOM 分别对账。核心处理函数 `processBatch` 也可直接接收同 schema 的真实批次 JSON。

## 一键验收

```bash
npm install
./scripts/run-acceptance.sh
```

脚本依次执行：

1. `tsc --noEmit` 类型检查；
2. `tsx --test tests/*.test.ts` 单元测试；
3. TypeScript 构建；
4. 生成 400 条和约 1200 条确定性语料、参照与清单；
5. 生成公开页和 Chromium 实验室状态；
6. 运行 400/1200 重复批 p95 与 RSS 基准；
7. 用独立编译进程采样规模倍数；
8. 启动本地静态服务和真实 Chromium，完成双规模归属、公开合并、台账可见性和退回抽屉验收；
9. 写出 `artifacts/acceptance-report.json`。

最近一次完整结果为 `ACCEPTANCE PASS`，15 个验收闸门全部通过；6 个 Node 测试全部通过。

## 本地页面

```bash
npm run generate
npm run build-view
npm run serve
```

打开 `http://127.0.0.1:4217/`：

- “合并公开页”按世系标识和祖先分支展示去重后的世系表，并在每张表上方列出 `rowSegment → cellPath [role]`；
- “逐片段归属台账”展示 400 个片段的形态类别、裁定、行段与单元路径；
- 点击任意台账行可查看规范表格或退回证据；
- `web/lab.html?batch=400` 与 `web/lab.html?batch=1200` 是 Chromium 归属探针页。

## 目录

- `src/core/html-parser.ts`：容错 HTML 分词、注释/属性边界和表格感知树构建，保留字符与 UTF-8 字节区间。
- `src/core/table-model.ts`：`rowspan/colspan` 网格占位、行段/单元路径、角色推断、归属条目和安全规范化表格。
- `src/core/validator.ts`：允许标签/属性白名单、事件属性、危险协议、嵌套表格、深度和注释边界检查。
- `src/core/corpus-generator.ts`：固定种子语料、边界形态、13/39 个重复组、32/96 条变异和独立参照。
- `src/core/pipeline.ts`：单片段分析与整批裁定、分区校验。
- `src/core/merge.ts`：按 `lineageId` 分组，按“行段 + 单元路径 + 内容”去重合并。
- `src/core/compare.ts`：Node 解析结果与独立参照逐条比较。
- `src/core/browser-audit.ts`：Playwright/真实 Chromium 启动、DOM 文本/链接提取和浏览器结果对账。
- `src/core/view-model.ts`：生成公开页与实验室 JSON 状态。
- `src/cli/acceptance.ts`：总验收驱动和报告生成。
- `web/`：无外部依赖的公开汇总页、台账、抽屉和 Chromium 探针。
- `tests/core.test.ts`：跨行列归属、变异拦截、重复合并、失败摘要和三倍规模测试。
- `scripts/measure-performance.mjs`：独立进程 p95/RSS 倍数采样。

## 归属口径

- 全局行号包含 `thead/tbody/tfoot` 中的全部 `<tr>`；`rowSegment` 使用稳定形式 `section:row-NN`。
- `cellPath` 从 `<table>` 开始，按 DOM 同名元素序号生成，例如 `table>tbody>tr:nth-of-type(1)>td:nth-of-type(1)`。
- 跨行单元格在网格中占据起始行和后续行的对应列；后续行的首个 DOM 单元可能从网格第 1 列开始，而不是网格第 0 列。
- 可见文本按非空 TextNode 逐条归属；链接同时记录可见文本和 `getAttribute('href')` 目标。
- HTML 注释不进入可见文本；注释中的标记边界会作为变异证据或被忽略，取决于内容和结构校验。
- 公开页只渲染通过白名单和安全校验后重建的表格；退回片段只在抽屉中展示转义后的依据和摘录，不注入原始可疑 HTML。

## 准入与退回

每个片段的裁定满足：

- `accept`：未发现 block 级问题，且归属模型可与参照对齐；
- `reject`：至少一条 `ReviewIssue`，包含 `code`、业务类别、可读原因、`path`、`[byteStart, byteEnd)` 和摘录。

当前固定语料中：

- 400 条：368 条合法、32 条变异；
- 1200 条：1104 条合法、96 条变异；
- 两档变异零放行，合法误拒均为 0（业务上限为 2）；
- 可放行数 + 需退回数始终等于批次总数。

失败摘要器对无法裁定的批次生成有限条目摘要，并保证序列化摘要不超过 256 KiB；验收中用 500 条长依据样本验证，实际摘要约 253 KiB。

## 实测结果

最新 `artifacts/acceptance-report.json` 的关键结果：

| 闸门 | 结果 |
| --- | --- |
| 400 条 Node 参照对账 | 错位 0，合法 368，误拒 0 |
| 1200 条 Node 参照对账 | 错位 0，合法 1104，误拒 0 |
| 真实 Chromium 400 | 核对 368 个合法片段，归属错位 0，页面错误 0 |
| 真实 Chromium 1200 | 核对 1104 个合法片段，归属错位 0，页面错误 0 |
| 公开合并页 | 355 个世系卡、400 条台账，合并表文字错位 0，危险结构 false |
| 退回抽屉 | 显示类别、路径和 UTF-8 字节区间 |
| 400 条重复批基准 | p95=114.055 ms，峰值 RSS=134.05 MiB（门限 2500 ms / 384 MiB） |
| 1200/400 独立进程采样 | 最新固定采样 p95 比值=1.982，RSS 比值=1.495；多轮采样会随同机负载波动，均保留原始 JSON |
| 失败摘要 | 500 条样本约 259,371 bytes ≤ 262,144 bytes |

截图位于 `artifacts/screenshots/`：公开合并页、逐片段台账和 X-001 退回证据抽屉。

## 接入真实批次

将真实批次整理为 `FragmentBatch`：

```ts
interface FragmentBatch {
  schema: 'genealogy-fragment-batch-v1';
  batchId: string;
  seed: number;
  scale: 1 | 3;
  generatedAt: string;
  fragments: Array<{
    id: string;
    lineageId: string;
    ancestorBranch: string;
    form: string;
    html: string;
  }>;
}
```

然后调用 `processBatch(batch)` 获得裁定、归属、合并世系和证据；使用 `startStaticServer` 托管 `web/` 并用 `runLabAudit` 可复现 Chromium 对账。当前 `scripts/run-acceptance.sh` 的固定语料用于在无外部输入时证明整套口径和性能门限。
