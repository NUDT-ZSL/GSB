# 离线 DNS 域名领域自适应流水线

纯 NumPy 实现的字符级小型 Transformer，在固定种子下对企业正常域名与随机拼接异常域名做
自回归领域自适应，用困惑度输出异常候选排序。全程离线，仅依赖 NumPy 与 Python 标准库。

## 目录结构

```
configs/config.json              全部可调参数与四组实验配置（种子、词表、模型、训练、生成器）
dns_adapt/
  generator.py                   固定种子域名生成器（normal/anomaly/illegal/oov，带标签）
  data_pipeline.py               日志解析、字符校验、特征统计、词表、丢弃计数、数据集划分
  windowing.py                   上下文窗口切片、多步 k 目标、偏移掩码与有效目标计数
  layers.py                      线性/层归一化/嵌入/ReLU/因果多头注意力（手写前向+反向）
  model.py                       Pre-LN Transformer、多步 softmax 交叉熵、token NLL
  optim.py                       Adam（含梯度裁剪、可序列化动量状态）
  checkpoint.py                  逐轮检查点与配置指纹校验
  trainer.py                     确定性训练循环、验证、断点续训
  scoring.py                     逐域名困惑度、平均 token 损失、候选排名
  metrics.py                     ROC-AUC、KS、困惑度分布、跨配置名次波动
  reporting.py                   验证损失曲线（CSV+SVG）与 Markdown 对比报告
  window_manifest.py             每实验的偏移掩码/有效目标计数落盘
  verify.py                      续训一致性、指纹拒绝、重跑排序、分离度验收
main.py                          命令行入口
tests/test_gradients.py          全参数有限差分梯度检验
results/                         数据、检查点、指标、报告输出目录
```

## 运行

```bash
pip install numpy
python main.py run-all --fresh          # 生成→准备→训练四组→评分→报告
python main.py verify                   # 四项验收检查
python tests/test_gradients.py          # 手写反向传播数值梯度检验
```

分步命令：

```bash
python main.py generate                 # 固定种子生成查询日志与标签
python main.py prepare                  # 解析/过滤/特征/词表/划分
python main.py train k1_w16             # 单实验训练（自动从检查点续训）
python main.py train-all --fresh        # 训练全部实验并写损失曲线
python main.py score k1_w16             # 单实验困惑度候选清单
python main.py report                   # 汇总对比报告
```

## 多步自回归目标

对 token 序列位置 `t`，步长 `k` 的目标是真实 token `x[t+k]`；目标超出序列的位置用布尔偏移掩码
屏蔽，并统计有效目标数。`k_list` 与窗口在配置中固定，掩码与计数见
`results/metrics/window_manifest_<实验>.json`。

## 业务错误码

| 码 | 含义 |
| --- | --- |
| 11 | 配置缺失/非法或实验名未知 |
| 20 | 本地数据/准备产物缺失 |
| 30 | 续训配置指纹不一致，拒绝加载检查点 |
| 31 | 指定检查点不存在 |
| 40 | 验收未通过或其它运行期错误 |

## 复现与验收

`python main.py verify` 校验：断点续训与不间断训练逐轮损失一致（容差 1e-8）、指纹篡改返回
错误码 30、重跑候选排序完全一致、异常域名困惑度显著高于正常域名（AUC、KS）。独立目录重跑
`run-all` 的损失曲线与候选清单可做到逐字节一致。

