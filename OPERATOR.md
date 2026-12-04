# 冰川边界候选多路相似度融合裁决算子

面向冰川遥感多时相边界复核场景的本机可反复运行算子：读取候选清单与多路相似度分数，
完成量纲归一化、权重融合、复合键稳定排序、K 位稳定裁决、分块等价计算、分组统计与
可回看轨迹留痕，并自带固定种子样本、内嵌真值核对与业务码回归测试。

## 1. 环境准备

- Python 3.10 及以上（开发验证环境为 Python 3.14 + NumPy 2.5.5）。
- 依赖仅 NumPy：

```bash
python3 -m pip install -r requirements.txt   # numpy>=1.24
python3 -c "import numpy; print(numpy.__version__)"
```

## 2. 快速开始

```bash
# 一键：按固定种子(20261204)生成样本/配置/真值/异常夹具 -> 全量+分块运算 -> 真值核对 -> 业务码回归
python3 run.py

# 等价包装（自动 cd 到脚本目录）
./run.sh

# 只重新生成样本与配置
python3 run.py generate

# 处理自己的输入文件（单用例或批量）
python3 run.py run -i input/glacier_batch_seed20261204.json
python3 run.py run -i input/single_case_demo.json -o output/my_run -r results/my_run
python3 run.py run -i input/ --chunk-size 4      # 目录批量，并覆盖分块大小

# 运行单元/一致性/业务码测试
python3 run.py test
```

无参数执行 `python3 run.py` 即默认演示流程，成功时退出码为 0，
`output/verification_report.json` 中 `passed=true`（当前样本集 308 项核对全部通过）。

## 3. 输入文件格式

支持三种形态：单用例对象、`{"cases": [...]}` 批量文件、或只含若干 JSON 的目录。

```json
{
  "case_id": "CASE-X01",
  "title": "某冰川复核批次",
  "candidates": [
    {"candidate_id": "CID-X01-0001", "region": "某冰川", "time_pair": "2020-08 vs 2025-08",
     "boundary_feature": "冰舌末端"}
  ],
  "metrics": ["texture", "gradient", "shadow"],
  "metric_labels": {"texture": "纹理相似度", "gradient": "亮度梯度", "shadow": "阴影特征"},
  "scores": {
    "texture":  [97.0, 40.0, 12.0],
    "gradient": [79.0, 40.0,  8.0],
    "shadow":   [86.0, 40.0,  5.0]
  },
  "weights": {"texture": 0.5, "gradient": 0.3, "shadow": 0.2},
  "k": 2,
  "chunk_size": 2
}
```

约束（违反即按业务码终止，不进入计算）：

- `candidates` 非空，`candidate_id` 为非空字符串且全局唯一；
- `metrics` 非空且不重复；`scores` 必须为每一路提供等长数值数组，位置与候选一一对齐；
- `weights` 为按度量名键控的对象（或与 `metrics` 对齐的数组），每个权重为有限非负数，
  且至少一个严格为正；
- `k` 为整数（拒绝布尔值），满足 `1 <= k <= 候选数`；
- `chunk_size` 为正整数。

## 4. 整数业务码（同时作为 CLI 退出码）

| 码 | 名称 | 触发条件 |
| --- | --- | --- |
| 0 | OK | 成功 |
| 2 | INPUT_IO_ERROR | 输入文件/目录不存在或不可读 |
| 3 | JSON_PARSE_ERROR | JSON 语法非法 |
| 4 | SCHEMA_ERROR | 顶层结构/候选/度量/数值类型等结构错误 |
| 10 | MISSING_METRIC_CHANNEL | 缺失某一路相似度分数 |
| 11 | LENGTH_MISMATCH | 某路分数长度与候选数错位 |
| 12 | DUPLICATE_CANDIDATE_ID | 候选标识重复 |
| 13 | INVALID_K | K 非整数、K<1 或 K>候选数 |
| 14 | INVALID_WEIGHTS | 权重缺失/负值/非数值/全零/路数不符 |
| 15 | INVALID_CHUNK_SIZE | 分块大小非正整数 |
| 99 | INTERNAL_ERROR | 未预期内部错误 |

失败时 stderr 打印 `BUSINESS_CODE=<码>` 与中文原因，并在输出目录写 `error_report.json`。
`input/invalid/` 下由程序生成 9 个异常夹具与 `expected_codes.json`，演示流程会用子进程
逐一断言退出码。

## 5. 算法约定（可复算）

- 统计：对每路分数按候选维度计算 `min / max / mean / 总体标准差(ddof=0)`
  （另记录样本标准差 `ddof=1`），以及极差 `range = max - min`。
- 归一化：`norm_i = (x_i - min) / range`，映射到 `[0,1]`；
  当 `range == 0`（退化路）时该路全部候选 `norm = 0.5`，并在 `normalization.json` 的
  `degenerate_metrics` 与每条轨迹的 `normalization_degenerate` 中单列；退化路仍按权重参与融合。
- 融合（权重和为 1 与不为 1 使用同一约定，不做按权重和重缩放）：
  `contrib_{m,i} = weight_m * norm_{m,i}`，`fused_i = Σ_m contrib_{m,i}`
  （`math.fsum` 求和）。因此每个候选的融合分都能由贡献分量精确还原；
  权重和 `W` 仅记录在元数据中，`W≠1` 只给融合分带来全局常数倍，不改变排序与并列关系。
- 排序：复合键 `(-fused, candidate_id 字典序升序)`，Python 稳定排序；
  候选标识唯一，故复合键是全序，重复执行与任意分块切分下顺序完全一致。
- 排名轨迹：每个候选给出 `rank` 与 `delta_from_previous = 上一名 fused - 本候选 fused`
  （第 1 名为 `null`）。
- 截断裁决：取第 `K` 名分数 `T`，找出全部 `fused == T` 的并列候选构成并列区；
  前 `K` 名为入选；并列区中排名 `> K` 者为边界候选（落选）。冲突程度分三档：
  `no_tie`（并列组仅锚点 1 个）、`tie_selected_only`（并列组>1 且全部在 K 内）、
  `tie_truncation`（并列组越过 K/K+1，存在被截断的边界候选）。
  `selection.json` 的 `reason` 为中文裁决书，携带并列候选数量、全部并列 id、
  入选/落选数量与“按 id 字典序定先后、不参考输入/分块顺序”的规则说明。

## 6. 分块路径与全量一致性

当候选数超过 `chunk_size` 时（`run_chunked` 对任意分块都成立）：

1. 按候选顺序切分，每块用 NumPy 收集每路 `min/max/sum/sumsq` 与块内统计；
2. 跨块合并得到全局 min/max/极差与合并标准差，再用同一全局参数归一化各块；
3. 块内按复合键排序并做块内 TopK 预选（记录 `block_topk_ids`）；
4. 对各块有序序列做堆 k-way 归并得到全局排序；同时归并各块 TopK 预选池得到全局 TopK，
   并断言其与全局前 K 一致（`preselection_matches_global_topk`）。

`parity.json` 与 `output/verification_report.json` 逐项比对两条路径的排序顺序、
入选清单、边界清单、并列组、理由、排名、差值以及归一化/贡献/融合数值差；
核对还会用 `chunk_size ∈ {1,2,3,5,7,配置值,N,N+10}` 反复验证。

## 7. 输出产物

默认一键流程（工作区根目录）：

- `input/glacier_batch_seed20261204.json`：12 个固定种子用例（4 种度量组合 ×
  3 种冲突程度，含权重和 1/4、零权重、退化路、多种分块）。
- `input/single_case_demo.json`：单文件路径演示用例。
- `input/invalid/`：业务码夹具与 `expected_codes.json`。
- `results/embedded_truth.json`：独立纯 Python oracle 预计算的逐候选内嵌真值。
- `output/cases/<CASE_ID>/`：每个用例的 `ranking.csv`、`fusion_trajectory.csv`
  （宽表：原始分/归一化/贡献/权重/排名/差值/入选/并列/角色/块号）、
  `normalization.json`（统计与退化路）、`selection.json`（裁决与理由）、
  `chunk_trace.json`（分块与预选轨迹）、`parity.json`（双路径一致性）、
  `case_result.json`（完整机器可读结果）。
- `results/trajectory/<CASE_ID>/<CANDIDATE_ID>.json`：按候选标识单独回看的轨迹；
  同目录 `trajectory_by_id.json`（id→轨迹）与 `index.json`（文件名索引）。
- `output/statistics_grouped.json` / `.csv`：按“度量组合 × 并列冲突程度”分组的
  用例数、并列截断次数、并列发生次数、边界候选总数、并列组最大规模、入选候选数，
  以及入选候选在各路的贡献合计/均值/占融合分比例/单候选平均占比；
  `statistics_grouped.json` 另含按度量组合的汇总。统计直接由轨迹记录聚合，与 CSV/JSON
  轨迹同一数据来源（测试会回读 `trajectory_by_id.json` 重建统计并比对）。
- `output/batch_manifest.json`：批次清单与每用例关键结论、产物路径。
- `output/run_summary.md`：人读运行摘要与贡献分布表。
- `output/verification_report.json`：308 项核对明细（内嵌真值逐候选、多切分一致性、
  重复确定性、轨迹回读、10 个业务码子进程回归）。
- `output/single_case_demo/` 与 `results/single_case_demo/`：单文件 CLI 路径产物。

## 8. 代码结构

```
run.py                     CLI 入口（demo/generate/run/test）
run.sh                     入口包装
requirements.txt
glacier_operator/
  codes.py                 业务码与 CaseValidationError
  validate.py              读取/校验/规范化（单例/批量/目录）
  generate.py              固定种子样本、夹具、内嵌真值生成
  oracle.py                独立纯 Python 真值参考实现
  engine.py                统计/归一化/融合/排序/裁决 + 全量与分块路径 + 一致性比对
  stats.py                 度量组合×冲突程度分组统计
  report.py                JSON/CSV/逐候选轨迹落盘
  pipeline.py              用例/批量编排与摘要
  verify.py                真值核对、多切分/确定性/回读/业务码回归
tests/test_operator.py     11 个 unittest 用例
```

## 9. 验收核对方式

```bash
python3 run.py          # 期望退出码 0，末尾输出“全部核对通过”
python3 run.py test     # 期望 Ran 11 tests ... OK
```

也可直接查看 `output/verification_report.json` 的 `passed` 与 `summary`，
或对照 `results/embedded_truth.json` 中每个候选的 `normalized/contributions/fused_score/rank`
与 `output/cases/<CASE_ID>/fusion_trajectory.csv` 逐列复算。
