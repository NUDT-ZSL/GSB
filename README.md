# 领域适配预训练数据配比决策流水线

以**领域混合权重**为核心决策变量，在固定种子合成的多源专业语料上完成：
分布偏差分析、带上采样上限的采样权重求解、分阶段课程、NumPy 小模型
前向/反向训练、领域验证损失与术语覆盖率评估，以及基础/调整两套配比的
带置信区间对比，最终输出可逐字节复现的方案与损失证据文件。

所有语料、目标比例与验证样本均由程序在本地按种子生成，**不依赖外部数据集**。

## 环境准备（WSL Ubuntu）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # 仅依赖 numpy
pip install -e .                       # 注册 domain-mixture 命令（可选）
```

## 快速开始

```bash
# 方式一：模块入口
PYTHONPATH=src python -m domain_mixture run --output-dir artifacts/run

# 方式二：安装后的命令
domain-mixture run --output-dir artifacts/run

# 确定性校验：用相同种子重跑并逐字节比对全部产物
PYTHONPATH=src python -m domain_mixture verify --output-dir artifacts/run

# 业务错误码演示（领域缺失 / 目标不归一 / 零 token，均在训练前拒绝）
PYTHONPATH=src python -m domain_mixture check-errors

# 单元测试
pytest -q
```

关键参数（均有默认值）：`--seed`、`--stages`、`--steps`、`--batch-size`、
`--max-epochs`。默认 3 个课程阶段、600 步、批大小 32、单源最大重复 8 epoch。

## 语料与领域

| 来源 | 领域 | 说明 |
| --- | --- | --- |
| `glossary` | terminology | 术语表，文档少、术语密度高、token 占比最低 |
| `specs` | technical | 技术规范 |
| `patents` | technical | 专利摘要 |
| `web` | general | 通用网页，文档与 token 占比最高 |

每个文档按固定种子划分 `train`/`val`，训练词表与采样**只使用 train 文档**，
验证文档在训练采样阶段被显式过滤。

## 核心方法

- **分布报告**：按领域汇总文档数/token 数，计算实际份额、与目标的带符号偏差，
  并标注 `upsample`/`downsample`/`keep` 方向。
- **权重求解（两级注水）**：先在领域内按 token 占比把领域目标分配给各来源，
  再对触顶领域让出的缺口在仍有容量的领域间再分配。单源概率受
  `cap = max_epochs * token_share` 约束；触顶来源记录在 `binding_sources`，
  最终权重归一化且覆盖全部来源。
- **课程**：领域目标在「原始份额端点 → 调整目标端点」间线性插值，
  前期通用源稳定表示、后期逐步抬高术语/技术源；输出各阶段来源权重与累计步数表。
- **小模型**：NumPy 手写 CBOW（上下文均值嵌入 → tanh 隐藏层 → softmax），
  含完整前向与反向梯度更新；采样 RNG 与模型初始化 RNG 分离，保证可复现。
- **评估**：每阶段末计算各领域平均交叉熵损失，术语/技术领域额外给出
  `term_recall_at_5` 与 `distinct_term_coverage`。
- **对比与置信说明**：同种子、同总步数下比较两方案，对逐样本损失做配对
  bootstrap（默认 2000 次）给出 95% 置信区间；推荐判据为「专业域平均损失下降
  且至少一个领域术语召回提升，且通用域损失代价小于容差 0.2」。

## 输出产物（`artifacts/run/`）

| 文件 | 内容 |
| --- | --- |
| `corpus_inventory.json` | 来源/领域文档数与 token 清单 |
| `target_mix.json` | 基础（原始 token 份额）与调整目标比例 |
| `distribution_report.json` | 结构化分布、偏差与采样方向报告 |
| `mixture_plan.json` | 权重解、上限触顶信息、各阶段权重快照与累计步数 |
| `sampling_check.json` | 2 万次抽样的经验频次 vs 理论权重/领域目标偏差 |
| `loss_evidence.json` | 种子、阶段步数、权重快照、逐阶段损失/覆盖、参数校验和 |
| `recommendation_report.json` | 损失差、bootstrap 置信区间、推荐配比与取舍说明 |

## 业务错误码

| 错误码 | 触发条件 |
| --- | --- |
| `E1001` | 来源存在领域缺失 |
| `E1002` | 目标比例之和未归一化到 1.0 |
| `E1003` | 某来源 token 数为零 |
| `E1004` | 语料清单为空 |
| `E1005` | 来源记录字段非法或标识重复 |
| `E1006` | 目标比例领域与清单不匹配 |

校验失败时 CLI 以对应错误码退出并输出可读说明，**不会进入训练阶段**。
