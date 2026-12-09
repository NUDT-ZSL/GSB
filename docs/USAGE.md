# 果园物候序列训练 · 检查点恢复计权审计

仅依赖 NumPy 与 Python 标准库，单机单进程运行；数据集、恢复位置、分片方案、
权重偏斜档位全部由固定种子派生，连续训练参考与检查点恢复共用同一确定性引擎。

## 目录结构

- `orchard_phenology/config.py`：固定配置（窗口容量、4 个检查点、2 种分片、2 个权重档位、全部阈值）。
- `orchard_phenology/dataset.py`：固定种子物候序列数据集，含地块/树体/逐周观测、有效观测与补齐段、唯一标识、重复权重、分片排列与持久化。
- `orchard_phenology/model.py`：小型 Elman RNN、手写 BPTT、确定性加权归并与 SGD 更新。
- `orchard_phenology/engine.py`：累积窗口推进、检查点保存/恢复、计权账目与归并记录。
- `orchard_phenology/naive_resume.py`：两类有缺陷恢复（丢未满窗口 / 偏移回退重放），仅用于反向验证审计有效性。
- `orchard_phenology/metrics.py`：计权账目、逐参数相对偏差、首个越界标识、加权统计量。
- `orchard_phenology/persistence.py`：账目/偏差表/归并记录/摘要跨会话留存，及地块修订标红回看。
- `orchard_phenology/runner.py`：16 组合全量审计、性能与内存测量、三次复跑一致性。
- `orchard_phenology/cli.py`：命令行入口。
- `tests/test_pipeline.py`：含 BPTT 有限差分校验、16 个恢复组合参数化在内的 23 个测试用例。

## 固定口径

- 检查点（4 个，含 2 个未满窗口）：`cp_full_early@128`、`cp_partial_mid@300`、
  `cp_full_late@512`、`cp_partial_late@700`。
- 分片（2 种）：`block_shuffle`（分块乱序）、`interleave`（步长交织乱序）。
- 权重档位（2 档）：`balanced`（稀有占比约 0.38）、`skewed`（稀有占比约 0.64，>0.60）。
- 组合数：2 档位 × 2 分片 × 4 检查点 = 16，各组合单独判定。
- 计权口径：声明权重为整数 `w` 的样本在轮次流中出现 `w` 次，账户按每次出现
  逐次 +1；归并按 `(sample_id, stream_offset)` 升序，重复标识也能唯一对齐。
- 检查点保存“已消费偏移 + 未满窗口内容 + 参数 + 已完成更新 + 整轮账目与归并记录”，
  恢复后从下一偏移继续，未满窗口既不重复也不丢失。

## 运行

```bash
# 全量审计（生成 artifacts/runs）
python3 -m orchard_phenology.cli report --out artifacts/runs

# 按地块/周次回看某次恢复的归并来源
python3 -m orchard_phenology.cli lookup --out artifacts/runs \
  --combo skewed__interleave__cp_partial_mid --plot 3 --week 10

# 模拟地块训练后修订，验证结论被标记 needs_recheck
python3 -m orchard_phenology.cli revise --out artifacts/runs \
  --combo skewed__interleave__cp_partial_mid --plot 3

# 跨会话重载数据集并校验版本一致
python3 -m orchard_phenology.cli verify --out artifacts/runs

# 测试
python3 -m pytest tests/ -q
```

## 判定阈值与产物

- 计权一致比例 ≥ 0.999，且重复计入集合、从未计入集合均为空。
- 逐参数相对偏差 ≤ 1e-5 的参数比例 ≥ 0.995，并记录首个越界参数标识（本实现恢复与参考逐位一致，越界标识为空）。
- 偏斜档位加权统计量逐项偏差 ≤ 1e-4，高权重样本错配数为 0。
- 未满窗口恢复的尾批计数与优化器更新次数差异为 0。
- 三次复跑账目/偏差表/首个越界字段差异为 0；耗时比 ≤ 1.3、峰值内存比 ≤ 1.6，同轮同时测量。
- 产物：每组合 `accounting.csv`、`merge_records.csv`、`param_diffs.csv/.npy`、`summary.json`，
  顶层 `audit_report.json`，数据集 `dataset/dataset.npz` 与 `dataset_meta.json`。
- 回看时若地块修订哈希变化，返回 `needs_recheck=true` 并提示重核，不静默沿用旧结果。
