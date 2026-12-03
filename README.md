# 船体分段缺陷校准与复核内核

本机离线运行的 NumPy 内核，用于船体分段表面图像的锈蚀、涂层剥落和焊瘤候选提取、温度缩放校准、按类别边界框修正、低置信复核清单生成，以及留出测试集评估和 SQLite 版本化保存。运行时不依赖网络、深度学习框架或外部标注服务。

## 环境与入口

```bash
python3 -m pip install -r requirements.txt
python3 -m ship_inspector --help
```

也可使用仓库根目录的可执行入口 `./ship-inspector`，或安装为命令：

```bash
python3 -m pip install -e .
ship-inspector --help
```

默认在工作目录创建并使用：

- `synth/`：合成图像 `images/*.png`、标注 `labels/*.json` 和 `manifest.json`
- `calib/`：校准/测试划分、温度参数、位置参数和候选列表
- `report/`：复核清单、可靠性曲线、评估 JSON 与 Markdown 报告
- `db/`：`inspection.db`、持久化结果和历史查询结果

## 六阶段命令

所有阶段均可独立执行；后一阶段读取前一阶段已落盘的产物。成功返回 `0`。

```bash
python3 -m ship_inspector synth --seed 20261204 --image-count 12 --calibration-count 8
python3 -m ship_inspector calibrate --match-iou 0.30 --min-class-samples 5
python3 -m ship_inspector locate --regression-iou 0.15
python3 -m ship_inspector review \
  --confidence-threshold 0.62 \
  --location-iou-threshold 0.55 \
  --min-iou-gain 0.02 \
  --max-shift-px 12
python3 -m ship_inspector evaluate
python3 -m ship_inspector persist
```

一键执行并保存到默认目录：

```bash
python3 -m ship_inspector pipeline
```

每个阶段都可用 `--output-json path.json` 保存终端摘要。各阶段也接受 `--synth-dir`、`--calib-dir`、`--report-dir`、`--db-dir` 自定义路径。

## 合成数据

固定随机种子控制钢底色、纵向焊缝、焊缝波纹、锈蚀斑块、涂层剥落、焊瘤、独立阴影条带和图像噪声。默认生成 12 幅 `256×192` RGB PNG，并按固定划分选出 8 幅校准图和 4 幅独立测试图。

每幅图像同时落盘标注 JSON，字段包括：

- `class`：`rust`、`coating_spall`、`weld_bead`
- `class_cn`：锈蚀、涂层剥落、焊瘤
- `bbox`：像素坐标 `[x1, y1, x2, y2]`，右下边界为开区间
- `severity`：严重程度，1–3
- `flags`：`edge_weld`、`shadow_over`、`tiny` 等退化标签
- `degradation_tags`：整幅图的 `rust_on_weld_edge`、`shadow_over_rust`、`tiny_rust`、`shadow_stripes`

生成器在部分图像中把阴影直接覆盖在锈蚀上，并保留贴焊缝锈斑与极小锈点，用于检验分数校准和位置修正。

## 候选提取与初始分数

`calib/candidates_calibration.json` 与 `calib/candidates_test.json` 包含：

- 按类别分组的 `grouped_by_class` 完整候选列表，以及扁平 `candidates`
- 候选外包框 `bbox`、预测类别和 `initial_confidence`
- `color_offset`（平均颜色偏移）、`texture_roughness`（局部纹理粗糙度）、`compactness`（区域面积/外包框面积）
- 辅助特征（红度、暗度、亮度、灰度）和像素面积

检测流程先用颜色、亮度与局部纹理对比度产生候选像素簇，清理极小噪声簇并合并邻近簇，再从候选区域计算三类特征与类别分数。外包框保留小额外扩，模拟初始检测器的框扩张。类别样本较少或分数全部雷同时，后续会回退到未校准分数。

## 温度缩放与可靠性

校准只使用独立校准集。对类别 `c` 的初始置信度 `p` 使用：

```text
f(p, T) = sigmoid(logit(p) / T)
```

以候选框与同类标注框 IoU 达到 `--match-iou` 的样本为正确样本，最小化二元负对数似然。参数 `T` 在 `[0.05, 20]` 的 log 空间用有界黄金分割搜索，始终为正。

以下情况返回 `fallback`，`temperature=1.0`、校准置信度等于初始置信度，并写清原因与类别：

- 类别样本数小于 `--min-class-samples`
- 类别候选分数全部雷同
- 类别没有候选

可靠性曲线按 10 个置信度箱统计每箱样本数、平均置信度和实测正确率，ECE 按样本比例加权。校准阶段写校准集曲线；评估阶段写留出测试集曲线：

```text
report/reliability_curve.csv
report/evaluation.json
```

## 按类别位置修正

每个类别估计四个有界参数：

```text
center_dx, center_dy, scale_w, scale_h
```

修正后的框中心沿原框宽高偏移，宽高分别乘以正缩放比。校准集上 IoU 达到 `--regression-iou` 的同类匹配样本作为优化对，采用有界坐标下降最大化平均 IoU。输出包括训练对数量、修正前后平均 IoU、参数边界和参数版本。

`calib/located_calibration.json` 与 `calib/located_test.json` 为所有候选应用该类参数，包括未匹配标注的候选；`extrapolated` 标记外推项，`shift_px` 为修正框中心位移。

## 复核清单

测试集复核清单位于 `report/review_queue.json`，按校准置信度升序，首项 `review_priority=1`。任一条件成立即入清单：

- `calibrated_confidence` 低于阈值
- 修正后 IoU 仍低，且修正前后 IoU 增益不足
- 修正框中心位移超过像素阈值

每条包含类别、修正后框、校准置信度、位置误差 `1 - IoU`、位移、修正前后 IoU、触发代码和中文原因。`report/review_queue_calibration.json` 同时给出校准集清单，便于对照。

## 测试评估

评估器强制检查校准图与测试图没有交集，并输出：

- 测试集总体及逐类别的校准前后可靠性曲线和 ECE
- 逐类别修正前后平均 IoU、匹配样本 IoU 与真阳性数量
- 复核清单条目数、真实缺陷数/占比、前 10 条占比
- 阴影混杂锈蚀复核条目的真实缺陷占比
- 分数校准与位置修正的改善归因

改善归因比较 ECE 向零闭合和平均 IoU 向一闭合的相对比例，结果为 `score_calibration`、`location_correction`、`combined` 或 `inconclusive`。

当前固定种子的默认运行示例：

```text
测试 ECE             0.1695 -> 0.0677
测试平均 IoU         0.3416 -> 0.6001
复核清单             11 条，其中真实缺陷 8 条（72.7%）
主要改善来源         分数校准
```

## SQLite 持久化

```bash
python3 -m ship_inspector persist
python3 -m ship_inspector persist
python3 -m ship_inspector history --segment SEG-0006
python3 -m ship_inspector persist --force-new
```

数据库表包括：

- `segment_snapshots`：按航次/分段保存参数版本、清单版本、负载版本、上一版本和复用计数
- `calibration_params`：逐类别温度、状态、回退原因
- `location_params`：逐类别中心偏移和宽高缩放
- `review_items`：当前及历史版本的复核清单

同一航次与分段再次保存相同参数和清单时，不插入重复快照，而是增加 `reuse_count` 并返回 `reused=true` 和从数据库读回的参数。参数或清单版本变化时写新快照，旧快照及子表保留，`previous_snapshot_id` 指向上一版本，`is_current` 仅标记当前版本。查询同一 `segment` 的不同航次快照即可跨航次比较锈蚀范围演变。

## 退出码

- `0`：成功，包括按规则返回的“不可校准/回退”结论
- `2`：命令行参数错误
- `3`：缺少必要输入文件
- `4`：数据校验或业务规则失败
- `5`：SQLite 持久化失败
- 其他非零值：未预期执行失败

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖温度样本不足/分数雷同回退、过度自信温度拟合、ECE 分箱、端到端指标改善、类别分组候选特征、复核排序、SQLite 复用与历史保留、缺失输入业务退出码。
