# 嵌入梯度分块归约算子工作台

面向变长朗读样本的离线算子工作台：固定种子生成变长嵌入索引序列与分块边界，按分块做确定性
重复索引合并、散射累加与固定归约树归约，输出可逐元素核验的梯度账本和 FP16（FP32 累加）
误差分区报告，并以独立的逐条 Gather/Scatter-Add 参考做逐元素核对与归约顺序无关性验证。

仅依赖 NumPy，完全本机离线运行。

## 快速开始

```bash
pip install -r requirements.txt
python3 main.py run --out output/workbench
python3 main.py query --ledger output/workbench --row 7 --chunk C00004
python3 -m unittest discover -s tests -v
```

## 模块

- `embedding_workbench/generator.py`：固定种子变长样本、分块边界与低精度数值分布生成
- `embedding_workbench/chunking.py`：按样本长度切分独立分块，保留空块与单元素块
- `embedding_workbench/merging.py`：块内按索引升序确定性合并及合并次序记录
- `embedding_workbench/reduction.py`：散射累加与由分块数确定的固定归约树
- `embedding_workbench/low_precision.py`：FP16 存储/FP32 累加、饱和与误差分区
- `embedding_workbench/reference.py`：独立逐条 Gather/Scatter-Add 基准
- `embedding_workbench/verification.py`：逐元素比对、跨块隔离与顺序无关性核对
- `embedding_workbench/ledger.py`：结构化账本导出与按行/按块回查

完整说明、验收场景与账本字段见 `docs/USAGE.md`。
