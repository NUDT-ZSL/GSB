# 固定工位操作录像离线分析内核

本仓库实现一套可离线、可重复运行的工序分析内核：从固定种子生成的 PNG 帧序列中检测手部、工具、工件交互区域，稳健切分阶段，与标准工序模板做保序对齐，判定遗漏、顺序倒置和阶段回退，并把遮挡严重或对齐代价过高的片段送入人工复核。所有判定、阶段摘要和逐帧交互证据都会写入本地 SQLite，可按步骤编号或时刻回看。

计算只依赖 Python 3、NumPy 与 Pillow；数据库使用标准库 `sqlite3`，不访问网络、不使用 GPU。

## 快速开始

```bash
python3 -m pip install -r requirements.txt

# 一键生成样本、运行六案例基准、写 SQLite、回看遗漏/回退/倒置证据并验收
python3 run_analysis.py demo

# 自动化测试
python3 -m unittest discover -s tests -v
```

`demo` 成功后输出：

- `artifacts/benchmark_report.json`：基准统计报告
- `artifacts/mixed_result.json`：混合工况完整分步判定
- `artifacts/analysis.sqlite`：运行、阶段、对齐、判定、复核和逐帧证据
- `artifacts/inspect_step7.json`：按遗漏步骤回看
- `artifacts/inspect_time_2s.json`：按回退时刻回看
- `artifacts/inspect_inversion_step3.json`：按倒置步骤回看
- `artifacts/acceptance_report.json`：验收检查清单

也可用 `main.py`、`run.py`、`python3 -m gsb` 或 `python3 run_analysis.py` 作为等价入口。

## 常用命令

```bash
# 重新生成固定种子基准片段
python3 run_analysis.py generate --force

# 分析单个样本目录并持久化
python3 run_analysis.py analyze samples/mixed \
  --out artifacts/mixed_result.json \
  --db artifacts/analysis.sqlite

# 在全部人工基准片段上计算阶段偏差、对齐准确率和遗漏查准/查全
python3 run_analysis.py benchmark --samples-dir samples \
  --out artifacts/benchmark_report.json \
  --db artifacts/analysis.sqlite

# 按步骤、时刻或运行标识回看证据
python3 run_analysis.py inspect --db artifacts/analysis.sqlite --step 7 --case mixed
python3 run_analysis.py inspect --db artifacts/analysis.sqlite --time 2.0 --case mixed
python3 run_analysis.py inspect --db artifacts/analysis.sqlite --step 3 --case inversion
python3 run_analysis.py inspect --db artifacts/analysis.sqlite --list-runs

# 模板校验；缺字段或跳转成环时返回非零退出码和可读业务错误
python3 run_analysis.py validate-template \
  templates/WST-BOLT-INSPECT-v1.json
```

默认配置为 `config/default.json`，默认模板为 `templates/WST-BOLT-INSPECT-v1.json`。命令行支持 `--config` 与 `--template` 覆盖。

## 目录结构

```text
config/default.json                 检测、分段、对齐、判定、复核和基准阈值
templates/WST-BOLT-INSPECT-v1.json  八步标准工序与视觉判据
samples/                            固定种子合成片段
  <case>/manifest.json              分析输入：fps、颜色先验、工位空间先验
  <case>/frames/*.png               160×120 手部/工具/工件色块与噪声帧
  <case>/truth.json                 基准评估专用人工真值
gsb/detection.py                    帧差、颜色区域、连通域、遮挡可见比例
gsb/segmentation.py                 防抖阶段切分、面积转折、阶段摘要
gsb/template.py                     模板载入与缺字段/环校验
gsb/alignment.py                    保序动态规划、跳步/回退代价、代价分解
gsb/findings.py                     遗漏、倒置、回退及置信度/降级
gsb/review.py                       遮挡与高对齐代价复核片段
gsb/storage.py                      SQLite 持久化与按步骤/时刻回看
gsb/samples.py                      确定性样本生成器
gsb/benchmark.py                    基准指标与报告
tests/test_pipeline.py              端到端与错误分支测试
```

## 输入格式

每个样本目录至少包含一个 `manifest.json`。关键字段：

```json
{
  "case_id": "mixed",
  "fps": 12.0,
  "frame_count": 92,
  "template_id": "WST-BOLT-INSPECT-v1",
  "frames": ["frames/frame_0000.png", "..."],
  "priors": {
    "colors": {
      "hand": [235, 150, 130],
      "workpiece": [185, 170, 45],
      "tools": {
        "wrench": [35, 85, 220],
        "driver": [220, 65, 45],
        "gauge": [45, 200, 105]
      }
    },
    "expected_area": {
      "hand": 504,
      "workpiece": 3100,
      "tools": {"wrench": 624, "driver": 520, "gauge": 736}
    },
    "spatial": {
      "workpiece": [68, 31, 62, 50],
      "tool_zones": {"wrench": [45, 20, 35, 68]}
    }
  }
}
```

若未提供 `frames`，按 `frames/frame_*.png` 或目录内图像顺序发现帧。`manifest.json` 与 `truth.json` 分离：分析内核只读 manifest，真值只由基准评估器读取。

标准模板要求每个步骤声明：

```json
{
  "step_no": 3,
  "name": "顺时针拧紧",
  "allowed_transitions": [4],
  "criteria": {
    "tool_category": "wrench",
    "hand_required": true,
    "contact_level": 2,
    "workpiece_contact_required": true,
    "min_tool_visible_ratio": 0.12,
    "min_interaction_strength": 0.55
  }
}
```

加载时校验步骤序号唯一、正整数，跳转目标存在且无环，所有视觉判据字段存在且类型合法。错误信息会定位到具体步骤和字段/环路径；模板无效时分析会在产生任何遗漏结论前终止，退出码为 `2`。

## 处理口径

- **交互检测**：按每帧颜色距离分类手部/工具/工件；连通域给出候选框；帧差给出运动支持；区域颜色直方图与先验色匹配。工具可见面积除以先验面积得到 `visible_ratio`。即使工具被手部大面积覆盖，仍保留部分可见框或先验框，并写 `partially_visible`、`fully_occluded`、`tool_visible_ratio`，不会静默丢弃该帧。
- **阶段切分**：用平滑后的工具类别、手部存在性、接触等级构造关键状态；状态需连续确认，单帧跳变被视为抖动。另对交互面积显著且持续的转折做补充切分候选。回退造成的时间上重复阶段不会被合并。边界帧是下一阶段的首帧。
- **保序对齐**：对每个阶段和模板步骤计算视觉状态偏差，加权得到匹配代价。动态规划路径按时间保序，可由声明跳转、未声明跳步、回退和重复；累计代价等于所有匹配代价与转移代价之和，每项匹配均给出 `components` 偏差分解与权重。
- **判定**：未在路径出现的步骤产生遗漏候选；若阶段匹配、可见比例、对齐代价综合置信度低于阈值，状态降级为 `uncertain_missing`，不直接判为遗漏。目标步骤在路径中曾出现过且发生回退时判为回退；目标步骤此前未出现且相邻顺序递减时判为倒置。
- **人工复核**：可见比例连续低于阈值达到最少帧数形成遮挡片段；阶段匹配代价超过阈值的阶段形成高代价片段；相邻/重叠片段合并。每条复核片段含起止帧与时刻、原因、涉及步骤、最小可见比例和最大对齐代价。每条遗漏均带 `in_review` 与 `review_clip_ids`。

## 基准与指标

六个固定种子案例：

| 案例 | 帧数 | 已知工况 |
| --- | ---: | --- |
| `normal` | 72 | 标准八步，含单帧手部抖动 |
| `skip` | 72 | 跳过步骤 7 |
| `inversion` | 71 | 步骤 4 → 3 顺序倒置 |
| `rollback` | 102 | 步骤 3 → 2 回退重做后返回 3 |
| `occlusion` | 74 | 步骤 3、6 严重遮挡 |
| `mixed` | 92 | 跳步 7、回退 3→2、首段与复做严重遮挡 |

`benchmark_report.json` 输出：

- 阶段边界在容差内的精确率/召回率/F1、平均与最大帧偏差、秒级偏差
- 阶段对齐准确率与逐阶段真值/预测步骤对照
- 逐帧对齐准确率
- 已确认遗漏的查准/查全/F1；低置信遗漏单独列出
- 倒置位置对与回退步骤对的 F1
- 遮挡帧覆盖率、遮挡区间覆盖率及复核片段统计
- 汇总均值与全部通过标志

当前内置基准在默认配置下：边界平均偏差 `0` 帧、阶段/逐帧对齐准确率 `1.0`、遗漏/倒置/回退 F1 `1.0`、遮挡帧覆盖率 `1.0`。

## SQLite 回看

数据库包含 `runs`、`stages`、`alignment_pairs`、`findings`、`finding_links`、`frame_evidence`、`review_clips` 七张表。

运行标识由输入 manifest、逐帧图像哈希、配置、模板和算法版本的规范化摘要生成。同一输入重复运行会复用同一 `run_id`，并在同一事务中替换该运行的记录；判定、对齐路径和回看结果与上次逐字段一致。

`inspect` 返回：

- 运行摘要与模板编号
- 与查询步骤/时刻相关的阶段摘要
- 完整对齐路径及每对匹配代价分解
- 相关遗漏/倒置/回退结论及 `_storage` 索引字段
- 相关复核片段
- 相关时间区间内逐帧交互区域、可见比例与交互强度

例如，`inspect_step7.json` 可看到步骤 7 遗漏两侧的阶段 6/8、累计对齐路径和 22 帧交互证据；`inspect_time_2s.json` 可看到回退区间、相关复核片段与逐帧证据。

## 可调阈值

主要参数在 `config/default.json`：

- `detection.color_distance_max`、`contact_level_thresholds`
- `segmentation.state_confirm_frames`、`min_stage_frames`、`area_change_threshold`
- `alignment.weights`、`transition_cost`、`review_cost_threshold`
- `review.tool_visibility_threshold`、`min_low_visibility_frames`、`merge_gap_frames`
- `findings.low_confidence_threshold`、`omission_weights`
- `benchmark.boundary_tolerance_frames` 与通过阈值

修改阈值后可重复运行 `benchmark` 对照指标；基准报告和判定记录均采用规范化 JSON 输出，便于逐次比较。
