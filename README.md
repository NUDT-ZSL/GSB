# 古籍扫描页逐页校正服务

这是一个无需真实图像或模型权重的本地确定性实现，覆盖：

- 草稿/目标模型版本的显存预算枚举；
- 逐位置分布比较与接受判定；
- 首个拒绝点截断、目标重采样和下一轮回退；
- 以页为栅栏的权重切换与版本台账；
- 页内逐位置检查点、SQLite 持久化和重启续作；
- 逐页文本、低置信定位、批次进度及固定种子复跑验收。

默认固定种子为 `1095`。生成的 10 页样本中，第 4 页为跳过页，第 8 页为中止页，其余 8 页执行校正。切换边界固定在第 3 页和第 6 页之后。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 -m gsb_correction demo --seed 1095 --out-dir demo
```

`demo` 会生成：

- `demo/batch.json`：册号、连续页序、派生文本行、页状态和内嵌真值；
- `demo/models.json`：草稿/目标版本、显存声明、预算、阈值和生成参数；
- `demo/state.sqlite3`：页运行、逐位置记录、回退段、切换台账和进度；
- `demo/report.json`：完整逐页报告。

也可以分步执行：

```bash
python3 -m gsb_correction generate --seed 1095 --out-dir samples
python3 -m gsb_correction residency --models samples/models.json
python3 -m gsb_correction run \
  --batch samples/batch.json \
  --models samples/models.json \
  --db samples/state.sqlite3 \
  --report samples/report.json
python3 -m gsb_correction status --db samples/state.sqlite3
python3 -m gsb_correction verify \
  --batch samples/batch.json \
  --models samples/models.json
```

## 验收与恢复

人工构造的一致/不一致位置检查：

```bash
python3 -m gsb_correction check-acceptance
```

该检查在拒绝位置前后交错放置完全一致与不一致分布。两个完全一致位置必须接受，首个拒绝位置必须是索引 `2`，用于发现整段判定偏移。

固定种子双重跑验收：

```bash
python3 -m gsb_correction verify \
  --batch samples/batch.json \
  --models samples/models.json
```

`verify` 会检查：

- 人工接受位置样本；
- 内嵌页序、页状态、校正文本、已处理/未处理/中止清单真值；
- 页序连续且无跨版本混排；
- 同一 SQLite 状态库重跑是否逐字段一致；
- 全新状态库重跑是否逐字段一致。

模拟页中途失败：

```bash
python3 -m gsb_correction run \
  --batch samples/batch.json \
  --models samples/models.json \
  --db samples/resume.sqlite3 \
  --fault-after-records 7
```

命令返回退出码 `75`，但失败前的接受记录、页内草案批次和进度位点已经提交。随后执行不带故障参数的同一命令即可续作：

```bash
python3 -m gsb_correction run \
  --batch samples/batch.json \
  --models samples/models.json \
  --db samples/resume.sqlite3 \
  --report samples/resume-report.json
python3 -m gsb_correction status --db samples/resume.sqlite3
```

续作会读取当前驻留版本和页内 `round_state`，继续同一草案批次，不会重新生成不同批次，也不会重新接受已有位置。恢复后的逐页文本、接受记录、截断点和回退段与不中断运行逐字段一致。

## 校正语义

每页从尚未接受的位置开始，由草稿模型一次提出至多 `draft_lookahead` 个候选，并保存每个位置的草稿分布。目标模型先批量给出相应位置分布，再逐位置比较：

- 两侧分布数组完全一致：无条件接受，依据为 `distributions_equal`；
- 总变差距离 `total_variation` 不超过 `acceptance_threshold`：接受，依据为 `divergence_within_threshold`；
- 超过阈值：在首个拒绝位置停止，依据为 `divergence_exceeds_threshold`。

拒绝时：

1. 记录拒绝位置、草稿 token、草稿/目标分布和差异度量；
2. 丢弃该位置之后的整段草稿候选并写入 `fallback_segments`；
3. 目标模型从目标分布完成确定性重采样；
4. 写出该回退段及后续续段；
5. 从修正位置之后进入下一轮，直到达到页内 `max_new_tokens`。

正常完成页的 `end_reason` 为 `max_length`。差异度量达到 `low_confidence_threshold` 的接受或拒绝位置会进入 `low_confidence_pages`，并给出位置和差异值。

## 显存与版本切换

`residency` 枚举每个草稿版本与目标版本的组合：

```text
估算显存 = 草稿权重 MB + 目标权重 MB + 运行时开销 MB
```

每个组合都输出估算值、预算余量、是否可驻留，以及超预算时的明确拒绝原因。`selection_policy` 支持：

- `declaration_order`：按声明顺序选首个可驻留组合；
- `min_vram`：选估算最低组合；
- `max_priority`：选优先级最高组合。

切换事件使用 `after_page_order` 表示“该页已经排空并落库后”的页边界。台账会记录：

- 切换前后草稿/目标版本；
- 在途页页序；
- `retain_completed_page` 或 `rework` 的明确处置；
- 切换前后页序是否连续；
- 是否存在跨版本混排；
- 新组合的显存校验和预算余量。

`retain` 保留边界页旧版本结果；`rework` 将旧结果标记为 `superseded`，再用新版本重做该页，但报告只取唯一的活动尝试。超预算或版本不存在的新声明会被明确拒绝并写入台账，不会破坏当前驻留组合。每个页运行都固定快照自己的草稿/目标版本，因此不会把新版本记录拼入旧页。

## SQLite 状态

主要表：

- `pages`：页序、初始状态、源行、最大生成长度和内嵌真值；
- `page_runs`：页尝试、状态、版本快照、接受前缀、`round_state_json`、结束原因；
- `accept_records`：逐位置接受判定、两侧完整分布、阈值、差异度量和依据；
- `fallback_segments`：截断位置、丢弃候选、目标重采样 token 和续段；
- `switch_ledger`：版本切换与页栅栏检查；
- `batch_progress`：已处理、未处理、中止、跳过、进行中页和当前驻留组合。

`status` 直接读取持久化进度，不依赖进程内状态。

## Python API

```python
import json
from gsb_correction import CorrectionService, generate_sample

paths = generate_sample(seed=1095, out_dir="samples")
batch = json.load(open(paths["batch_path"], encoding="utf-8"))
models = json.load(open(paths["models_path"], encoding="utf-8"))

with CorrectionService(batch, models, "samples/state.sqlite3") as service:
    report = service.run()
    status = service.persisted_status()
```

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖人工接受位置、阈值边界、显存枚举、拒绝原因、首个截断点、页内断点恢复、固定种子一致性、低置信定位、保留/重做切换、超预算切换拒绝和 SQLite 必需记录。
