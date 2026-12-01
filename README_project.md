# 船体检测报告缺陷事件抽取：分块稀疏注意力（纯 NumPy）

在受限显存下，把跨舱室/焊缝段落的长报告分块处理，用「局部窗口 + 全局令牌 +
缺陷关键词令牌」的稀疏连接替代全注意力，并在同一数据顺序与初始化下与全注意力
基线对照抽取质量（事件级 F1）与各层显存峰值。

## 环境准备

```bash
python3 -m venv .venv && source .venv/bin/activate   # 可选
pip3 install -r requirements.txt
```

仅依赖 NumPy；样本报告与标签由固定种子合成，无需外部数据集或 GPU。

## 目录结构

```
ship_defect/
  attention/chunked.py    # 分块稀疏前向（在线 softmax）/反向、全注意力参考
  attention/reference.py  # 短序列参考前向、逐元素误差、令牌注意力排序核对
  data/reports.py         # 报告合成、段落切分、重叠窗口、事件去重
  data/vocab.py           # 固定词表、缺陷类型、序列标注标签
  model/layers.py         # 嵌入/注意力/FFN/分类头、交叉熵（含手写反向）
  training/optim.py       # Adam、批次容器、固定打乱顺序
  training/trainer.py     # 预算感知训练：超预算缩 batch，梯度累积不丢样本
  training/metrics.py     # 事件级 P/R/F1（跨窗口按事件键去重）
  run_experiment.py       # 双模式对照实验与报告落盘
  utils/errors.py         # 稳定业务错误码
  utils/memory.py         # 分层显存记账（前向/反向/保存张量峰值）
tests/                    # 23 个 unittest 用例
scripts/                  # 实验、注意力校验、错误码演示入口
outputs/                  # 配置、指标、损失曲线、检查点、权衡报告
```

## 运行方式

```bash
# 1. 端到端对照实验（默认配置即可复现 outputs/ 下产物）
python3 scripts/run_experiment.py
# 可调：--budget 字节 --epochs N --block-size N --window-blocks N

# 2. 短序列全注意力参考逐元素核对 + 缺陷令牌排序核对
python3 scripts/verify_attention.py

# 3. 业务错误码诊断演示
python3 scripts/demo_errors.py

# 4. 全量测试
python3 -m pytest tests/ -q
```

## 稀疏连接规则

序列按 `block_size` 切成键值块。每个查询行只对三类键块计算注意力：

1. 查询块前后 `window_blocks` 范围内的局部窗口键块（段落内上下文）；
2. 包含全局令牌 `<GLOBAL>` 的键块（每窗一个，承载跨段落摘要连接）；
3. 包含缺陷关键词 `<RUST>/<CRACK>/<COATING_PEEL>` 的键块。

前向对每条查询行做 running-max 在线 softmax 累积，输出块级权重、逐行
log-sum-exp/归一化常数与覆盖块对清单；未连接位置权重严格为 0。反向只遍历
实际连接的块对，未连接块对零梯度（雅可比修正项仍按整行归一化求和）。

## 事件去重与 F1

重叠窗口中的同一处缺陷用事件键 `(report_id, paragraph, type)` 标识，
预测与金标的事件键集合做 P/R/F1，重复出现只计一次。被否定词
`<NO>/<NOT_FOUND>` 修饰的缺陷关键词标签为 `O`，模型需结合上下文判断。

## 业务错误码

| 错误码 | 场景 | 诊断信息 |
| --- | --- | --- |
| `E_LEN_001` | 超长报告 | 令牌数超过 `max_tokens` |
| `E_PARA_002` | 空段落 | 段落切分出现零长度片段 |
| `E_WIN_003` | 无缺陷令牌窗口 | 严格模式下窗口全为普通描述 |
| `E_MEM_004` | 显存预算过小 | batch=1 最低需求仍超预算 |
| `E_LABEL_005` | 标签为空 | 无任何事件，F1 无定义 |
| `E_CONF_006` | 配置不一致 | 对照实验条件不匹配 |
| `E_PARAM_007` | 非法入参 | 参数校验失败 |

无缺陷窗口在默认模式下保留并通过 `WindowBuildDiagnostic` 计数，不静默丢弃；
严格模式（`allow_no_defect=False`）才抛 `E_WIN_003`。

## 可复现产物（`outputs/`）

- `config.json`：种子、分块大小、全局令牌比例、窗口、显存预算等全部配置；
- `metrics.json`：双模式逐轮指标、最终 F1、各层显存明细；
- `loss_curve.csv`：逐轮损失与 F1 曲线；
- `checkpoint_sparse.npz` / `checkpoint_full.npz`：同初始化检查点；
- `tradeoff_report.txt`：可读权衡报告，给出质量损失与显存节省的具体数值。

两种模式共用 `ModelConfig.seed` 初始化与 `order_seed` 固定样本顺序，
重跑结果逐位一致（见 `tests/test_business_flows.py::ReproducibilityTests`）。
