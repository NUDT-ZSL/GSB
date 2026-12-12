# 建筑材料构件识别：紧凑自研反向训练链路

本仓库交付一个仅依赖 Python 与 NumPy、可在单进程工位机上运行的构件状态/可回收材料分类训练链路。前向图、自研反向内核、独立数值微分校验、任意分块梯度累积、类别不均衡训练、混淆统计、资源账本和梯度异常归因均已实现。

## 快速开始

```bash
# 默认生成 3 万条现场特征替身数据，运行 600 步并做 260 坐标数值微分校验
python train.py --out artifacts/run

# 使用现场 NPZ 数据、图配置和初始权重
python train.py \
  --data field_components.npz \
  --config graph.json \
  --weights initial_weights.npz \
  --out artifacts/field_run

# 独立检查指定图与初始权重处的梯度
python check.py \
  --data field_components.npz \
  --config graph.json \
  --weights initial_weights.npz \
  --out artifacts/field_gradient_check.json

# 查看缺失尺寸/缺失材料索引/掩码泄漏/普通尖峰四类异常归因示例
python anomaly_demo.py --out artifacts/anomaly_attribution.json

# 回归测试
pytest
```

默认命令会在 `artifacts/run` 下生成训练账本、混淆矩阵、逐类指标、状态交叉混淆、最终权重和验收摘要。

## 前向算子图

输入为逐样本的材料路由 token 视图 `x[B,L,V,D]`：

1. `token_mask[B,L]` 标记有效 token，`view_mask[B,L,V]` 标记影像/几何视图是否可用。
2. 广播偏置线性层：`U = x @ W_in + b_in`，`b_in` 广播到 `B,L,V`。
3. 掩码视图归约：`R[b,l] = sum_v view_mask * U / max(sum_v view_mask, 1)`。
4. 隐藏维分块 LayerNorm：每个 `(b,l)`、每个长度为 `norm_chunk` 的隐藏块独立归一化，不跨样本、不跨 token。
5. GELU（tanh 近似）：`0.5*x*(1+tanh(sqrt(2/pi)*(x+0.044715*x^3)))`。
6. 材料路由 Scatter-Add：`A[b,k] = sum_l G[b,l] * [route_index[b,l]=k且token有效]`。
7. 分类层：`logits = flatten(A) @ W_cls + b_cls`。

可训练参数共 6 个张量：`W_in, b_in, gamma, beta, W_cls, b_cls`。反向内核全部手写解析式，不调用自动微分框架。

该形状设计保证每个样本的算子结果只依赖本样本，因此按任意样本边界拆分子批时，求和目标的梯度严格可加。`route_index=-1` 表示材料索引缺失，该 token 不进入 Scatter-Add；`view_mask=0` 的视图不参与归约，且对输入的扰动不能改变前向结果。

## 数据文件

`--data` 接受 `np.savez`/`np.savez_compressed` 生成的 NPZ，推荐字段：

| 字段 | 形状 | 含义 |
|---|---|---|
| `x_tokens` | `[N,L,V,D]` | 影像下采样、几何尺寸、损伤分档等融合后的 token 视图 |
| `token_mask` | `[N,L]` | token 有效掩码 |
| `view_mask` | `[N,L,V]` | 视图有效掩码；几何尺寸缺失时将对应视图置 0 |
| `route_index` | `[N,L]` | 材料路由索引；重复值执行累加，`-1` 表示材料索引缺失 |
| `y` | `[N]` | 材料类别标签，类别不合并 |
| `state` | `[N]` | 构件表面损伤/状态分档 |

也可提供扁平 `x[N,F]`，程序会按图配置 `L*V*D` 切分为 token 视图；不足部分补零。`material_index` 可作为 `route_index` 的别名。若未提供路由索引，则退化为单路由。

`graph.json` 示例：

```json
{
  "tokens": 6,
  "views": 2,
  "input_dim": 12,
  "hidden_dim": 32,
  "num_routes": 8,
  "num_classes": 8,
  "norm_chunk": 8,
  "eps": 1e-5,
  "dtype": "float32",
  "steps": 600,
  "batch_size": 256,
  "chunk_size": 64,
  "learning_rate": 0.003,
  "balance_power": 1.0,
  "eval_every": 25
}
```

权重 NPZ 使用键 `W_in, b_in, gamma, beta, W_cls, b_cls`，同时兼容 `linear.weight`、`linear.bias`、`norm.weight`、`norm.bias`、`classifier.weight`、`classifier.bias`。

## 已实现验收项

### 梯度正确性

- 独立中心差分校验至少 260 个参数坐标，覆盖普通位置、掩码边界和重复材料索引块。
- 强制检查掩码视图输入扰动敏感性、缺失路由聚合行和分类块梯度。
- Scatter-Add 与显式循环累加、显式循环反传及方向有限差分逐项比对。
- 默认 600 步运行的实测结果见 `artifacts/acceptance/gradient_check.json`。

### 训练与不均衡

- 训练损失为按类别频次 `count^-balance_power` 加权的交叉熵，权重归一化到批内样本平均权重 1。
- 默认替身数据含 8 个独立材料类别，分布从 40% 到 1%，最大/最小类样本比 40:1；指标始终按 8 类计算，不做类别合并。
- 留出集按类别分层切分，保证每个材料类别均出现在验证集。
- 25 步评估一次；满足“600 步内宏 F1 超过 0.78”和最终小类召回/宏 F1 界限。

### 分块与索引

- 同一批样本按任意边界切成子批，使用全局损失缩放累积，梯度与整批一次送入一致。
- `view_mask=0` 的输入梯度严格为零。
- 本批未出现的路由：聚合行保持零，`W_cls` 对应路由块梯度严格为零。
- 重复路由由 `N x L x K` 路由权重与广播加性归约处理，不跳过重复位置。

### 资源与账本

- 每步写入 `training_ledger.csv` 与 `training_ledger.jsonl`，字段包括前向毫秒、反向毫秒、反向/前向比、当前 RSS、峰值 RSS、梯度范数、掩码泄漏范数、重复/缺失路由和异常数。
- `resource_summary.json` 按三种允许组合自动判定：
  - `峰值 RSS <= 480 MiB` 且 `反向/前向 <= 3.2`
  - `反向/前向 <= 1.8` 且 `峰值 RSS <= 700 MiB`
  - `峰值 RSS <= 620 MiB` 且 `反向/前向 <= 2.4`
- 时间统计排除前 10 个预热步，峰值内存使用进程 `VmHWM`。

### 混淆与异常归因

- `confusion_matrix.csv`：真实材料类别 × 预测材料类别。
- `per_class.csv`：每类支持数、精确率、召回率、F1。
- `state_confusion.npz` 与 `state_confusion_long.csv`：按状态分档的全部 `状态 × 真实材料 × 预测材料` 交叉统计。
- `gradient_anomalies.jsonl`：每一步异常梯度所属算子节点、参数名、位置归因（`masked`/`repeated_index`/`ordinary`）、缺失样本模式和原因分类（数据侧或内核侧）。

## 本次交付实测

环境：Linux，Python 3.14，NumPy 2.5，单进程；默认 30,000 条替身数据、6,000 条留出集、全局批 256、分块 64、600 步。

| 项目 | 结果 | 要求 |
|---|---:|---:|
| 数值微分坐标数 | 260 | ≥200 |
| 最大相对误差 | 7.68e-6 | ≤1e-4 |
| 分块梯度最大相对差 | 4.41e-16 | ≤1e-5 |
| 最终宏平均 F1 | 0.9997 | ≥0.80 |
| 最小类召回 | 0.9976 | ≥0.72 |
| 首次宏 F1 ≥0.78 的步数 | 25 | ≤600 |
| 平均反向/前向 | 1.30 | 见资源组合 |
| 峰值 RSS | 74.8 MiB | 见资源组合 |

证据文件位于 `artifacts/acceptance/`；异常归因示例位于 `artifacts/anomaly_attribution.json`。

## 代码结构

- `gsb/ops.py`：线性广播偏置、掩码归约、分块 LayerNorm、GELU、Scatter-Add、加权 CE。
- `gsb/model.py`：算子图前向与手写反向、逐样本 Batch、任意分块梯度累积。
- `gsb/gradcheck.py`：独立中心差分、重复索引/不平衡路由/缺失路由检查。
- `gsb/train.py`：类别平衡损失、AdamW、训练账本、验证与资源验收。
- `gsb/metrics.py`：材料混淆、逐类指标、状态交叉混淆。
- `gsb/diagnostics.py`：梯度尖峰监控、算子节点归因、数据/内核原因分类。
- `gsb/data.py`：现场 NPZ 读取、扁平特征 token 化、分层切分和可复现替身数据。
- `gsb/check.py`：给定图、数据和权重时的独立梯度检查入口。
- `gsb/anomaly_demo.py`：缺失尺寸、缺失材料索引、掩码泄漏和普通尖峰归因演示。

替身数据只用于跑通和验收链路；现场训练通过 `--data/--config/--weights` 接入本地文件，不访问网络或外部服务。
