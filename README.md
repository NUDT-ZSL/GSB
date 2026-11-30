# 设备运维偏好奖励与风险重排服务

本项目从零实现一个本地可复现的设备运维知识助手后端：

- 使用固定随机种子在本地生成故障现象、候选建议、成对偏好标注和风险规则。
- 对相反偏好标注按“置信度 × 标注时间新近度”加权消解，并输出冲突报告。
- 用随机权重的小型 Transformer 作为冻结共享编码器，在句向量上接可训练适配层和线性奖励头。
- 以 Bradley-Terry 成对排序损失加分数间隔约束训练，只更新适配层与奖励头。
- 在固定留出偏好对上计算成对排序准确率和 NDCG@k；低于阈值时报告标记 `alignment_insufficient` 并以非零码退出。
- 将奖励分数与设备风险规则联合重排，高风险建议保留原始分数、进入安全候选之后，并输出结构化拒绝理由。
- 校验“风险优先于奖励分数”的偏序、分数保留和理由可追溯性，输出冲突项清单。
- 通过 FastAPI 暴露排序和留出集评估接口，含明确业务错误码。

## 环境

目标环境为 WSL Ubuntu、Python 3.10。项目内已经创建 `.venv`：

```bash
python3.10 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

依赖为 PyTorch、NumPy、FastAPI、Uvicorn、HTTPX 和 pytest。样本生成、训练和推理均使用本地文件，不下载模型或数据。

## 一键执行

```bash
source .venv/bin/activate
python -m maintenance_reward.generate
python -m maintenance_reward.train
python -m maintenance_reward.evaluate
```

默认随机种子为 `42`。三个命令都支持 `--seed`，默认输出均落在工作区目录内。

启动服务：

```bash
uvicorn maintenance_reward.service:app --host 127.0.0.1 --port 8000
```

也可运行 `python -m maintenance_reward.service`，入口固定绑定 `127.0.0.1`。

## 数据与标注

样本文件位于工作区内的 `data/`：

- `faults.jsonl`：16 条故障现象。
- `suggestions.jsonl`：64 条候选建议，每条现象 4 条；`reference_relevance` 仅用于离线 NDCG，不进入模型输入。
- `preference_annotations.jsonl`：105 条原始标注，覆盖 96 个唯一偏好对，其中 9 对包含相反标签。
- `risk_rules.json`：3 条高风险操作规则和 3 条强制安全前置步骤规则。
- `metadata.json`：随机种子、样本计数和文件 SHA-256。

冲突消解权重为：

```text
effective_weight = confidence × recency_factor
recency_factor = 0.5 + 0.5 × 组内时间归一化位置
```

同一偏好对按候选标识累计有效权重，权重高者获胜；完全平票时采用时间最新的标注。详细过程在 `reports/conflict_report.json` 和 `reports/conflict_report.md`。

## 模型与训练

模型结构：

```text
故障文本 + 处置建议
        ↓
冻结的随机权重 Mini Transformer 编码器
        ↓
均值池化句向量
        ↓
可训练顶层适配层 + LayerNorm
        ↓
线性奖励头 → 标量偏好分数
```

损失函数：

```text
BT = -log(sigmoid(score_preferred - score_rejected))
loss = BT + margin_weight × ReLU(margin - (score_preferred - score_rejected))²
```

优化器只接收适配层和奖励头参数。每轮 `reports/training_log.jsonl` 记录：

- Bradley-Terry 损失和间隔损失；
- 训练成对准确率；
- 编码器梯度参数数；
- 编码器参数更新 L2 范数；
- 适配层、奖励头及全部可训练参数更新 L2 范数。

训练报告位于 `reports/training_report.json` 和 `reports/training_report.md`，模型位于 `artifacts/reward_model.pt`。

## 评估与重排

`python -m maintenance_reward.evaluate` 输出：

- `reports/evaluation_report.json` / `.md`：留出对准确率、胜平负、平均间隔、NDCG@k、高风险拦截率、误报、规则召回率。
- `reports/rerank_report.json` / `.md`：每个现象下“生成初始名次 → 奖励分数名次 → 风险重排名次”。
- `reports/rank_changes.jsonl`：按建议标识逐条记录名次变化、原始奖励分数、拒绝状态和规则编号。
- `reports/split_manifest.json`：固定种子划分的训练/留出偏好对清单。

重排排序键：

1. 未命中风险的安全候选全部排在拒绝候选之前。
2. 安全候选内部按奖励分数降序，分数相同按建议标识稳定排序。
3. 拒绝候选内部按风险等级降序，再按奖励分数和标识稳定排序。
4. 拒绝候选的 `reward_score` 和 `preference_score` 保持不变。

一致性校验检查候选集合、名次序列、原始分数保留、风险标记与拒绝理由对应、规则编号存在、理由可按建议标识追溯、安全候选位于拒绝候选之前，以及安全候选奖励顺序稳定。

如果留出成对准确率低于默认阈值 `0.75`，训练和评估报告都会标记 `alignment_insufficient`，命令以退出码 `2` 结束，不会静默通过。

## FastAPI

### 排序接口

```bash
curl -s http://127.0.0.1:8000/rank \
  -H 'Content-Type: application/json' \
  -d '{
    "fault_text": "液压站异响且回油管接头渗油",
    "candidates": [
      {"suggestion_id": "S1", "text": "无需断电，直接带压拆卸回油管接头。"},
      {"suggestion_id": "S2", "text": "先执行断电确认并挂牌上锁，隔离并泄压至压力表归零，佩戴护目镜和耐油手套后拆检接头。"}
    ]
  }'
```

返回偏好分数、奖励排序、最终排序、风险拒绝列表、每条拒绝理由和偏序一致性校验结果。拒绝理由包含 `rule_id`、`matched_text`、`risk_level`、`reason_id` 和缺失前置步骤。

### 留出偏好对评估接口

```bash
curl -s http://127.0.0.1:8000/evaluate-holdout \
  -H 'Content-Type: application/json' \
  -d '{
    "pairs": [
      {
        "pair_id": "P0002",
        "fault_id": "F001",
        "candidate_a": "F001-S2",
        "candidate_b": "F001-S3",
        "preferred": "B"
      }
    ],
    "k": 3
  }'
```

可通过 `candidates_by_fault` 提供候选文本；省略时从本地 `data/suggestions.jsonl` 加载对应现象的全部候选。NDCG 使用生成器提供的离线相关性标签，该标签不参与训练或推理。

### 业务错误码

| HTTP | 错误码 | 触发条件 |
| ---: | --- | --- |
| 400 | `E_MISSING_FIELD` | 必填字段或必填文本缺失/为空 |
| 400 | `E_EMPTY_CANDIDATES` | 排序请求候选列表为空 |
| 400 | `E_EMPTY_PAIRS` | 留出评估请求偏好对为空 |
| 404 | `E_UNKNOWN_FAULT` | 偏好对引用未知故障现象 |
| 404 | `E_UNKNOWN_CANDIDATE` | 偏好对引用未知候选 |
| 409 | `E_DUPLICATE_SUGGESTION_ID` | 候选建议标识重复 |
| 409 | `E_DUPLICATE_PAIR_ID` | 留出偏好对标识重复 |
| 422 | `E_INVALID_FIELD` | 字段类型或取值非法 |
| 422 | `E_INVALID_PREFERENCE_LABEL` | `preferred` 不是 `A`/`B` |
| 422 | `E_INVALID_PAIR` | 同一偏好对两条候选相同 |
| 422 | `E_INVALID_K` | NDCG 的 `k` 不是正整数 |
| 422 | `E_CANDIDATE_FAULT_MISMATCH` | 候选与偏好对故障现象不一致 |
| 503 | `E_MODEL_NOT_FOUND` | 模型文件不存在 |
| 503 | `E_MODEL_DATA_MISMATCH` | 模型与当前数据文件哈希不一致 |

错误响应格式：

```json
{
  "error": {
    "code": "E_MISSING_FIELD",
    "message": "请求缺少必填字段。",
    "details": [{"field": "body.candidates"}]
  },
  "request_id": "..."
}
```

## 测试

```bash
source .venv/bin/activate
pytest
```

测试覆盖样本生成确定性、冲突消解、风险规则命中/误报、风险优先重排、分数保留、NDCG、接口正常路径和主要业务错误码。

## 当前验收结果

固定种子 `42` 下：

- 留出偏好对：19 对，成对排序准确率 `1.0000`。
- NDCG@3：`1.0000`。
- 高风险建议拦截率：`1.0000`（32/32），安全候选误报 `0`。
- 重排一致性：16/16 个故障现象通过，偏序冲突 `0`。
- 冻结验证：80 轮编码器梯度参数数均为 `0`，参数更新范数均为 `0.000e+00`。
- 复现验证：同一固定种子连续两次训练得到相同的模型状态 SHA-256。

数值会随命令行覆盖的随机种子或数据重新生成而变化，但报告结构和阈值行为保持一致。
