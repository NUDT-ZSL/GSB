# 复合材料纤维检索平台 —— 离线首批曝光组件

本机离线运行的 Python 组件：从纤维材料文本抽取纤维种类 / 牌号 / 形态修饰并归一到
纤维层级标签树；用人工构造跨模态相似度向量 + 牌号家族平滑先验算初检分；在每批探索
预算内按 **UCB + 层级覆盖缺口加权** 选择先验曝光材料；逐批持久化预算账目、层级曝光
集合与版本化覆盖快照；对连续未覆盖层级做双因归因；固定种子样本生成器与独立验收脚本
保证所有结果可复算、可重跑一致。

- 运行环境：Linux（WSL Ubuntu）/ macOS，Python 3.10+（开发验证于 Python 3.14 + NumPy 2.5）
- 依赖：仅 `numpy`；`sqlite3` 为 Python 标准库（底层 SQLite 3.46）
- 无外部服务、无网络账号、无真实数据依赖

## 快速开始

```bash
cd fiber_platform
bash setup.sh                 # 检查 Python/sqlite3，必要时安装 numpy
python3 run_demo.py           # 固定种子生成 data/ 样本 -> 运行 4 个场景 16 个批次 -> output/
python3 verify.py             # 独立复算 + 25 项验收检查（退出码 0 即全部通过）
python3 -m unittest discover -s tests -p 'test_*.py' -v   # 14 个单元/集成测试
```

`run_demo.py` 每次以种子 `20261208` 重新生成完全一致的 `data/`，并重置
`output/fiber_platform.db` 与报告（台账版本回到 v1）。`verify.py` 会自行刷新
交付 `output/`，并在临时目录中额外验证重跑一致性与版本失效。

## 目录结构

```
fiber_platform/
├── run_demo.py              # 一键演示入口（生成 + 管线 + 报告）
├── verify.py                # 验收 harness：独立复算/回放/对账/边界/重跑/版本
├── setup.sh / requirements.txt
├── README.md
├── fiberplatform/
│   ├── taxonomy.py           # 层级标签树(20节点/13细类)、同义词表、21个牌号家族、文本抽取
│   ├── codes.py              # 业务拒绝码与原因码常量
│   ├── sample_generator.py   # 固定种子样本生成器（材料/查询/向量/历史/异常/场景）
│   ├── scoring.py            # 加权统计距离相似度 + 家族平滑先验 -> 初检分
│   ├── selection.py          # 输入校验、UCB+覆盖缺口贪心选择、竞争位补位
│   ├── attribution.py        # 连续未覆盖层级归因（分数门槛 / 预算耗尽）
│   ├── storage.py            # SQLite 账目/条目/异常/曝光集合/快照/归因 + 版本视图
│   ├── reports.py            # JSON / CSV / Markdown 报告导出
│   ├── pipeline.py           # 端到端编排（含纯初检分基线对照）
│   └── cli.py                # generate/run/ledger/entries/coverage/exposures/...
├── tests/test_core.py        # unittest 套件
├── data/                     # 生成的样本文件（随仓库保留，可随时重建）
└── output/                   # 运行产物：报告 CSV/JSON/MD + fiber_platform.db + verification_report.json
```

## 业务模型与算法规格

### 1. 文本抽取与层级归一（`taxonomy.py`）

- 标签树：根 `ROOT 增强纤维` → 6 个大类（碳纤维/芳纶/玄武岩/超高分子量聚乙烯/
  玻璃纤维/PBO）→ 13 个牌号层级细类（如 `CARBON_PAN_HS`、`ARAMID_PARA`、
  `BASALT_CONT`、`BASALT_CHOP`、`UHMWPE_HM`、`GLASS_C`）。
- 同义词表覆盖中文词、英文词、品牌名（东丽/杜邦 Kevlar/Nomex/Dyneema/Spectra/
  Zylon 等）与缩写；最长优先正则扫描，拉丁词面带边界约束。
- 牌号家族目录把牌号正则（`T700SC-12K`、`Kevlar 49`、`BCF17-4800`、`Dyneema SK75`
  等 21 个家族）映射到家族与规范细类；多家族命中时按“匹配跨度最长 + 与文本纤维
  证据节点一致”裁决（正确区分 `T700SC` 高强系与 `T700S-48K` 大丝束）。
- 层级裁决为加权证据投票：细类纤维词每次 +1.0、大类词 +0.25、牌号家族规范节点 +3.0；
  平局按层级深度与树顺序确定性裁决。
- 输出每个材料的层级路径 `path`、`path_ids`、`leaf_node_id/top_node_id`、
  `family_id`、命中原始词项 `hit_terms`、牌号代号 `grade_codes`、形态修饰
  （连续长丝/短切/粗纱/织物/毡/预浸料/丝束 `12K`/`2400tex` 等）与未命中词
  `unmatched_terms`；无法归一者 `normalized=false, pending_annotation=true`。

样本中 57 个主材料的抽取节点与家族与内嵌真值 **57/57 完全一致**（`verify.py` 强制核对）。

### 2. 初检分（`scoring.py`，常量集中声明并写入 `data/manifest.json`）

维度顺序固定为 6 个跨模态维度：拉伸强度 / 模量 / 轻量化 / 耐温 / 韧性 / 成本可得性，
权重 `W=(0.25,0.20,0.15,0.15,0.15,0.10)`（和为 1）。

- 加权统计距离（加权欧氏）：`D = sqrt(Σ_d W_d (m_d - q_d)^2)`，坐标在 [0,1] 故 `D∈[0,1]`；
  相似度 `sim = clip(1 - D, 0, 1)`。报告逐维度给出差值与 `W_d·Δ²` 距离分项。
- 牌号家族先验：用同家族历史材料的层级计数做拉普拉斯平滑（α=1，词表为 13 个细类）：
  `prior(f,n) = (count_f(n)+α) / (N_f + α·13)`；输出 `family_sample_count=N_f`
  与完整分布。
- 初检分：`score = 0.70·sim + 0.30·prior`，两个加权分项 `similarity_component`、
  `prior_component` 与总分一并输出。

### 3. 批次选择（`selection.py`）

每批配置 `budget`（探索额度，每个探索材料消耗 1）与 `display_slots`（展示位总数）。

- 校验闸门按顺序处理：缺 `material_id` → `E_MISSING_ID`；合并文本空白 → `E_EMPTY_TEXT`；
  人工标签非法 → `E_HIERARCHY_LABEL_INVALID`；文本无法归一 → `E_HIERARCHY_MISSING`；
  仅归一到大类且牌号无法归一家族 → `E_GRADE_UNRESOLVED`（有人工细类标签可补救）。
  单材料异常只写异常清单，不中断整批。
- 预算闸门：`budget<0` → `E_BUDGET_NEGATIVE`；`budget==0` → `E_BUDGET_ZERO`；
  批次状态 `REJECTED`，仍写 `batch_ledger` 与异常账目。
- 探索贪心（正式策略 `ucb_gap`）：
  - 仅 `pulls(m) < SATURATION_PULLS(=3)` 的未充分曝光材料可消耗探索预算；
  - `ucb(m) = score(m) + UCB_C/√(1+pulls(m))`，`UCB_C=0.20`（无点击反馈时的
    曝光计数上置信界奖金，零曝光奖金最大）；
  - 层级缺口 `gap(n) = 1 - (该层级已曝光不同材料数 + 本批已选数)/层级候选数`；
  - 优先级 `priority = ucb + GAP_LAMBDA(=0.80)·gap`，每步取最大（平局依次比
    初检分、`material_id`），选后实时更新缺口；同材料批次内不重复。
- 剩余展示位由全部本批未入选材料按初检分降序竞争（`slot_kind=score_competition`，
  `amount=0`，不耗探索预算）；已充分曝光材料只能走这条路径。
- 每条清单带 `is_exploration`、`slot_kind`、`environment="local_offline"`、分数/UCB/
  缺口/优先级与批次 `budget_remaining`。

### 4. 账目与覆盖曲线（`storage.py` + `reports.py`）

- SQLite 表：`runs`（台账版本/种子/配置哈希）、`batch_ledger`（批次头）、
  `ledger_entries`（逐项曝光与金额）、`exceptions`、`exposure_members`
  （按 `版本+场景+层级+材料` 维护已曝光集合与次数）、`coverage_snapshot`
  （每批次×每节点的候选数/去重曝光数/本批曝光数/覆盖率/连续未覆盖批数）、
  `attribution`、`snapshot_versions` 与视图 `v_current_coverage` / `v_stale_coverage`。
- 对账恒等式（`verify.py` 用裸 sqlite3 独立核对）：
  `Σ ledger_entries.amount = batch_ledger.budget_consumed`；
  `COUNT(entries) = item_count`；`SUM(is_exploration)=exploration_count`；
  `budget_remaining = budget_total - budget_consumed`；DB 条目顺序与 `batch_lists.json` 逐项一致。
- 覆盖曲线按场景×层级给出每批点；已曝光集合只增不减。

### 5. 归因（`attribution.py`）

对连续未覆盖达到 `MIN_UNCOVERED_STREAK=2` 的层级，取该层级候选最高/平均初检分与
门槛 `SCORE_ENTRY_GATE=0.60`，并回看窗口批次预算：

- `LOW_SCORE_BELOW_GATE`：层级最高初检分仍低于门槛 → 建议 `SUPPLEMENT_ANNOTATION`
  （补人工标注、复核构造向量/同义词、评估门槛或定向查询）。
- `BUDGET_EXHAUSTED`：最高分明细达门槛且窗口内批次 `remaining=0/consumed=budget`
  → 建议 `ADD_BUDGET`（追加预算或提高缺口权重）。
- 每行附证据 JSON（窗口批次、耗尽批次、最佳材料及其起始排名、探索位数）。

## 内置场景（`data/batch_scenarios.json`，种子生成）

| 场景 | 批次 | 目的 | 结果要点（本次种子） |
| --- | --- | --- | --- |
| `MAIN` | 6 批，预算 10/10/8/8/6/6，位 16/16/14/14/12/12 | 正式 UCB+缺口策略 | 第 2 批结束 13 个细类全部覆盖；玄武岩连续/短切、UHMWPE、C 玻璃均在早期出现 |
| `TIGHT` | 6 批×预算 1、位 3 | 预算边界 + 两类归因 | 末端 7 个细类未覆盖：`GLASS_C/GLASS_E/BASALT_CHOP` 判分数门槛；`BASALT_CONT/UHMWPE_HM/GLASS_S/CARBON_PAN_LT/ARAMID_META` 判预算耗尽 |
| `BUDGET_EDGE` | 预算 0 / -3 / 2 | 零负预算拒绝与极小正预算 | `EDGE-B00→E_BUDGET_ZERO`、`EDGE-BN1→E_BUDGET_NEGATIVE` 落账；`EDGE-B01` 消耗 2 余 0 |
| `INGEST_FAULTS` | 1 批预算 8、位 24，池含 5 条异常记录 | 单材料异常不中断 | 5 个预期业务码全部入 `exceptions`，57 个好材料照常选出 24 条清单 |

另有 `baseline_comparison.json`：同 MAIN 配置下“只按初检分”的旧策略对照，
6 批后仅覆盖 4 个热门细类、9 个细类零覆盖，复现“碳纤维/芳纶热门牌号垄断、
玄武岩/UHMWPE 连续缺席”的原始问题，反衬缺口加权策略的覆盖改善。

## 样本文件（`data/`，种子 `20261208`）

- `materials.json`：57 条材料（名称/牌号/供应商描述/可选 `manual_label`），
  每条内嵌 `truth.node_id/path_ids/family_id` 作为核对真值；
- `query_intents.json`：4 个查询意图与人工构造目标向量（航空高强碳 / 防护芳纶 /
  基础设施玄武岩 / 缆绳 UHMWPE）；
- `similarity_vectors.json`：57 条人工构造跨模态向量（节点画像中心 + 固定种子噪声）；
- `history_materials.json`：21 个家族共约 280 条历史材料及层级分布标签（先验输入）；
- `edge_cases.json`：5 条异常输入及 `expect_code`；
- `batch_scenarios.json`：上述 4 场景 16 批次配置；
- `taxonomy.json` / `manifest.json`：标签树快照与全部算法常量（复现契约）。

重复运行 `python3 -m fiberplatform.sample_generator`（或 `run_demo.py`）得到逐文件
相同的 JSON；`verify.py` 在两个临时目录双生成比对并做整管线重跑一致性比对。

## 运营员查询（CLI 读 SQLite）

```bash
python3 -m fiberplatform.cli ledger --batch MAIN-B01 -v   # 批次账目+实时对账
python3 -m fiberplatform.cli entries --batch TIGHT-B06    # 批次逐项清单
python3 -m fiberplatform.cli coverage --node BASALT_CONT --scenario MAIN
python3 -m fiberplatform.cli exposures --node UHMWPE_HM --scenario MAIN
python3 -m fiberplatform.cli attribution --scenario TIGHT --final
python3 -m fiberplatform.cli exceptions
python3 -m fiberplatform.cli stale                        # 版本变化后识别旧快照
# 同库重跑（台账版本 +1，旧快照进入 v_stale_coverage）：
python3 -m fiberplatform.cli run --no-reset
```

## 验收与复算

`python3 verify.py` 当前结果：**25/25 通过，退出码 0**，并写出
`output/verification_report.json`。覆盖：生成器双目录一致；常量契约；抽取 57/57 真值；
纯 Python 独立重算初检分/相似度/先验（容差 1e-9）与排序；构造向量-查询语义吻合；
独立贪心回放逐批复现探索顺序、完整清单、预算与全部覆盖曲线；批次内去重与标记齐全；
裸 sqlite3 账目-清单对账；快照完整性；7 类业务码；边界预算；覆盖单调性；双因归因；
MAIN 全覆盖与基线 9 零覆盖；两次全新重跑业务 JSON 与 SQLite 表内容一致；同库两版本
快照替换与旧版失效识别。`python3 -m unittest discover -s tests` 另含 14 个测试。

## 设计说明与边界

- 全部随机数使用 `numpy.random.default_rng(seed)` 的独立流，管线选择本身无随机性，
  平局用 ID 确定性裁决，因此同种子结果可逐字节级复现业务数据。
- `data/` 与 `output/` 已作为本次交付产物保留在工作区；删除后运行 `run_demo.py`
  可完整重建。SQLite 为单文件 `output/fiber_platform.db`，无需服务。
- 业务码稳定不变：`E_EMPTY_TEXT / E_MISSING_ID / E_GRADE_UNRESOLVED /
  E_HIERARCHY_MISSING / E_HIERARCHY_LABEL_INVALID / E_BUDGET_ZERO /
  E_BUDGET_NEGATIVE`（另有 `E_UNKNOWN_QUERY` 预留）。
