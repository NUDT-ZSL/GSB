# 铁路轮对检修质量审核

从自然语言轮对检修工单中抽取缺陷事件，归一化时间，按轮对聚合状态时间线，读取规则表判定非法转移或缺失环节，并生成可逐条回溯依据句的审核摘要与批量评估报告。

项目仅使用 Python 标准库，要求 Python 3.10 或以上。

## 快速开始

```bash
python3 main.py
```

不带子命令时执行完整演示：

- 审核 `samples/work_orders/`
- 使用 `samples/rules/state_transitions.csv`
- 对照 `samples/annotations/` 计算指标
- 将报告写入 `output/`

也可以分别执行：

```bash
python3 main.py audit \
  --work-orders samples/work_orders \
  --rules samples/rules/state_transitions.csv \
  --output output

python3 main.py evaluate \
  --work-orders samples/work_orders \
  --annotations samples/annotations \
  --rules samples/rules/state_transitions.csv \
  --output output

python3 main.py validate-rules \
  --rules samples/rules/state_transitions.csv
```

运行测试：

```bash
python3 -m unittest discover -v
```

当前人工样本基线：

```text
缺陷事件精确率 = 1.0
缺陷事件召回率 = 1.0
缺陷事件 F1      = 1.0
状态判定准确率   = 1.0
状态转移判定准确率 = 1.0
```

## 工单格式

工单为 UTF-8 文本，文件后缀支持 `.txt` 和 `.md`。字段行使用中文或英文冒号，`叙述：` 后可以同行书写，也可以换行书写。

```text
工单编号：WO-2024-001
检修日期：2024-03-12
轮对编号：LW-023

叙述：2024年3月12日入段检查。第三轴左侧踏面发现一处剥离，长约25mm，
宽约8mm，深度约1.5mm，判定为二级缺陷。当日镟修处理后复测正常。
```

支持：

- 缺陷类型：擦伤、剥离、裂纹及常见同义写法
- 轴位：`第三轴左侧`、`左侧第3轴`、`第四轴右轮` 等
- 尺寸：长、宽、深、直径、高度，支持 `mm`、`毫米`、`cm`、`厘米`
- 等级：一级至三级，支持 `1级`、`II级`
- 时间：绝对日期、`当日`、`次日`、`镟修后`、`复检时` 等
- 轮对编号：`LW-023`、`LW023`、`轮对023` 统一为 `LW-023`

每个缺陷事件单独输出，不按句子或轮对合并。缺陷类型或轴位无法识别时，会在 `unrecognized` 中保留原文、字符偏移、候选值和原因。

## 状态时间线

状态集合：

```text
正常
缺陷待处理
维修中
复检待定
已恢复
```

抽取器识别缺陷、镟修/更换、复检、复查和恢复结果，并把事件按“日期、工单顺序、事件顺序”排序。同一轮对跨工单聚合。

时间处理规则：

- 绝对日期优先。
- `当日`、`次日` 等相对日期优先继承同一轮对上一条已知事件日期；没有前序事件时以工单检修日期为基准。
- `镟修后`、`复检时` 等动作相对时间优先继承同一轮对上一条已知事件日期。
- 无独立时间线索时，使用工单检修日期，并在 `time.reason` 中说明。
- 工单日期缺失、相对时间无基准、日期早于工单日期或同一事件日期线索冲突时，事件仍保留在时间线中，但标记 `time.known=false` 并给出原因。
- 叙述中的时间倒序，以及同一轮对在同日同一序号来自多个工单的情况，写入 `conflicts` 和轮对摘要。

## 规则表格式

规则表为 UTF-8 CSV 文本，逗号、制表符、竖线或中文逗号均可作为分隔符。

必填列：

```text
源状态
目标状态
是否允许
```

可选列：

```text
条件说明
```

示例：

```csv
源状态,目标状态,是否允许,条件说明
缺陷待处理,维修中,是,开始镟修或更换
缺陷待处理,已恢复,否,缺陷到已恢复必须经过维修中
维修中,已恢复,是,必须经过复检待定
```

`是否允许` 支持 `是/否`、`允许/不允许`、`true/false`、`1/0`。

条件说明中出现 `经过`、`途经`、`包含` 等词后列出的状态，会被视为必须存在的中间状态。例如“必须经过复检待定”会要求 `维修中 -> 已恢复` 的直达转移之间存在复检记录。

以下情况拒绝加载并报告物理行号：

- 缺少 `源状态`、`目标状态` 或 `是否允许` 列
- 必填单元格为空
- 状态名未知
- `是否允许` 值非法
- 行内列数与表头不一致

故意缺少必填列的异常样本位于 `samples/rules/invalid_missing_column.csv`：

```bash
python3 main.py validate-rules --rules samples/rules/invalid_missing_column.csv
```

命令会以退出码 `2` 结束，并报告第 1 行缺少 `是否允许` 列。

## 输出

`output/` 中包含：

- `audit_result.json`：工单抽取结果、轮对时间线、逐对状态转移判定、告警、时间冲突和轮对摘要
- `audit_summary.md`：面向审核员的总览、告警明细、时间线与依据句
- `evaluation.json`：精确率、召回率、F1、状态准确率、状态转移准确率和逐工单差异
- `evaluation_summary.md`：评估指标与逐工单差异明细

每个告警包含轮对编号、规则编号与规则表行号、状态对、缺失中间状态、目标依据句和源依据句。同一轮对同一条规则重复触发时，只保留时间线上最早的一次。

轮对摘要包含：

- 缺陷事件数量与类型分布
- 时间线长度
- 告警数量
- 时间冲突、未识别项和未知时间事件数量
- 最高缺陷等级
- 最终状态
- `合规`、`存在风险` 或 `不合规` 结论
- `conclusion_basis`：可回溯到告警编号、缺失环节、时间冲突或未识别项的判定依据

## 标注格式

每张工单对应一个 JSON 标注文件。缺陷标注必须包含类型、轴位、尺寸、等级、时间和依据句：

```json
{
  "work_order_id": "WO-2024-001",
  "wheel_id": "LW-023",
  "inspection_date": "2024-03-12",
  "defects": [
    {
      "type": "剥离",
      "axle": "第三轴左侧",
      "dimensions_mm": {
        "length_mm": 25.0,
        "width_mm": 8.0,
        "depth_mm": 1.5
      },
      "level": 2,
      "time": "2024-03-12",
      "evidence": "第三轴左侧踏面发现一处剥离，长约25mm，宽约8mm，深度约1.5mm，判定为二级缺陷。"
    }
  ],
  "states": [
    {
      "state": "缺陷待处理",
      "time": "2024-03-12",
      "evidence": "第三轴左侧踏面发现一处剥离，长约25mm，宽约8mm，深度约1.5mm，判定为二级缺陷。"
    }
  ],
  "transitions": [
    {
      "wheel_id": "LW-023",
      "source": "缺陷待处理",
      "target": "维修中",
      "target_work_order_id": "WO-2024-001",
      "compliant": true
    }
  ]
}
```

评估规则：

- 缺陷事件按 `(类型, 轴位, 等级)` 联合匹配，轴位与类型会先归一化。
- 状态判定按工单比较期望状态序列与预测状态序列，使用最长公共子序列计算匹配比例。
- 状态转移按 `(轮对, 源状态, 目标状态, 目标工单)` 匹配，并比较 `compliant` 判定是否一致。
- 输出每张工单的漏抽、多抽、状态差异和转移差异，便于审核员复核。

## 项目结构

```text
main.py                         命令行入口
wheel_review/parser.py          工单解析与字符偏移
wheel_review/normalization.py   轮对编号、轴位、缺陷类型归一化
wheel_review/extractor.py       缺陷与动作抽取
wheel_review/time_normalizer.py 时间线索归一化
wheel_review/rules.py           规则表加载与条件解析
wheel_review/audit.py           时间线聚合、冲突检测、合规判定、摘要
wheel_review/evaluator.py       标注评估
wheel_review/report.py          JSON/Markdown 报告
samples/work_orders/            人工构造工单
samples/annotations/            人工标注
samples/rules/                  正常与异常规则表
tests/                          标准库 unittest
```

## 边界说明

这是面向固定业务语境的规则/正则抽取器，不是通用中文语义模型。它覆盖样本中的典型表达，但对未收录的缺陷别名、复杂省略句、跨句指代和自由文本条件说明仍可能保守地输出未识别项或风险。所有无法可靠判断的事件都会保留并说明原因，不会静默删除。
