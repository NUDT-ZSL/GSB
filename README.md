# 多机位疏散演练时间线归并组件

本工程把异步起录、不同帧率、存在时钟漂移和丢帧的多机位演练记录，归并为一条共同时间基线上的可回放时间线。结果同时保留时钟拟合点、来源帧区间、覆盖证据、阶段边界、口令/动作错位核验、逐机位缺口和真值比对，便于教员逐段评讲与归档。

实现只依赖 Python 3.10+ 与 NumPy。音频检测、重采样、分段互相关和时钟拟合均在本地完成，不上传素材。

## 快速开始

```bash
python -m pip install -r requirements.txt

# 1. 固定种子生成样本工程（四机位、四阶段、独立真值）
python -m drill_timeline generate samples/drill_demo --seed 20261130 --force

# 2. 分析并输出完整结果
python -m drill_timeline analyze samples/drill_demo \
  --out samples/drill_demo/analysis

# 3. 用独立真值复核，差异超过容差时返回非零退出码
python -m drill_timeline verify samples/drill_demo \
  samples/drill_demo/analysis

# 4. 端到端自检：真值核验 + 局部重算/全量重算一致性
python -m drill_timeline selftest --seed 20261130
```

也可使用 `python main.py ...`，或安装后使用 `drill-timeline ...`。

## 工程格式

`generate` 生成以下结构：

```text
samples/drill_demo/
  project.json                    # 工程清单、机位、脚本、安装清单
  ground_truth.json               # 仅供核验，分析程序不读取其真值字段
  reference/body_recorder.wav     # 单声道随行记录仪参考音轨
  cameras/<camera_id>/
    frames.npy                    # (N,H,W,3) uint8 RGB 整数像素
    timestamps_s.npy              # 每帧机位本地时间戳
    audio.wav                     # 机位录像音轨
  analysis/                       # analyze 输出
```

样本采用四个机位：

- `cam_lobby_fixed`：10 fps，较早起录，含内部丢帧和提前停机；
- `cam_stair_fixed`：12 fps，晚起录，含两段内部丢帧；
- `cam_body`：8 fps 随行记录仪，含内部丢帧；
- `cam_assembly_fixed`：5 fps，较晚起录，覆盖集结点清点。

不同机位使用不同时间戳原点、真实偏移与速率比，音轨采样率为 8/12/16 kHz。脚本预期时刻相对真实阶段边界故意存在偏差，口令中心时刻也不同于起音时刻。

## 输出文件

`analyze --out <dir>` 输出：

| 文件 | 内容 |
|---|---|
| `result.json` | 汇总快照，包含版本、全部子报告与修正重算记录 |
| `clock_sync.json` | 参考音轨检测、逐机位互相关点、一次线性拟合参数、残差、低置信原因 |
| `composite_segments.json` | 合成分段、来源机位、机位内取用区间、来源帧区间、覆盖证据 |
| `composite_segments.csv` | 便于导入剪辑软件/表格的分段索引 |
| `phase_timeline.json` | 四阶段共同时间边界、边界帧、吸附依据、音频区间 |
| `cue_alignment.json` | 口令落点、动作落点、跨机位情况、错位量、原因分类 |
| `completeness.json` | 逐机位有效时长占比、起录延迟、丢帧/停机缺口及补拍建议 |
| `truth_comparison.json` | 与生成器独立真值的逐项误差、容差、具体机位/分段定位 |
| `validation.json` | 缺字段、采样率、帧率、时间戳单调性等可定位错误 |
| `version.json` | 当前快照版本、上一版本与输入摘要 |

### 时钟模型

每个机位拟合：

```text
共同时间 = intercept_s + rate_ratio * 机位本地时间
```

`fit_points` 保留每个同步标记的参考时刻、机位时刻、分段互相关值、预测值、残差和是否内点。标记少于 4 个、平均相关不足、残差 RMS 超限或速率比异常时，机位列标为 `low_confidence`，但仍保留拟合证据。

### 覆盖与缺口

覆盖选择在阶段边界处分段，并以安装清单阶段优先级、固定/随行角色、分辨率、帧率、同步置信度和脚本首选机位评分，通过动态规划选择来源机位并惩罚频繁切换。相邻合成段满足：

```text
segment[i].end_s == segment[i + 1].start_s
```

各机位起录延迟、内部丢帧和结束缺段逐项写入 `completeness.json`，不会因为其他机位补位而从报告中消失。若整场没有任何机位覆盖某区间，合成分段会显式生成 `uncovered: true` 的无源段。

### 阶段与错位

阶段起始边界在脚本预期时刻附近寻找随行记录仪检测到的口令起音：

- 命中口令时使用 `audio_cue`，记录吸附误差与音频区间；
- 未命中时使用 `script_expectation`；
- 若口令候选破坏阶段先后顺序，则回退到 `script_expectation_order_corrected`；
- 阶段结束边界使用下一阶段吸附后的起点，末尾阶段使用脚本结束时刻或附近口令。

`cue_alignment.json` 会把“口令所在的合成来源机位”和“画面动作所在机位”分别列出。原因分类包括 `cross_camera_handoff`、`action_latency`、`cue_not_detected`、`low_sync_confidence` 和 `coverage_gap`。

## 修正与局部重算

支持两类修正：

1. 单机位时间戳修正：同时移动帧与音轨、仅移动视频、仅移动音频，或直接给定首帧时间；
2. 阶段脚本调整：移动某阶段的预期起点/终点。

命令行重复参数：

```bash
python -m drill_timeline analyze samples/drill_demo \
  --out samples/drill_demo/analysis_v2 \
  --previous samples/drill_demo/analysis \
  --timestamp-fix cam_assembly_fixed:VIDEO=0.04 \
  --script-adjust assembly.START=0.08 \
  --script-adjust assembly.END=0.08
```

也可以使用 JSON 文件：

```json
{
  "timestamp_fixes": {
    "cam_assembly_fixed": {"video_delta_s": 0.04},
    "cam_body": {"audio_delta_s": 0.01}
  },
  "script_adjustments": {
    "assembly": {"start_delta_s": 0.08, "end_delta_s": 0.08}
  }
}
```

```bash
python -m drill_timeline analyze samples/drill_demo \
  --out samples/drill_demo/analysis_v2 \
  --previous samples/drill_demo/analysis \
  --corrections corrections.json
```

重算按“机位时间戳 → 同步标记/拟合 → 阶段边界 → 合成分段”的闭合路径标记影响范围：

- 未受影响的机位拟合、阶段和分段直接沿用上一版；
- 受影响的阶段和来源分段重新计算；
- `result.json.recompute` 同时列出复用与重算对象；
- 每次输入组合生成稳定的 `v-...` 版本号，`--full-recompute` 可用于强制全量对照。

局部重算与全量重算只允许在 `reused` 运行标记上不同，分析内容必须一致；`selftest` 会对此做自动断言。

## 真值核验

`ground_truth.json` 由生成器独立写入，包含真实时钟截距/速率比、阶段边界与逐机位边界帧、真实丢帧区间、有效覆盖区间及首选机位。分析程序仅在最后比对阶段读取它。

默认容差：

| 项目 | 默认容差 |
|---|---|
| 时钟截距 | 30 ms |
| 速率比 | 0.00025 |
| 阶段边界时间 | 110 ms |
| 阶段边界帧 | 1 帧 |
| 覆盖缺口边界 | 170 ms |
| 分段机位内区间反算 | 80 ms |

可用 `--tolerances tolerances.json` 覆盖，例如：

```json
{
  "clock_offset_s": 0.02,
  "phase_boundary_s": 0.08,
  "gap_boundary_s": 0.12
}
```

每条超差项都包含 `check`、`location`（机位或分段 ID）、估计值、真值、误差与容差。

## 测试

```bash
python -m pytest -q
```

测试覆盖：真值全项核验、合成边界单调性、四阶段顺序、局部重算与全量一致性、非单调时间戳/缺字段机位的隔离处理。
