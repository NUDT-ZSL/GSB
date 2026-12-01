# 夜间多通道消防演练考评流水线

本项目实现一个可复现的合成多通道消防演练录音考评系统：固定种子生成包含警报、人员口令、破拆敲击、水枪喷射和混入设备噪声的多通道 WAV 与内嵌真值；随后完成分帧特征、事件检测、GCC/包络方位解算、预案时序匹配、遗漏/越序/未识别判定、Markdown 报告和 SQLite 持久化。

仅依赖 Python 3.10+、NumPy；SQLite 使用标准库 `sqlite3`，WAV 使用标准库 `wave`。

## 快速开始

```bash
cd fire_drill_review

# 可选：创建虚拟环境并安装 NumPy
./setup_env.sh

# 一键运行默认场景（生成 + 处理 + 报告 + SQLite）和内置验收
./run_demo.sh

# 或直接使用当前 Python 环境
python3 -m fire_drill_eval run-all \
  --sample-config configs/default_drill.json \
  --plan-config configs/plan_night.json \
  --output-dir outputs/default

python3 -m fire_drill_eval selftest --output-root outputs/selftest
python3 -m fire_drill_eval verify --output-dir outputs/default
```

如果未安装包，在项目根目录执行模块时可设置 `PYTHONPATH=.`；`run_demo.sh` 会自动优先使用 `.venv/bin/python`。

## 分步命令

```bash
python3 -m fire_drill_eval generate \
  --sample-config configs/default_drill.json \
  --output-dir outputs/default

python3 -m fire_drill_eval process \
  --audio outputs/default/recording.wav \
  --ground-truth outputs/default/ground_truth.json \
  --plan-config configs/plan_night.json \
  --sample-config configs/default_drill.json \
  --output-dir outputs/default
```

## 默认验收场景

默认配置为 16 kHz、6 声道、34 秒、种子 `20261202`，包含：

| 真值事件 | 类型 | 时间(s) | 方位(°) | 预案含义 |
|---|---|---:|---:|---|
| `TR-01-ALARM_EAST_01` | alarm | 1.40–6.20 | 78 | 匹配 `S1` 鸣响警报 |
| `TR-02-WATER_EARLY_01` | water | 4.20–16.80 | 142 | 提前水枪，构成越序证据，不分配给合规 `S4` |
| `TR-03-VOICE_COMMAND_01` | voice | 5.20–10.00 | 18 | 匹配 `S2` 疏散口令 |
| `TR-04-IMPACT_LATE_01` | impact | 15.80–17.20 | 318 | 晚于 `S3` 容差窗，判定 `S3` 遗漏（超时） |
| `TR-05-WATER_SCHEDULED_01` | water | 20.20–28.60 | 168 | 匹配 `S4` 水枪出水 |
| `TR-06-DEVICE_NOISE_01` | unknown | 30.00–33.00 | 32 | 进入未识别人工复核清单 |

最近一次端到端运行的合成真值核对结果为：6/6 事件配对，检测召回率和精确率均为 1.0；起点误差最大 0.26 s；方位误差最大约 2.62°；主方位解算与独立坐标/时延网格核算最大差异约 1.47°；一致性检查通过。

## 配置契约

### 样本配置 `configs/default_drill.json`

- `seed`：固定随机种子；相同配置重复生成的 `recording.wav` 与 `ground_truth.json` 逐字节一致。
- `sample_rate`、`channels`（4–8）、`duration_s`。
- `mic_layout`：每个测点必须有 `id`、`x`、`y`、`z`、`heading_deg`；坐标单位米，方位角约定为从阵列 `+x` 轴逆时针为正，`azimuth = atan2(y, x)`。
- `events[]`：可配置 `type`（`alarm/voice/impact/water/device_noise`）、`start_s`、`end_s`、`azimuth_deg`、`range_m`、`snr_db`、`params`、`planned_step_id`、`expected_match`。
- 重叠关系由事件时间区间和名义频带自动计算，并写入 `ground_truth.json` 的 `overlaps`。

### 预案配置 `configs/plan_night.json`

- 每个步骤必须有 `step_id`、`order`、`name`、`required_type`、`target_time_s`、`tolerance_s`。
- `work_point` 必须包含 `point_id`、`x_m` 或 `x`、`y_m` 或 `y`、`radius_m`、`azimuth_tolerance_deg`。
- 缺少时限容差或测点/作业点坐标时，程序抛出带具体步骤或测点编号的 `ConfigError`，不会产生无依据结论。

## 处理链

1. **确定性合成**：独立随机流生成宽带水声、双冲击破拆、周期窄带警报、谐波音节口令和设备噪声；按声源坐标到各麦克风的传播时延与衰减渲染多通道 WAV。
2. **分帧特征**：30 ms 帧长、10 ms 帧移；计算 8 个子带能量、谱平坦度、过零率、谱质心、峰值频率、窄带集中度、自相关谐波性和谱通量。
3. **候选与聚合**：按四类频谱先验计算帧评分；使用进入/退出双阈值、滞后扩展、类型化最短合并间隔和最短时长约束聚合事件；残余高能量帧进入 `unknown`，并做冲击包络形态复核。
4. **方位解算**：对事件窗口做类型相关带通；宽带水声使用 GCC-PHAT，冲击/口令/窄带设备使用 Hilbert 包络普通互相关；生成多个时窗/方法候选，按声类先验和几何残差选择。主解算使用方向余弦加权网格+黄金分割 refine；独立核算使用精确麦克风距离的二维源位置网格搜索。
5. **预案匹配**：按预案顺序逐步骤选择类型相符、起点位于 `target ± tolerance` 且未被占用的事件；同一事件只能归属一个步骤。未匹配原因分为 `no_matching_type`、`out_of_time_tolerance`、`occupied_by_higher_priority`。
6. **判定**：输出遗漏、事件对越序证据（步骤、事件、实际时刻差、重叠时长）和未识别事件频谱证据；步骤汇总为 `已完成/遗漏/越序`。
7. **持久化与报告**：SQLite 保存运行、真值、检测事件、定位、预案步骤、步骤结果、全部候选匹配、发现项和真值配对；Markdown 报告中的每个结论均带 `EV-xxx`、`F-OM-*`、`F-OO-*` 或 `F-UR-*` 编号与时刻。

## 主要输出

运行目录 `outputs/default/` 包含：

- `recording.wav`、`ground_truth.json`、`ground_truth_events.csv`、`ground_truth_overlaps.csv`
- `frame_features.csv`
- `events.csv`、`events.json`、`localization.csv`、`localization.json`
- `step_mapping.csv`、`event_step_mapping.csv`、`step_matching.json`、`mapping_candidates.csv`
- `timeline.csv`、`timeline.md`
- `omission_order.csv`、`findings.json`
- `unrecognized_events.csv`、`unrecognized_events.json`
- `truth_check.json`、`truth_matches.csv`
- `evaluation_summary.md`
- `fire_drill.sqlite3`、`consistency_check.json`、`run_manifest.json`

## SQLite 回看示例

```bash
sqlite3 outputs/default/fire_drill.sqlite3 \
  "SELECT step_id, summary_status, matched_event_id, reason_code FROM step_results ORDER BY step_id;"

sqlite3 outputs/default/fire_drill.sqlite3 \
  "SELECT finding_id, kind, step_id, event_id, related_step_id, related_event_id, delta_s FROM findings ORDER BY finding_id;"

sqlite3 outputs/default/fire_drill.sqlite3 \
  "SELECT event_id, solver_azimuth_deg, independent_azimuth_deg, geometry_cross_check_diff_deg, azimuth_confidence FROM localization;"

sqlite3 outputs/default/fire_drill.sqlite3 \
  "SELECT step_id, event_id, in_window, selected, reason FROM mapping_candidates WHERE step_id='S3';"
```

## 验收自检

`python3 -m fire_drill_eval selftest` 会在 `outputs/selftest/` 下生成：

- 两份同配置生成结果并比较 WAV/标注字节哈希；
- `ordered_baseline`：四个事件均在容差窗内且顺序正确；
- `missing_breach`：移除破拆事件，验证 `S3` 以 `no_matching_type` 遗漏；
- `default_replay`：验证重叠、紧邻、提前越序、超时遗漏、未知噪声、方位误差和报告/DB 一致性；
- 缺容差和缺麦克风坐标的可读错误定位。

测试可运行：

```bash
PYTHONPATH=. python3 -m pytest -q tests
```
