# 文化遗产多任务指令微调：梯度冲突检测与动态重加权

纯 CPU、本地可复现的监督微调流水线。面向博物馆讲解（`museum_guide`）、
文物年代判定（`era_dating`）、文献修复方案检索（`restoration_search`）三类
指令任务，并以通用问答（`general_qa`）评估能力保持率。

## 环境

- Python ≥ 3.10（开发验证使用 3.14）
- 依赖：`torch`（CPU）、`numpy`，见 `requirements.txt`
- 无需 GPU、外部训练服务或数据库

```bash
pip install -r requirements.txt
```

## 命令行入口

所有命令均通过 `python -m sft_conflict <子命令>` 调用，产物默认写入 `outputs/`。

### 1. 生成固定种子数据并校验

```bash
python -m sft_conflict generate                 # 干净数据 + 基座配置
python -m sft_conflict generate --include-bad-records   # 追加坏样本用于异常测试
```

生成：

- `data/train_instructions.jsonl`：四任务 × 三难度（易/中/难）指令样本
- `data/validation_qa.jsonl`：独立验证集（含通用问答）
- `configs/base_model.json`：参数量受控的小型基座模型配置

首次运行即输出加载摘要：每任务样本计数、难度分布、样本标识、难度完整性，
以及被拒绝记录。缺失/非法难度标签的样本不会进入训练批次。

### 2. 动态冲突重加权训练

```bash
python -m sft_conflict train
```

### 3. 消融对比（动态重加权 vs 均匀采样，同种子同轮次）

```bash
python -m sft_conflict ablation
```

产出 `outputs/dynamic/` 与 `outputs/uniform/` 两套清单，以及
`outputs/report/diagnostic_report.md` 诊断报告。

### 4. 由清单独立复算冲突矩阵与采样权重

```bash
python -m sft_conflict recompute --manifest outputs/dynamic/run_manifest.json
```

仅依赖清单中保存的逐轮梯度向量、损失与采样器配置，重算余弦、带符号投影、
归一化冲突矩阵与逐轮权重，并与清单逐项比对（容差 1e-5）。

### 5. 按清单重放完整参数更新轨迹

```bash
python -m sft_conflict replay --manifest outputs/dynamic/run_manifest.json
```

校验数据哈希、冻结参数集合、保持率校准阶段、逐轮损失/梯度范数/采样权重与
最终验证指标，确认可复现相同更新轨迹。

### 6. 单独生成诊断报告

```bash
python -m sft_conflict report \
  --dynamic-manifest outputs/dynamic/run_manifest.json \
  --uniform-manifest outputs/uniform/run_manifest.json \
  --output-dir outputs/report
```

## 核心方法

### 分层任务清单

每任务维护 易/中/难 三层样本与全局 `sample_id`；难度缺失或非法的样本在严格
模式下直接抛出业务错误码，非严格模式下计入拒绝列表且不进入批次。

### 梯度冲突量化

每轮在当前参数上对每个任务独立反向传播，将同一组训练参数梯度拉平为向量：

- 余弦相似度：负值即方向冲突
- 带符号投影 `g_i·ĝ_j`：负号表示任务 i 沿任务 j 反方向作用
- 归一化冲突强度 `0.5·(1−cosine)`，落在 `[0,1]`，逐轮保存冲突矩阵

### 动态采样权重

- 逐任务对追踪连续超阈（`--conflict-threshold`，默认 0.565）轮数
- 持续超阈的任务对被标记，相关任务软降权并把当轮样本 id 暂存供课程复用
- 冲突回落后按 `--restore-after` 自动恢复
- 每轮权重重新归一化，总和为 1，并施加温和上下限避免任务饿死或独占

### 通用能力保持

- 默认冻结基座（`freeze_base=true`），仅训练任务头；`--update-base` 可解冻
- 训练前在通用问答任务头上做保持率校准（warmstart）
- 校准后锚定通用问答对应的任务头行（EWC 式 L2 锚），业务标签行不受约束

### 异常拦截与业务错误码

| 错误码 | 含义 | 默认退出码 |
| --- | --- | --- |
| `E_MISSING_FIELD` | 样本缺失必填字段 | 11 |
| `E_MISSING_DIFFICULTY` | 缺失难度标签 | 12 |
| `E_INVALID_DIFFICULTY` | 难度标签非法 | 13 |
| `E_UNKNOWN_TASK` | 清单外任务 | 14 |
| `E_SCHEMA` | 文件/结构不合法 | 15 |
| `E_NON_FINITE_GRADIENT` | 梯度含 NaN/Inf，禁止更新 | 21 |
| `E_NON_FINITE_LOSS` | 损失非有限 | 22 |
| `E_MANIFEST` | 清单损坏或复算/重放不一致 | 31 |
| `E_CONFIG` | 模型配置不合法 | 32 |

非有限梯度在合并前即被拦截，绝不进入 `optimizer.step()`。

## 运行清单内容

`run_manifest.json` 记录：训练/模型配置、随机种子、基座冻结状态
（`base_model_status`）、可训练参数名与参数量、初始状态哈希、数据文件 SHA-256、
加载摘要、逐轮损失/梯度范数/三套矩阵/梯度向量/采样权重/暂存事件、
保持率校准日志、验证轨迹与最终指标。

## 测试

```bash
python -m pytest tests/ -q
```

覆盖数据校验、冲突量化、采样器、训练循环、清单复算、轨迹重放与异常错误码。

## 默认验收结果（种子 2026，18 轮）

- 三个业务任务动态模式损失全部净下降
- 通用问答保持率：动态 1.0，不低于均匀采样基线 1.0
- 最严重冲突对：`museum_guide` ↔ `restoration_search`（与业务叙述一致）
- 冲突矩阵与采样权重复算通过，完整轨迹重放通过
