# 嵌入梯度分块归约算子工作台

本机离线运行，仅依赖 NumPy。用固定种子生成变长朗读样本的嵌入索引序列与分块边界，
按分块做确定性的重复索引合并、散射累加与固定归约树归约，并导出可逐元素核验的梯度账本
与 FP16（FP32 累加）误差分区报告。

## 环境准备

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 运行

```bash
# 全流程：生成 -> 分块 -> 合并 -> 归约 -> 参考核对 -> FP16 误差 -> 账本导出
python3 main.py run --out output/workbench

# 调整生成器参数（任意 GeneratorConfig 字段均可覆盖）
python3 main.py run --num_samples 40 --max_length 200 --repeat_prob 0.6 --wide_prob 0.01

# 按嵌入行号 / 分块号回查账本
python3 main.py query --ledger output/workbench --row 7
python3 main.py query --ledger output/workbench --chunk C00004
python3 main.py query --ledger output/workbench --row 7 --chunk C00004

# 单元测试（含全同行、互不重复、跨块重复三类验收样本）
python3 -m unittest discover -s tests -v
```

## 处理流水线

1. `generator.py`：固定种子（独立的索引 RNG 与分块边界 RNG）生成变长样本，强制保留
   空样本与单元素样本；梯度分量默认取小整数保证 FP32 求和可复现，少量“宽尾”整数
   超过 FP16 最大值 65504 以触发饱和。
2. `chunking.py`：按每样本的分块边界切出独立分块，记录样本标识、局部/全局索引范围与
   元素计数；空样本产出空块、单元素样本产出单元素块，均不丢弃。
3. `merging.py`：块内用稳定排序按索引值升序确定性合并，输出计数、参与位置、全局位置、
   合并次序与合并步骤；同块内到达顺序打乱后结果不变，跨块重复索引在本阶段不合并。
4. `reduction.py`：对块内合并结果散射累加得到块偏导，再按由分块数唯一确定的固定成对
   归约树（奇数节点向上 carry）合并为整表 FP32 梯度，并记录每层每节点的中间账目与每行
   参与归约的分块清单。
5. `low_precision.py`：块偏导先 cast 到 FP16 再回到 FP32 累加，最终整表再存为 FP16；
   输出逐行可表示区间（中心值 ± ULP/2）、饱和截断位置、相对 FP32 参考的绝对/相对误差与
   ULP 数，并按 `exact / <=1ULP / <=10ULP / <=1e-3 / <=1e-2 / >1e-2` 分区。
6. `reference.py`：完全独立的逐条 Gather + 顺序 Scatter-Add 参考，不复用主路径任何中间
   结果，附带逐条 gather 日志。
7. `verification.py`：整表梯度与合并计数逐元素比对、跨块隔离检查、样本批次打乱后的归约
   顺序无关性核对（含每次打乱的分块顺序与受影响索引）。

## 可复现性说明

默认梯度为整数且单行总和绝对值小于 2^24，因此主路径（块内规范序求和 + 固定树归约）与
逐条参考（顺序 Scatter-Add）在 FP32 下逐元素完全相等，结论为归约顺序无关。FP16 路径的
偏差全部来自低精度表示与饱和，可在 `fp16_error_by_row.jsonl` 按行定位偏差量级。

## 账本文件

| 文件 | 内容 | 回查键 |
| --- | --- | --- |
| `chunk_inventory.jsonl` | 每块样本标识、索引范围、元素计数、空块标记 | `chunk_id` |
| `merge_records.jsonl` | 每次合并的索引、计数、参与位置/全局位置、先后次序 | `chunk_id` / `embedding_index` |
| `reduction_tree.json` | 由分块数确定的树形（每层节点数与配对） | — |
| `reduction_tree_ledger.jsonl` | 每层每节点成对求和/carry 的中间值 | `level` / `node` |
| `gradient_ledger.jsonl` | 逐行 FP32 梯度与参与归约的分块清单 | `embedding_index` |
| `fp16_error_by_row.jsonl` | 逐行可表示区间、误差、ULP、分区 | `embedding_index` |
| `fp16_error_components.jsonl` | 逐分量误差明细 | `embedding_index` / `component` |
| `fp16_error_summary.json` | 分区计数与全部饱和截断事件 | — |
| `reference_gather_log.jsonl` | 逐条 Gather/Scatter-Add 参考日志 | `sequence_order` |
| `gradient_comparison.json` | 主路径 vs 参考的逐元素不一致清单 | — |
| `merge_count_comparison.json` | 合并计数逐样本逐索引比对 | — |
| `cross_chunk_isolation.json` | 跨块重复索引是否被提前归并 | — |
| `shuffle_invariance.json` | 打乱批次后的顺序无关性结论与分块顺序 | — |
| `shuffle_merge_invariance.json` | 块内到达顺序打乱后的合并稳定性 | — |
| `sample_summary.json` | 样本统计摘要（长度、重复度、宽尾、词频） | — |
| `ledger_index.json` | 全量文件清单与回查指引 | — |
