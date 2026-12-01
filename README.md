# 浮标值班日志一致性复核

本项目在本地生成固定种子的浮标值班日志、同期传感器时窗读数与人工整理的三类标注样本，对每条日志句子执行结构化陈述抽取、时窗读数聚合和蕴含/中性/矛盾判决。判为矛盾的句子会附带可回看的具体读数反证；判为中性/不可比较的情况会显式说明证据缺口。

## 快速运行

环境要求为 Python 3 和 NumPy。Linux/WSL 下可直接运行：

```bash
python3 -m pip install -r requirements.txt
python3 main.py
```

默认命令等价于 `python3 main.py all --seed 42`，依次完成：

1. 在 `samples/` 生成日志、传感器读数和人工标注；
2. 在 `artifacts/` 写入完整判决、陈述、矛盾清单和评估结果；
3. 用同一输入独立运行两次，比较逐句判决、置信度、证据对、错误和评估统计；
4. 输出摘要，其中 `annotation_mismatches`、`statement_truth_mismatches` 为 0，`identical_reruns` 为 `true`。

也可分步运行：

```bash
python3 main.py prepare --seed 42
python3 main.py judge --sample-dir samples --output-dir artifacts
python3 main.py evaluate --sample-dir samples --output-dir artifacts
python3 main.py verify --seed 42
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 输入样本

`prepare` 或 `all` 会生成以下文件：

- `samples/log_sentences.jsonl`：每行一条日志。`window_id`、`window_start`、`window_end` 指定比较时窗；`truth` 是供抽取核对的方向、量级、否定与持续修饰真值。
- `samples/sensor_windows.json`：按窗口保存 30 分钟采样的 `wind_speed`、`wave_height`、`visibility`、`sensor_status` 四通道读数；缺测值使用 `null`。
- `samples/annotations.jsonl`：固定场景集的人工整理标签，三类标签分别为 `entailment`、`neutral`、`contradiction`。
- `samples/manifest.json`：种子、样本数量、各类标注数量和三份样本文件的 SHA-256。

当前样本集包含 29 条有效句、11 条蕴含、10 条矛盾、8 条中性，以及 3 条隔离用例。句子覆盖方向上升/下降/持平、明显/略/略偏/持续/有所、否定作用域和推测/历史参照。

传感器读数还可以来自顶层 `samples` 数组，或 `windows` 字典/数组；程序按日志句子的 `window_start`、`window_end` 过滤时间范围内的读数。若窗口 ID 不存在、起止倒置或窗内无读数，则整句隔离。

## 处理规则

### 陈述抽取

每个 `Statement` 包含通道、方向、量级、否定、持续修饰、推测/历史依赖标记，以及原句片段起止位置和实际片段文本。支持：

- 通道：风速、浪高、能见度、传感器状态；`风浪` 同时展开为风速与浪高。
- 方向：`up`、`down`、`steady`；无明确方向时为 `unknown`。
- 量级：`none`、`mild`（略、略偏、有所等）、`strong`（明显、显著等）。
- 否定：`无`、`未`、`没有` 等保留在 `negation_scope` 中。`无明显变化` 不会被当成“明显变化”；`无异常波动` 保留为否定性异常陈述。
- 持续：`持续`、`连续`、`一直` 等记录到 `sustained` 和 `modifier_scope`。

### 时窗聚合

每个通道取有效读数的首 25% 为基线、末 25% 为端点，同时记录全时窗最小/最大值。方向阈值按通道分别配置，量级由绝对变化阈值划分。有效读数不足 80% 的通道会标记：

```json
{
  "comparable": false,
  "reason_code": "E_INCOMPLETE_CHANNEL"
}
```

该通道不会参与蕴含判定，整句通常转为中性，但其他可比较通道仍会继续处理。

### 判决与置信度

每个陈述先得到 `supported`、`neutral` 或 `conflict`：

- 方向相反、显著量级不足，或稳定结论遭遇显著变化，判为冲突；
- 小幅方向断言面对持平读数、推测语气、历史同期依赖和缺失通道，判为证据不足；
- “未明显下降”面对小幅上升或持平读数时按否定语义支持，不会被误判为“存在下降”。

整句若存在任何冲突则为 `contradiction`；全部陈述均支持为 `entailment`；其余为 `neutral`。置信度由以下三个分量合成并保留三位小数：

- `lexical_coverage`：抽取到明确通道与方向的陈述覆盖；
- `negation_polarity`：否定极性与可比较证据的相容程度；
- `numeric_consistency`：全部陈述中获读数支持的占比。

判决为矛盾的句子会进入 `contradictions`，每条反证包含原句片段及字符区间、通道、基线/端点均值、时窗最小/最大值、实际方向、冲突类型与中文说明。

## 输出文件

- `artifacts/run_1.json`、`run_2.json`：两次独立运行的完整结果。
- `artifacts/result.json`：第一次运行的完整结果。
- `artifacts/statements.json`：逐句结构化陈述与字符 span。
- `artifacts/contradictions.json`：按句序组织的矛盾句子及读数反证。
- `artifacts/evaluation.json`：三类精确率、召回率、F1、混淆矩阵和不一致句清单。
- `artifacts/extraction_audit.json`：抽取结果与逐句方向/量级真值的核对清单。
- `artifacts/errors.json`：被业务错误码隔离的句子。
- `artifacts/verification.json`：两次运行的 SHA-256、逐节一致性和检查范围。

业务错误码：

- `E_EMPTY_SENTENCE`：句子为空或仅含空白；
- `E_INVALID_WINDOW`：窗口缺失、时间格式错误、起止倒置或窗内无读数；
- `E_INCOMPLETE_CHANNEL`：通道覆盖不足，作为通道级不可比较原因，不隔离整句。

## 当前校验结果

固定种子 42 的样本上，人工标注 29 条全部一致，三类混淆矩阵对角为 11/8/10；陈述方向、量级、否定和持续修饰与逐句真值不一致数为 0；两次运行的完整结果 SHA-256 相同。3 条无效样本分别返回 `E_EMPTY_SENTENCE` 和 `E_INVALID_WINDOW`，不影响其余 29 条。
