# 小样本缺陷原型分类、温度校准与拒识流水线

本机离线运行，唯一数值依赖为 NumPy；不访问网络。图像经本地确定性
整数特征提取器转为固定 16 维嵌入后，完成原型构建、距离分类、温度
校准、拒识阈值选择、报告输出与快照导入导出。

## 目录结构

- `qc_proto/features.py`：PGM(P5) 确定性整数特征提取器（`pgm-int16-v1`，16 维 int64）。
- `qc_proto/io_manifest.py`：类别表与清单 CSV 读取，条目级容错（缺失图像、重复路径、未登记标签）。
- `qc_proto/model.py`：MAD 尺度、逐维中位数原型、欧氏距离、有界温度搜索、NLL/ECE、代价最优拒识阈值。
- `qc_proto/calibration` 语义：温度与阈值共用同一套温度参数与同一份校准集。
- `qc_proto/snapshot.py`：带版本号快照、标注集指纹、逐项维度核对、指纹不一致拒绝加载。
- `qc_proto/reporting.py`：固定 6 位小数、键排序、无时间戳的确定性 JSON。
- `qc_proto/verify.py`：独立校验入口，整型位掩码退出码。
- `qc_proto/cli.py`：`train` 与 `snapshot-predict` 两个子命令。
- `scripts/make_demo_data.py`：确定性演示数据生成器（纯标准库）。
- `scripts/run_demo.sh`：端到端一键演示。

## 快速开始

```bash
pip install -r requirements.txt
python3 scripts/make_demo_data.py
python3 -m qc_proto.verify          # 语义自检，退出码 0 表示全部通过
bash scripts/run_demo.sh            # 端到端演示
```

## 清单格式

类别表 `classes.txt`：每行一个类别名，`#` 注释、空行忽略。
清单 CSV 首行为 `path,label`；待分类清单的 `label` 留空。
路径相对清单文件所在目录解析。任何单条错误都会以
`{manifest, row, path, reason}` 记录在报告的 `entry_errors` 中，不中断整批。

## 主流程

```bash
python3 -m qc_proto.cli train \
  --classes data/classes.txt \
  --labeled data/labeled_manifest.csv \
  --target data/target_manifest.csv \
  --calibration data/calibration_manifest.csv \
  --cost-config data/cost.json \
  --snapshot-out out/snapshot.json \
  --report out/report.json
```

成本参数 `cost.json`：

- `good_label`：良品类别名，用于区分两类误判代价。
- `cost_good`：误判良品代价（真为良品却判成缺陷）。
- `cost_miss`：漏检代价（真为缺陷却判成良品/其他类）。
- `cost_reject`：拒识（转人工）代价。

CLI 也提供 `--cost-good/--cost-miss/--cost-reject/--good-label` 覆盖配置文件。

## 关键语义

1. **尺度归一化**：逐维中位数与中位数绝对偏差（MAD）只由标注集计算；
   MAD 为 0 的退化维度回退尺度 1.0。待分类与校准集只套用同一统计量。
2. **原型**：每类嵌入的逐维中位数；离散度为类内最远样本欧氏距离。
   单样本类离散度记 0 并在报告中 `single_sample: true` 显式标注；
   离散度仅作报告量，不参与任何距离/softmax 计算，零离散度不会放大预测。
3. **分类**：归一化空间内到各原型的欧氏距离，argmin 得类别；
   距离并列时取类别表排序靠前者。softmax logits 为 `-d/T`。
4. **温度校准**：在 `[1e-3, 1e3]` 正参数区间内做对数域黄金分割一维搜索，
   最小化校准集平均 NLL。校准集极小（<2）、全同类、得分退化（距离矩阵常数）、
   含非有限值时判定不可校准，回退 `T=1.0` 未校准置信度，报告注明回退原因。
5. **拒识阈值**：候选阈值取 0、1 与校准集各最大置信度取值；
   代价规则为预测正确 0、拒识 `cost_reject`、真良品误判 `cost_good`、
   真缺陷漏检 `cost_miss`；取期望代价最小者，并列时取较小阈值（更少拒识）。
   阈值选择与最终预测使用同一个温度。
6. **ECE**：10 个等宽置信度箱，按样本占比加权 `|平均置信度 - 准确率|`。
7. **确定性输出**：所有浮点固定 6 位小数（负零归一化为 0）、JSON 键排序、
   无时间戳，同一输入两次运行产物逐字节一致。

## 快照与增量预测

```bash
python3 -m qc_proto.cli snapshot-predict \
  --classes data/classes.txt \
  --labeled data/labeled_manifest.csv \
  --target data/new_batch_manifest.csv \
  --snapshot out/snapshot.json \
  --report out/new_batch_prediction.json
```

快照含 `schema_version`（当前 `1.0.0`）、提取器标识、嵌入维度、
标注集指纹（规范化条目路径、标签与确定性嵌入的 SHA-256）、尺度统计量、
原型、温度、阈值与成本参数。加载时逐项核对版本、维度与指纹：
任一不符即拒绝加载并以退出码 2 终止，不会静默沿用旧原型。

## 校验入口退出码

`python3 -m qc_proto.verify` 的退出码为位掩码，可组合：

| 位值 | 失败类别 |
| --- | --- |
| 1 | 原型构建（中位数、MAD 回退、单样本类） |
| 2 | 距离分类（欧氏距离、距离并列、置信度区间） |
| 4 | 温度校准（极小集、全同类、得分退化、有界搜索） |
| 8 | 拒识阈值（代价最优、拒识率、期望代价） |
| 16 | 快照（版本、维度、指纹不一致拒绝、提取器确定性） |
