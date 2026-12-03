# 玻璃熔窑多源时序对比关联系统

纯 Python 3 + NumPy 的离线项目。固定种子规则生成温度、4 维料面纹理和窑压分钟序列，
切分三源片段，训练带投影头的多分支 1D 卷积时序编码器，并通过加权温度对比损失、
难负样本重加权、落盘向量库和查询接口完成异常片段到缺陷记录的关联。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

当前容器已验证 Python 3.14 + NumPy 2.5.5。无需网络、外部数据集或 PyTorch。

## 一键运行

```bash
cd furnace_contrast_pipeline
chmod +x run_pipeline.sh
./run_pipeline.sh
```

结果默认写入工作区 `results/run_main/`，并创建 `results/latest` 软链接。

自动验收会检查固定种子复现、3 轮中断后续训到 8 轮、配置指纹拒绝、业务错误码、
查询重载一致性，以及保存的模型参数能否复现向量库：

```bash
python3 scripts/acceptance_check.py
```

验收报告写入 `../results/acceptance/acceptance_report.json`。

### 数据粒度与尾部规则

- 生成器保留 24 份批次缺陷报告 `batch_defect_reports`，并通过固定种子真值链关联事件与片段。
- 对比学习和查询使用 3 个缺陷类别记录（边部气泡、波纹、结石），向量库保存对应类别原型；
  这与“异常类型决定缺陷类别”的真值粒度一致。
- 事件编号、批次报告编号和类别记录编号均写入 `generator_manifest.json` 与 `segment_manifest.json`。
- `tail_policy=drop` 丢弃窑期末尾不足一个窗口的网格尾段并统计；
  `tail_policy=zero_pad` 保留尾段、右侧补零，归一化后将补零位置置零并统计补零分钟数。

## 命令行

```bash
cd furnace_contrast_pipeline
export PYTHONPATH=.

python3 -m furnace_contrast.cli run \
  --config configs/default.json \
  --output-dir ../results/run_main \
  --epochs 60

python3 -m furnace_contrast.cli query \
  --run-dir ../results/run_main \
  --segment-id SEG-K01-W002 \
  --top-k 10

python3 -m furnace_contrast.cli query \
  --run-dir ../results/run_main \
  --category 边部气泡

python3 -m furnace_contrast.cli resume \
  --run-dir ../results/run_interrupted \
  --target-epochs 60
```

配置错误、缺失配置、检查点指纹不一致等情况向 stderr 输出 `E_` 前缀业务码，
并以非零状态码退出。

## 主要产物

- `generator_manifest.json`：固定种子、`event_rules` 强度范围、生成参数、三类事件、
  3 个类别缺陷记录、24 份批次报告与完整真值映射。
- `sample_statistics.json`、`segment_manifest.json`：样本、切分、通道级归一化和尾部片段统计。
- `fragment_pair_stats.csv`、`pair_statistics.json`：正负对数量、跨窑期负对占比和逐片段配对数。
- `loss_curve.csv`、`training_history.json`：逐轮损失、相似度和重加权前后损失。
- `hard_negative_stats.json`、`hard_negative_curve.csv`：难负类别分布与权重。
- `validation_metrics.json`：命中率、平均排名及按缺陷类别/异常类型分组明细。
- `vector_store/vector_store.npz` 与 `vector_store_metadata.json`：持久化表征向量库。
- `model/encoder_params.npz`、`model/projection_params.npz`、`model/model_params.npz`：模型参数。
- `checkpoints/`：每轮参数、Adam 状态、轮次和配置指纹。
- `query_results.json`、`query_summary.json`：片段查询、类别反向检索和重载一致性检查。
- `run_summary.json`：一次运行的 JSON 结论摘要。

## 实现要点

- 三个源分支分别使用奇数核 1D 卷积、ReLU、全局平均池化和全连接编码，再融合并经过投影头，
  输出 L2 归一化向量；卷积、全连接、归一化与对比损失的前向/反向均由 NumPy 实现。
- 训练使用 Adam、梯度裁剪和确定性初始化；配对图固定且确定性，难负样本按当前余弦相似度每轮选择。
- 同窑期异缺陷难负对使用高权重 `2.5`；跨窑期同缺陷伪负对软权重 `0.25`，
  相似度达到 `0.72` 抑制阈值的难选伪负对权重为 `0`。
- 检查点保存参数、Adam 状态、步数、轮次和配置指纹；指纹不一致时返回
  `E_CHECKPOINT_CONFIG_MISMATCH` 并以退出码 4 拒绝加载。
