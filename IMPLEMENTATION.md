# 山岳地形图注记样式裁定台（Map Label Style Adjudicator）

本工程在只有任务说明 `README.md` 的空基线仓库中，交付了一套**完全本地运行**的 Node.js + TypeScript 裁定台：
对注记样式声明批次逐条给出归一属性名/取值、未生效原因类别与样式文本位置、简写展开与变量回退的追溯链、
规则内层叠来源归属，并由同一份样式表构建稀疏/密集注记预览，用真实 Chromium 对账实际计算样式与首屏绘制时延，
最后按业务门限给出「可批量下发 / 需要修订 / 无法裁定」结论。

工作区初始没有挂载外部语料或参照文件，因此工程内置固定种子的确定性语料生成器，在产出声明批次与样式表的同时，
由独立的参照数据（每条用例的人工期望口径）写出 `corpus/references/style-reference-*.json`；
裁定引擎是独立实现的解析/归一/层叠管线，验收器再用第三路真实 Chromium 计算样式对账。核心函数 `adjudicateBatch`
也可以直接接收同 schema 的真实批次 JSON，控制台还支持粘贴任意样式文本即时裁定。

## 一键验收

```bash
npm install            # 已在本机装好 typescript/tsx/playwright-core
./scripts/run-acceptance.sh
```

脚本依次执行：`tsc --noEmit` 类型检查 → `tsx --test tests/*.test.ts`（9 个测试）→ `tsc` 构建到 `dist/` →
生成 base(1200)/release(1186)/triple(3600) 批次、参照与边界夹具 → 构建 `web/` 预览站（拷贝同源样式表并校验哈希）→
运行 `dist/cli/acceptance.js`：参照零差异、准入误判、原因分类、位置回切、追溯、同源哈希、性能/内存、三倍倍数、
Chromium 一致率与密集首屏时延、控制台 UI 自动化、截图，共 18 个闸门，写出
`artifacts/acceptance-report.json`。最近一次官方运行结果为 **ACCEPTANCE PASS（18/18）**，退出码 0。

本地使用裁定台与预览：

```bash
npm run generate && npm run build-view && npm run build
npm run serve                 # http://127.0.0.1:4231/  裁定台
# 密集预览：http://127.0.0.1:4231/preview.html?sheet=release&density=dense
# 稀疏预览：http://127.0.0.1:4231/preview.html?sheet=release&density=sparse
```

## 目录

- `src/core/css-syntax.ts`：CSS 转义解码（`font\-size`、`\63 olor`、`font\2d size`、残缺转义）、
  带行列/偏移的样式表分词与规则解析、声明拆分、值 tokenizer（字符串/函数/维度/标点）。
- `src/core/canonical.ts`：注记属性契约表（约 60 个长手/简写属性的单位白名单、区间、关键字）、
  颜色（hex/rgb/hsl/命名）归一、长度换算（px/pt/pc/in/cm/mm/em/rem，上下文字号）、
  字重/透明度/整数校验、阴影结构归一、transform→矩阵。
- `src/core/vars.ts`：`var()` 扫描与递归替换、顶层逗号感知的回退解析、循环守卫、
  每一步记录变量名与来源声明编号；未定义且无回退抛 `VarMissingError`。
- `src/core/shorthand.ts`：`font`（style/variant/weight/size/line-height/family 六子属性，含重置默认值）、
  `margin/padding`（1–4 值映射）、`border`/`border-top|...`（宽/样式/颜色 × 四边）、
  `border-width/style/color`、`border-radius`（四角映射）、`text-decoration`、`background` 展开。
- `src/core/adjudicate.ts`：`createContext`（选择器分组、按作用域的自定义属性注册表、规则字号上下文）、
  `analyzeEntry`（单条声明的完整裁定，性能计时单元）、`adjudicateBatch`（候选→规则内层叠胜负→
  重复覆盖/简写跨形态覆盖归因、统计、绘制代价档与批次结论）。
- `src/core/compare.ts`：与独立参照按编号逐字段对账（归一属性名/取值、状态、原因码、展开、追溯变量与来源、覆盖者），
  参照未覆盖编号单列且不计入一致率分母。
- `src/core/computed-compare.ts`：Chromium 计算值与裁定归一值的属性级等价判定（颜色容差、长度 0.08px、
  line-height 倍数×计算字号、阴影结构、transform 矩阵、`letter-spacing:0px` 与计算值 `normal` 的规范等价等），
  以及受限选择器特异性计算。
- `src/core/cascade.ts` 的级联预测在 `browser-audit.ts` 内联：用浏览器 `element.matches(selector)` 的真实匹配集，
  按特异性+源序预测每个长手的胜出声明。
- `src/core/corpus-generator.ts` / `preview-data.ts`：固定种子语料与参照生成、修订版 release 派生、
  3600 条三倍负载、空白/单条边界夹具、稀疏 32 与密集 1200 注记数据集。
- `src/core/static-server.ts`：零依赖 Node HTTP 服务，托管 `web/`、`corpus/`、`artifacts/`，
  提供 `GET /api/health`、`GET /api/manifest`、`POST /api/adjudicate`（按批次或粘贴 CSS）。
- `src/core/browser-audit.ts`：playwright-core 驱动本机 Chromium（自动探测
  `~/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome` 与
  `/home/liang/.cache/gsb-browser-libs` 的 NSS 库，临时目录重定向到工程 `.tmp/`），
  完成计算样式一致率、CPU 4× 节流+软件渲染下的首屏 p95、裁定台 UI 自动化与截图。
- `src/cli/`：`generate`、`build-view`、`serve`、`check-reference`、`benchmark`、`measure-once`、`acceptance`。
- `scripts/run-acceptance.sh`、`scripts/measure-performance.mjs`（独立进程 11 次采样与三倍倍数）。
- `web/`：`index.html` + `console.js/css` 裁定台；`preview.html` + `preview.js/css` 同源注记预览与探针台。
- `tests/core.test.ts`：转义、位置、归一、简写、变量、整批分类、参照比对、分词 9 个测试。

## 裁定口径与原因类别

每条声明输出：编号、选择器、`{line,column,offset,endOffset}` 位置、原文 `rawText`（始终保留，
替换后取值只出现在 `normalizedValue/resolution.resolved`）、归一属性名 `name`、归一取值 `normalizedValue`、
是否含转义、展开子属性（含 `won` 层叠结果）、变量解析步骤 `trace`、层叠归属 `cascade`、
生效状态、原因码/中文类别/明细、逐条修订建议、参照覆盖标记、绘制代价权重。

未生效原因码（四类必备原因严格区分，另含若干边界类别）：

| 原因码 | 含义 | base 批次条数 |
| --- | --- | --- |
| `property-name-escape` | 属性名含 CSS 转义且解码后无法归入契约属性（含残缺转义） | 5 |
| `unit-out-of-range` | 非法单位、未知单位或取值/关键字超出注记契约区间 | 12 |
| `duplicate-covered` | 被同规则内后续同类声明或后续简写展开值覆盖（含重复链归因到最终胜出者） | 13 |
| `var-fallback-missing` | `var()` 引用的自定义属性未定义且未提供回退（含链式缺失） | 5 |
| `invalid-value` | 颜色/阴影/变换等分量语法无法解析 | 4 |
| `empty-value` | 取值为空或仅空白（`color:`、`font-size:   `） | 2 |
| `unknown-property` | 无转义的未登记属性 | 1 |
| `syntax-error` | 缺少未转义冒号等残缺声明 | 1 |

base 批次合计 1200 条：生效 1157、未生效 43；参照覆盖 1190 条且**逐字段零差异**，
另有 10 条参照未覆盖声明（`D0270…D1143`）在报告与控制台单列，不计入一致率分母。
按业务口径，参照覆盖集合中「应未生效却判生效」= 0，「合法却误判未生效」= 0（上限 2）。

## 追溯与层叠归属

- 170 条发生简写展开或变量替换的声明全部带有 `trace`：简写步骤给出子属性名与本声明编号；
  变量步骤给出变量名、定义所在自定义属性声明编号（如 `--elevation-size → D0011`）、回退步骤以引用声明自身为来源；
  链式替换（`--halo-color-chain: var(--halo,…)` 与 `text-shadow: … var(--halo-color-chain)`）给出完整来源链。
  追溯缺失 0、悬空来源编号 0。
- 规则内重复声明按源序与「最后一个可采纳绑定」归因：非法声明不参与覆盖（与浏览器丢弃非法声明一致）；
  后出现的合法重复/简写展开覆盖先前声明，被覆盖条目记录 `winnerId` 与 `coverKind`
  （`exact-repeat` / `shorthand-expansion`）。
- 预览对账额外做跨规则层叠：对每个探针元素用真实 `element.matches` 取得匹配规则集，
  按特异性（ID/类/属性/伪类/元素）+ 源序预测每个长手的最终胜出声明，再与 `getComputedStyle` 归一比较。

## 同一份样式表（需求 8）

base/release 各自是一份独立样式表版本，互不混入：

`corpus/sheets/style-sheet-<id>.css`（裁定解析对象）
→ 批次 JSON 记录同一 SHA-256 与逐条位置；
`build-view` 把**字节拷贝**到 `web/sheets/<sheetId>.css` 供预览 `<link>` 加载；
验收闸门 `same-stylesheet-correspondence` 校验三处哈希一致且 CSS 解析声明序列与批次条目逐条相等。
Chromium 审计每次只加载与所裁定结果同名的 sheet（base 审计用 base 结果+base 预览，release 同理）。
仅空白批次结论为 `inconclusive`，粘贴文本模式不挂载参照、不产生下发结论，预览链接自动禁用。

## 实测门限对照（最近一次 `run-acceptance.sh` 官方运行）

| 验收项 | 门限 | 实测 | 结果 |
| --- | --- | --- | --- |
| 归一属性名/取值与独立参照逐条一致 | 不一致 0 | base 覆盖 1190 条全部一致；release 1186 条全部一致 | PASS |
| 非法/越界/覆盖条目误放生效 | 0 | 0 | PASS |
| 合法声明误判未生效 | ≤ 2 | 0 | PASS |
| 四类原因可区分且带位置 | 全部具备 | 43 条未生效均有类别+行列+偏移，区间回切原文 0 不一致 | PASS |
| 替换追溯 | 无法追溯 0 | 170 条替换声明，缺失 0 | PASS |
| 生效声明↔Chromium 一致率 | ≥ 99.5% | release 绑定 1932/1932=100%、声明 1168/1168=100%；base 1882/1882=100% | PASS |
| 密集首屏绘制 p95（CPU 4× 节流、软件渲染、1366×768，21 次） | ≤ 1500 ms | release p95=260.3 ms，max=311.6 ms | PASS |
| 单条裁定 p95 / max（base 1200，预热+GC，3 轮 3600 样本） | p95 ≤ 1.2 ms，max ≤ 8 ms | p95=0.0091 ms，max=0.30 ms | PASS |
| 裁定进程峰值 RSS | ≤ 256 MiB | 58.75 MiB | PASS |
| 三倍 3600 条绝对 p95/max/RSS | 同上限 | p95=0.0037 ms，max=0.55 ms，RSS=69.61 MiB | PASS |
| 三倍/基准 p95 增幅、RSS 增幅 | 各 ≤ 1.5× | 0.50×、1.232×（独立进程 11 次采样中位数/峰值） | PASS |
| 裁定台 UI | 台账/筛选/抽屉/结论切换可用、页面错误 0 | 1200 行、原因筛选 12 行、抽屉打开、release 绿牌 | PASS |

截图见 `artifacts/screenshots/`：`console-base.png`（base「需要修订」台账）、
`console-drawer.png`（D0065 越界单位详情与修订建议）、`console-release.png`（release「可批量下发」）、
`preview-dense.png`（1200 注记密集档）、`preview-sparse.png`、`preview-base-dense.png`。

## 接入真实批次与参照

批次 JSON schema 见 `src/core/types.ts` 的 `StyleBatchFile`（`schema: 'map-label-style-batch-v1'`，
条目含 `id/selector/text/line/column/offset/endOffset`）；参照 schema 为 `StyleReferenceFile`
（每条 `id/name/value/status/reasonCode/expansions/traceVariables/traceSourceIds/coveredBy`）。
把真实批次放到 `corpus/batches/style-batch-base.json`、参照放到 `corpus/references/style-reference-base.json`
后运行 `npx tsx src/cli/check-reference.ts --batch=base` 即可得到零差异对账与
`artifacts/reference-comparison-base.json`；也可在裁定台「粘贴样式文本裁定」中直接粘贴 CSS
（走 `POST /api/adjudicate {css}`，由 `adjudicateSheetText` 解析真实样式文本并计算位置）。

## 环境说明

- Node.js v20.19.5、TypeScript 5.9.2、tsx 4.20.6、playwright-core 1.65.2（浏览器使用本机已缓存的
  Chromium for Testing 159 / `chromium-1255`，并通过 `LD_LIBRARY_PATH=/home/liang/.cache/gsb-browser-libs/...`
  补齐 nss/nspr 库；CJK 字体使用 `~/.local/share/fonts` 的 Noto Sans/Serif SC 与文泉驿）。
- 共享机器 `/tmp` 可能被其他任务写满；`browser-audit.ts` 会把 Playwright/Chromium 的 `TMPDIR`
  重定向到工程内 `.tmp/`（已 gitignore），`run-acceptance.sh` 也会导出该变量。
- 性能数字随机器负载波动，但所有门限均有数量级余量；验收脚本使用固定种子与固定采样口径，
  报告 JSON 保留全部原始样本与闸门明细便于复核。
