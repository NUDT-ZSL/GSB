# 量具重复性诊断内核

本仓库实现一个可在 Linux/WSL 本地反复运行的量具重复性确认内核。输入为
`operator`、`part`、`replicate`、`measurement`（可选 `weight`）的试验记录，
输出重复性占比、置信区间、发布/重测裁决，以及可回看的偏移来源证据和重测范围。

## 统计口径

重复性占比采用平衡/近似平衡设计下的两因子随机效应方差分解：

```text
p_repeatability = sigma_error^2 /
                  (sigma_operator^2 + sigma_part^2 +
                   sigma_interaction^2 + sigma_error^2)
```

点估计始终使用规范化的加权两因子矩估计。以下三项只影响报告分层、重抽探针和
来源证据，不改变发布点估计与区间：

- `grouping_scheme`：`operator`、`part`、`cross`。
- 样本权重口径：权重先按全样本均值归一化，因此全体权重乘以同一常数不改变结果。
- 分层重抽口径：主流程固定使用保留 operator-part 层级的确定性参数聚类重抽。

区间由固定随机流的分层参数 bootstrap 产生；随机流只由原始测量三元结构决定，
不受分组方案、整体权重缩放或重抽口径影响。为覆盖设计噪声，默认在 95% 分位区间
两侧再保留 0.02 的保守裕量。

## 偏移诊断

内核区分三类来源：

- `grouping_offset`：同一批记录相对对齐基线出现操作者-工件单元组均值偏移。
- `weight_scale`：权重列存在共同缩放因子；内核归一化后发布估计不移动。
- `resampling_scheme`：使用了不保留 operator-part 层级的重抽口径（如 `flat`、`cell`）。

分组偏移优先使用 `baseline` 记录做逐 (`operator`, `part`, `replicate`) 对齐，
从而定位到具体的操作者-工件组合。若没有基线，仍可用强单元块统计量发现明显的
组结构偏移；建议在正式发布判定时同时提供干净基线。

每批输出包含：

- `offset.type`、`offset.trigger`、`offset.confidence`；
- `offset.affected_operators`、`offset.affected_parts`、`offset.affected_cells`；
- 按当前分组方案映射的 `offset.affected_strata`；
- `offset.remediation` 给出的重测范围；
- `evidence.signals` 中的检验统计量、阈值和顶部单元证据。

## 边界输入

以下四类输入在估计前即被拒绝，`estimate` 与 `ci` 均为 `null`，并给出
`decision=reject`、`low_confidence=true` 和原因码：

- 空批；
- 仅一个操作者且仅一个工件；
- 每个操作者-工件单元重复次数为 1；
- 声明设计或交叉分层产生空分层。

## 独立参考

`gage_diag/reference.py` 是一个独立代码路径：不导入估计器、诊断器或内核，
只从原始记录重算参考估计、构造自己的参考区间，并用外部传入的重抽真值判断覆盖。
参考路径的估计、覆盖判定和真实偏移类别均不读取诊断主流程的输出或中间结果。

## 使用

```bash
python3 run_diagnostic.py batch.json --with-reference -o report.json
python3 -m gage_diag batch.json
```

输入可为单批对象，或含 `batches` 数组的批量对象：

```json
{
  "batch_id": "line-a-2026-12",
  "records": [
    {"operator": "O1", "part": "P1", "replicate": 1,
     "measurement": 10.1, "weight": 1.0}
  ],
  "config": {
    "grouping_scheme": "cross",
    "resample_scheme": "hierarchical",
    "n_bootstrap": 400,
    "alpha": 0.05
  },
  "baseline": {
    "batch_id": "clean-baseline",
    "records": [],
    "config": {"grouping_scheme": "cross", "resample_scheme": "hierarchical"}
  },
  "truth": {"proportion": 0.30, "offset_type": "grouping"}
}
```

`truth` 只由独立参考/基准脚本读取，诊断内核会忽略该字段。

## 复现验收

```bash
python3 -m unittest discover -s tests -v
python3 -m gage_diag.benchmark --repeats 400 \
  --output artifacts/diagnostic_benchmark.json
```

完整基准覆盖 3 类分组方案、基准/三倍规模批和
`none/grouping/weight/resampling` 四类条件，每个配置独立重抽 400 次，共
9600 次诊断。当前结果为：

| 检查项 | 实测 | 门槛 |
|---|---:|---:|
| 估计与独立参考最大绝对差 | `2.22e-16` | `<= 0.01` |
| 超差批次数 | `0` | `0` |
| 主区间最低配置覆盖率 | `0.925` | `>= 0.90` |
| 主区间平均覆盖率 | `0.9598` | `>= 0.90` |
| 独立参考平均覆盖率 | `0.9605` | 供核对 |
| 三类注入归类命中 | `7200 / 7200` | `>= 90%` |
| 一类判成另一类混淆率 | `0%` | `<= 10%` |
| 基准批诊断中位耗时 | `3.60 ms` | - |
| 三倍规模批诊断中位耗时 | `9.96 ms` | - |
| 耗时增长比 | `2.76x` | `<= 3.5x` |
| 进程峰值 RSS | `63.8 MiB` | `< 384 MiB` |
| 峰值内存增长比 | `1.00x` | `<= 2.0x` |
| 四类边界拒绝 | `4 / 4`，均 `< 5 s` | 全部通过 |
| 同配置逐字段稳定 | 通过 | 通过 |
| 分组/权重/重抽口径不动点 | 通过 | 通过 |
| 分组证据精确单元定位 | `2400 / 2400` | 供核对 |

原始结果保存在：

- `artifacts/diagnostic_benchmark.json`：完整逐配置指标、混淆矩阵、耗时、内存、边界、确定性和证据定位结果。
- `artifacts/reference_ledger.json`：9600 条逐批独立参考记录，含参考估计、参考区间、覆盖判定、诊断估计、诊断覆盖判定和偏移真实类别。
- `artifacts/result.json`：交付摘要。

内存探针在独立进程中运行诊断与独立参考，读取 `resource.getrusage` 的
`ru_maxrss`，因此包含 Python/NumPy 解释器与重抽全流程的峰值常驻内存。
