# 练习册样式归属与对外发布门禁工程

把外部题库与协作方导入的不整齐例题片段，合入本地静态托管的学习材料站点（目录页、
例题正文页、公式块展开区三视图），并对逐元素生效样式做来源归属、跨视图一致性、
内部声明剥离与性能/内存门禁，输出可向信息安全负责人逐条说明的发布结论。

## 目录结构

- `src/engine/`：纯 TypeScript、无 DOM 依赖的归属引擎
  - `normalize.ts`：内部设计令牌/调试开关剥离，内部合法声明重新归属（`rehomed-legal`）
  - `attribution.ts`：确定性来源裁定（条件类名 → 来源优先级 → 稳定顺序），含继承/默认结论
  - `verify.ts`：独立核定清单核对与跨视图翻转检测
  - `css-gen.ts`：固定取值工具类外部样式表（规则数与元素数解耦，不内联）
  - `release-scan.ts`：按名称清单扫描对外产物的可取得条目
  - `pipeline.ts`：构建期编排
- `src/corpus/`：基准语料、三倍语料生成器、偏差专项夹具、内部名称清单、独立核定清单
- `src/web/`：三视图静态站点（`catalog/article/formula.html`），数据经 `workbook-data.json` 运行时加载
- `test/`：Vitest 套件（归属、清单核对、翻转、剥离扫描、偏差三分类、三倍语料）
- `scripts/`：静态服务、真实 Chromium 测量、浏览器交叉验证、发布审计、门禁评估
- `release-audit/`：本地审计产物（不进入 `dist/`，不随静态托管对外发布）

## 关键设计

- **不整体内联**：受管排版由外部样式表的固定取值工具类承载，DOM 无 `style` 属性。
- **跨视图零翻转**：三视图共用同一样式表与同一 `data-wb-id`，引擎对三视图输出同构结论。
- **内部声明零可取得**：名称清单只在构建期（Node 侧）注入；浏览器构建把策略清单替换为空集合，
  带名称的剥离细节写到 `release-audit/` 而非 `dist/`。
- **首屏字节与规模解耦**：语料数据走独立 JSON 资产，首屏 JS/CSS 引擎壳在基准与三倍下基本恒定。
- **偏差三分类**：`source-overreach`、`declaration-order-dependency`、`conditional-class-inactive`，
  每条带元素、属性、期望/实际依据与涉及视图。

## 运行方式

```bash
npm install
npx playwright install chromium
# 若系统缺少 NSS/NSPR 且无 root，可用 apt-get download 解压后：
# export LD_LIBRARY_PATH=$HOME/chromelibs/extracted/usr/lib/x86_64-linux-gnu

npm run typecheck
npm test
npm run build:baseline
npm run build:scale3x
npm run verify:browser
npm run measure -- baseline
npm run measure -- scale3x
npm run audit:release -- baseline
npm run audit:release -- scale3x
npm run gate
# 或一键执行整条流水线
npm run all
```

## 验收口径与阈值

- 要求 1/2：独立清单逐属性零不一致、三视图零翻转（Vitest + 真实 Chromium 双重证据）。
- 要求 3：`dist/` 按 9 条内部名称清单扫描，可取得条目数为 0，合法排版声明保留。
- 要求 4：首屏样式+脚本 ≤300KiB（实测约 10KiB，落入 ≤190KiB 放宽档）；
  常规 p95 ≤2.6s、受限 p95 ≤4.1s。
- 要求 5：归属裁定 p95 ≤120ms（实测约 1ms），渲染进程 RSS ≤240MiB（实测约 110MiB）。
- 要求 6：三倍语料首屏字节/基准 ≤1.15（实测约 1.02），RSS ≤420MiB，形态覆盖不缩减。
- 要求 7：编辑端检查面板与 `attribution-report.json` 给出逐元素偏差类别、依据与视图。
- 要求 8：`release-audit/release-manifest.<mode>.md` 给出产物-工程-语料对应与内部声明核对结论。

所有测量结果与门禁结论落在 `release-audit/`（`measure.*.json`、`gate-evaluation.md`、
`release-manifest.*.md`、`normalize-detail.*.json`）。
