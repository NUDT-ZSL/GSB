# 水表读数多列统计与分区裁剪分析 — 解决方案说明

本目录是对 `README.md` 任务书的完整实现：在 SQLite 中保存住户水表读数、检定记录与抄表批次，
完成「确定性样本生成 → 列间相关分析 → 强相关列对多列统计 → 联合选择率估算与分区裁剪
→ 逐条扫描对账 → 偏差驱动的选择性重建与收敛核对 → 独立核算 → 原子快照留痕」全链路。

## 环境

- Linux（WSL Ubuntu）/ Python 3.10+（开发验证：Python 3.14.4）
- 依赖：`numpy`（矩阵/相关计算）；SQLite 访问使用标准库 `sqlite3`（验证版本 3.46.1）
- 安装：`python3 -m pip install -r requirements.txt`（当前环境 `numpy 2.5.5` 已就绪）
- 测试可选 `pytest`，也可直接用标准库 `unittest`

## 一键运行

```bash
# 1) 运行确定性样本生成器入口（固定种子 42，产出 data/water_meters.db 与 output/queries.json）
python run_pipeline.py generate

# 2) 主估算与对账命令：相关矩阵 → 统计 v1 → 估算/对账 → 选择性重建 v2 → 重估/对账 → 快照
python run_pipeline.py estimate            # 默认会重新生成样本；加 --no-regenerate 复用已有 DB

# 3) 独立于主路径的联合选择率核算（只读 output/stats_objects.json + queries + estimates_final）
python run_pipeline.py audit                 # 不一致时退出码 2

# 或一条命令跑完 1+2+3
python run_pipeline.py all

# 验收脚本：23 项不变量核对 + 确定性复算 + 独立核算重跑 + unittest 套件
python verify.py

# 单元/集成测试
python -m unittest discover -s tests -v      # 或 pytest tests -q
```

也可使用包入口 `python -m waterstat.cli <generate|estimate|audit|all>`，
生成器自身参数：`python -m waterstat.generator --seed 42 --n-rows 21600 ...`。

## 目录与产物

- `waterstat/config.py`：种子、规模、强相关阈值 `0.6`、偏差阈值 `0.25`、v1/v2 统计画像与路径
- `waterstat/generator.py`：确定性生成器（固定整数种子 + `random.Random`，逐行可复现）
- `waterstat/predicate.py` / `db.py`：谓词求值、月度分区编号、SQLite 流式读取
- `waterstat/correlation.py`：Pearson、Cramér's V（SQL 流式列联表 + 增量卡方，限制 Python 内存）、
  连续值分箱 Cramér's V 与相关比 η；输出 5×5 矩阵、按 `|系数|` 排序的列对清单与强相关标记
- `waterstat/histograms.py`：单列类别频度与数值桶直方图（回退路径使用）
- `waterstat/multicol.py`：多列统计对象（联合频度、桶边界、每桶行数、字典序秩压缩、
  内存预算与可复现低频合并近似桶、联合选择率/桶内插值/回退修正）
- `waterstat/estimator.py`：主估算路径（选择覆盖谓词最多的统计对象，组合检定单列选择率，
  输出估计选择率、命中分区清单与行数估计及完整追溯轨迹）
- `waterstat/reconcile.py`：不使用统计对象的逐条全表扫描对账（真实行数、H+B 真实分区、
  相对偏差、裁剪错位清单、与生成器内嵌真值核对）
- `waterstat/rebuild.py`：偏差清单 → 受影响列对 → v2 画像重建（版本 +1），其余对象原样保留；
  前后对比与收敛结论（首个超限转未超限、仍超限数、列对级偏差）
- `waterstat/audit.py`：独立核算实现，仅按统计对象联合频度与桶边界规则复算并逐查询比对
- `waterstat/snapshot.py`：同目录临时文件 + `fsync` + `os.replace` 的快照整体原子替换，
  替换前识别统计对象版本号变化
- `waterstat/pipeline.py` / `cli.py` / `run_pipeline.py`：编排与命令入口
- `tests/test_waterstat.py`：11 个测试（确定性、相关度量、合并可复现、细桶精确性、
  端到端收敛、审计篡改检出、快照版本识别）
- `data/water_meters.db`：SQLite 库（`readings` 五列 + `household_dim` /
  `partition_registry` / `query_specs` / `generation_meta` 及索引）
- `output/`：`correlation_matrix.json`、`column_pairs.json`、`histograms.json`、
  `stats_objects_v1.json`、`stats_objects.json`(最终)、`estimates_v1/final.json`、
  `reconciliation_v1/final.json`、`deviation_list_v1.json`、`rebuild_comparison.json`、
  `audit_report.json`、`run_summary.json`、`pipeline_report.md`、`queries.json`
- `snapshots/snapshot.json`：唯一快照文件，每次运行先写 v1 阶段快照再整体替换为最终快照，
  最终快照内含矩阵、v1+v2 全部统计对象、两阶段估计/对账、偏差清单、重建对比与审计报告

## 样本与关联设计（种子 42，默认参数）

- 21600 条读数、360 个住户、12 个月度抄表批次（`batch_no=1..12`，分区 `P2024-01..P2024-12`）、
  24 条多条件查询；读数五列：`household_code`、`meter_id`、`batch_no`、`reading`、
  `inspection_result`（PASS/FAIL/PENDING）。
- 每个住户有确定性「亲和批次」；每行以预设偏斜强度 `skew=0.90` 落在亲和批次，
  否则在 12 个批次均匀抽取——这使住户编码与抄表批次强相关，而单列独立性会严重误估。
- 查询按确定性分层轮转：`full_range`（全年范围）、`edge_cut`（亲和月恰为粗桶末月的单月范围，
  专门暴露 4 粗桶线性插值失真）、`affinity_window`（亲和月附近窗口）、`tail_window`
  （远离亲和月的低频单元，触发预算合并/回退）、`inspection_broad`（含亲和月的宽范围 +
  FAIL/PENDING 等值）、`random_mix`（种子派生随机范围）。
- 生成时即在内存中计算每条查询的 `embedded_true_rows` / `embedded_true_partitions` /
  `embedded_hb_rows` 并写入 `query_specs`，供验收时与逐条扫描对账互证。

## 关键口径

- **相关方法**：数值×数值（`batch_no`,`reading`）用 Pearson（NumPy）；类别×类别
  （`household_code`,`meter_id`,`inspection_result`）用 Cramér's V，列联单元由
  `GROUP BY` 流式拉取、增量累计卡方，Python 侧只保留边际字典与 4096 行拉取批次；
  混合对中 `batch_no` 作为离散批次编码直接算 Cramér's V（H×B 的主指标），
  连续 `reading` 先等宽分箱再算 Cramér's V 并附相关比 η。
- **多列统计对象**：类别主列按字典序排序并压缩为秩；数值列桶边界为整数月半开区间
  （v1=4 个粗桶 `[1,4)[4,7)[7,10)[10,13)`，v2=12 个按月桶）；联合频度为
  `[类别秩, 桶号, 计数]` 确定性排序稀疏表；每桶记录 `row_count` 与 `partition_ids`。
- **内存预算与近似合并**：预算按紧凑编码字节数核算（`compact_core_bytes`）。
  v1 预算 14000 字节、低频阈值计数 ≤3；超预算时候选单元按
  `(计数升序, 类别字典序秩升序, 桶键升序)` 逐格打包进容量 12 的近似桶，
  每合并一格重算字节、达标即停；被合并单元从精确 `joint_freq` 移除并记入
  `approx_groups`（含成员键、合计行数、`rule_id`）。同参数重复构建结果逐字节一致（有测试）。
  默认种子下 H×B v1：1206 个精确单元、紧凑 15763 字节 → 合并 439 个低频单元为 37 个近似桶、
  余 767 精确单元、合并后 13998 字节达标。
- **选择率估算**：精确桶取联合频度并按区间重叠比例做桶内线性插值
  （整数月对齐的 v2 桶重叠因子恒为 1，故列对估计与真实 H+B 行数严格相等）；
  近似桶覆盖部分退回单列直方图（类别频度 × 批次范围频度）并施加相关性修正系数
  `CCF=max(0.1, 1 - corr_gain·V)`（强相关集中场景下对独立性乘积做确定性收缩）；
  相交桶全部近似/类别未覆盖时整对回退。检定结果谓词使用其单列精确频度与列对选择率合取。
- **分区裁剪对账口径**：分区只由分区键（`batch_no`）与强相关维度（`household_code`）决定，
  因此裁剪错位清单以扫描得到的 **H+B 真实分区集合** 为准（`true_hb_partitions`）；
  含检定过滤的全查询结果分区另存 `query_result_partitions`。`missing`=真实有命中但被裁剪掉，
  `extra`=估计保留但真实无 H+B 命中。相对偏差
  `|估计行数-真实行数| / max(真实行数, 1)`，阈值 `0.25`，严格超过列入偏差清单。
- **选择性重建**：仅对 v1 超限查询估算轨迹中实际使用的统计对象 pair 重建
  （本数据集中即 `household_code__batch_no`，v1→v2）；`household_code__meter_id`、
  `meter_id__batch_no` 未被任何查询使用，原样保留 v1（快照中版本号可查）。

## 默认种子（42）实测结果（`python verify.py` 全绿）

- 强相关列对（阈值 0.6）：`household_code__meter_id` V=0.9986、
  `household_code__batch_no` V=0.8717、`meter_id__batch_no` V=0.8696；
  其余列对均低于阈值（`batch_no×reading` Pearson=0.426 等）。
- v1 对账：10/24 查询超偏差阈值（`Q002,Q004,Q008,Q009,Q014,Q015,Q017,Q020,Q021,Q023`），
  13 条存在分区裁剪错位；平均相对偏差 0.2587；列对最大偏差 0.6667（粗桶 1/3 插值特征）。
- 选择性重建 H×B→v2 后：**24/24 查询的 H×B 列对偏差全部为 0**；
  分区错位 13→0；多列统计分区槽位合计 56 = 真实 56（单列范围裁剪为 104，过量唤醒约 1.86 倍）；
  平均端到端相对偏差 0.2587→0.1150；8 条超限转为未超限，**首个为 `Q002`**
  （恢复序列 `Q002,Q004,Q008,Q009,Q014,Q015,Q020,Q021`）。
- 仍超限 2 条：`Q017`(PENDING) 与 `Q023`(FAIL)，二者列对偏差均为 0，
  残余偏差来自未建联合统计的检定结果谓词在小计数切片上的独立性/抽样波动
  （快照 `residual_attribution` 已逐条归因）；这两条被如实保留在偏差清单与重建对比中，
  说明对账不掩盖第三谓词的建模缺口。
- 独立核算：`audit.py` 仅用 v2 统计对象的联合频度与桶边界复算 24 个查询，
  与主路径列对选择率逐查询比对，`24/24` 一致、0 不一致；篡改主路径数值的测试能被审计检出。
- 快照：`snapshots/snapshot.json` 经临时文件 + `os.replace` 整体替换（目录无 `.tmp` 残留），
  替换元数据记录 `household_code__batch_no v1→v2`，并保留 v1 统计对象全文与每查询桶轨迹，
  计量员可按 `query_id` 回看两轮裁剪所依据的 `stats_id/version`、桶边界与逐桶贡献。

## 验收对照

| 任务要求 | 落地与核验 |
| --- | --- |
| 1 确定性五列生成器 + 多条件查询 | `waterstat/generator.py`；同种子两次生成哈希/查询完全一致（测试 + `verify.py`）；DB 与 `queries.json` 可读 |
| 2 相关矩阵/Pearson/Cramér's V/高基数限内存/排序/强标记 | `waterstat/correlation.py`；`output/correlation_matrix.json`、`column_pairs.json`；流式 SQL 列联表 |
| 3 多列统计：联合频度/桶边界/每桶行数/字典序压缩/预算/可复现合并/近似标记 | `waterstat/multicol.py`；`stats_objects_v1.json` 中 H×B 37 个近似组；重复构建字节一致（测试） |
| 4 联合选择率估算 + 插值 + 回退 CCF + 选择率/分区/行数 | `estimator.py` + `multicol.evaluate_pair_range`；`estimates_v1/final.json` 含 `pair_trace` 与分区清单 |
| 5 逐条扫描对账 + 相对偏差 + 错位清单 + 超限标识 | `reconcile.py`；`reconciliation_v1.json`、`deviation_list_v1.json`；与生成器内嵌真值全一致 |
| 6 选择性重建 + 保留未受影响 + 收敛 + 首个恢复/仍超限数 | `rebuild.py`；`rebuild_comparison.json`；Q002 首个恢复、仍超限 Q017/Q023 并归因 |
| 7 快照全量写入 + 整体替换 + 版本变化 + 按查询回看 | `snapshot.py` + `pipeline.py`；`snapshots/snapshot.json`（976KB）含版本元数据与 v1/v2 轨迹 |
| 8 独立核算实现 + 逐查询比对 + 不一致报告对象/谓词 | `waterstat/audit.py`；`output/audit_report.json` 24/24；`python run_pipeline.py audit` |
| 验收总核对 | `python verify.py` → `VERIFY PASS`（23/23）；`python -m unittest discover -s tests` → 11 passed |

## 可调参数

均在 `waterstat/config.py`：`GenConfig`（种子、住户数、批次数、行数、`skew` 偏斜强度、查询数）、
`CorrelationConfig.strong_threshold`、`PipelineConfig.dev_threshold`、
`PROFILE_V1/PROFILE_V2`（桶数、内存预算字节、低频阈值、近似组容量、CCF 增益）。
更换种子或规模后重跑 `python run_pipeline.py all && python verify.py` 即可复现整套结论；
测试使用独立小样本，不依赖默认种子产物。
