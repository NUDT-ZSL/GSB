# 多声部档案响度均衡与增量复核

本程序用于多声部演奏录音的逐小节响度测量、遮蔽量核对、目标响度/峰值约束下的声部增益求解、残余电平跃变检测、受限声部小节标记，以及单声部参数调整后的局部重算与逐采样全量对照。

实现只依赖 NumPy，全部参数和固定种子都来自 JSON。相同配置重复运行会生成逐字节一致的 PCM、乐谱真值与逐小节功率。

## 环境

WSL Ubuntu + Python 3.10 以上：

```bash
python3 -m pip install -r requirements.txt
```

当前环境已安装 NumPy；`requirements.txt` 固定了最低版本。

## 快速开始

```bash
# 完整演示：生成固定种子样本、全量分析、局部重算、逐采样对照、验收
python3 main.py

# 或使用模块入口
python3 -m voicebalance demo --config configs/demo_archive.json --out out

# 只生成固定种子 PCM 与真值
python3 -m voicebalance generate --config configs/demo_archive.json --out out

# 生成并做一次全量分析，写入版本快照
python3 -m voicebalance analyze --config configs/demo_archive.json --out out

# 基于最新快照调整单声部/小节，只重算依赖范围并做逐采样全量对照
python3 -m voicebalance adjust --out out --voice 2 --bars 1 --target-db -8
python3 -m voicebalance adjust --out out --voice 2 --bars all --gain-delta-db 2

# 验收检查
python3 -m voicebalance verify --config configs/demo_archive.json --out out

# 单元测试
python3 -m pytest -q
```

`python3 main.py` 无参数时等价于运行 `demo` 子命令。默认输出目录为 `out/`。

## 输入配置

配置见 `configs/demo_archive.json`。主要字段：

```json
{
  "seed": 20261206,
  "sample_rate": 48000,
  "beats_per_second": 2.0,
  "bars": [
    {
      "index": 1,
      "beats": 4,
      "melody_voice": 1,
      "targets_db": {"1": -10.0, "2": -13.0, "3": -14.0},
      "dynamic_range_limit_db": 10.0
    }
  ],
  "voices": [
    {
      "id": 1,
      "name": "主旋律",
      "gain_db": 0.0,
      "notes": [
        {
          "bar": 1,
          "pitch": 72,
          "start_beat": 0.0,
          "duration_beats": 1.0,
          "amplitude": 0.26
        }
      ]
    }
  ],
  "weak_segments": [
    {
      "id": "weak_inner_bar2",
      "voice": 2,
      "bar": 2,
      "start_beat": 0.0,
      "duration_beats": 4.0,
      "attenuation_db": -24.0
    }
  ]
}
```

约束与默认值：

- 小节按 `beats_per_second` 与拍数换算为整数采样边界，首小节必须从采样 0 开始，小节边界连续。
- 每个小节必须为每个声部提供 `targets_db`，目标响度单位为 dBFS（满幅归一化后的 20×log10(RMS)）。
- `dynamic_range_limit_db` 是该声部小节内短时帧电平 `max-min` 的上限。
- `weak_segments` 的 `attenuation_db <= 0`，按小节内拍位置换算到采样区间后施加固定衰减。
- 音高用 MIDI 编号；频率由十二平均律换算。固定种子只控制音符初相，保证逐字节复现。

## 输出文件

运行 `demo` 后主要产物：

| 路径 | 内容 |
| --- | --- |
| `out/voices/voice_<id>.wav` | 各声部整数 PCM（16-bit mono） |
| `out/voices/voice_<id>.npy` | 与 WAV 对应的归一化浮点 PCM |
| `out/voices/voice_<id>_int16.npy` | 各声部 int16 PCM 数组 |
| `out/mix.wav`, `out/mix.npy` | 各声部求和后的混录版本（带全局防削波缩放） |
| `out/mix_int16.npy` | 混录版本 int16 PCM 数组 |
| `out/score.json` | 乐谱声部标注解析后的采样级音符、弱奏段与相位 |
| `out/truth.json`, `out/bars.csv` | 每小节/声部真实功率、RMS、响度、峰值、弱奏标记 |
| `out/analysis/measurements.json` | 加窗短时能量积分、功率、响度、帧数、动态范围 |
| `out/analysis/loudness.csv` | 逐小节逐声部响度表（含与真值的误差） |
| `out/analysis/masking.json`, `masking.csv` | 遮蔽量清单、主旋律参考、弱奏段覆盖核对 |
| `out/analysis/weak_coverage.csv` | 注入弱奏段逐项命中核对 |
| `out/analysis/gains.json`, `gains.csv` | 目标/所需/实际增益、峰值回退、输出电平 |
| `out/analysis/levels.csv` | 峰值限制后的逐小节逐声部电平表 |
| `out/analysis/limits.json`, `limits.csv` | 动态范围超限、增益触顶清单与建议范围 |
| `out/analysis/jumps.json`, `jumps.csv` | 小节接缝、弱奏起止及弱奏内部的残余跃变清单 |
| `out/gained/` | 增益后 PCM（当前轮） |
| `out/snapshots/gained_vNNNN/` | 每个快照版本对应的增益后 PCM，保留历史基线 |
| `out/snapshots/snapshot_vNNNN.json` | 增益方案、电平表、受限清单、跃变与弱奏覆盖的版本快照 |
| `out/snapshots/latest.json` | 最新快照 |
| `out/snapshots/changes.json` | 最近两轮版本差异（增益/受限状态/目标变化） |
| `out/incremental/` | 调整参数、受影响集合、局部增益、全量增益、逐采样对照与摘要 |
| `out/incremental/local_gained_vNNNN/` | 局部重算轮的增益后 PCM |
| `out/verify/acceptance.json` | 验收报告 |

## 测量与求解口径

### 逐小节响度

对每个声部/小节切片，按 `window_length`、`hop_length` 取帧。每帧使用 Hann 窗 `w`：

```text
frame_power = sum(w^2 * x^2) / sum(w^2)
bar_power   = mean(frame_power)
loudness_db = 10 * log10(bar_power)
```

重叠帧取平均而不是累加，因此帧移变化不会改变绝对功率标定。`truth.json` 中的 `true_power` 是同一小节原始浮点 PCM 的均方功率；验收会核对测量响度与真值误差。

### 遮蔽量

每个小节以 `melody_voice` 的测得响度为参考：

```text
masking_db = melody_loudness_db - voice_loudness_db
```

清单包含全部声部小节；主旋律条目以 `is_melody_reference=true`、`masking_db=0` 作为参考行。注入的弱奏段逐一与清单核对，输出 `present_in_masking_manifest`、`visible_after_measurement` 与汇总 `all_weak_segments_covered/all_weak_segments_visible`。

### 增益与峰值

```text
required_gain_db = target_db - input_loudness_db (+ 可选人工 gain_delta_db)
peak_limit_gain_db = 20*log10(ceiling / input_peak)
applied_gain_db = min(required, peak_limit, max_gain_db)
```

若 `peak_limit_gain_db < required_gain_db`，记录 `peak_limited=true` 并按峰值约束回退增益。输出量化 PCM 时会再次用峰值上限截断，避免四舍五入越界。目标可达时 `target_reached=true`；触顶/回退/动态范围超限时写入 `limits.json` 并给出 `recommended_gain_db_range` 与 `recommended_target_db_range`。

动态范围定义为该小节该声部短时帧电平的 `max-min`。标量增益会同时抬升峰值与 RMS，不会改变该范围；因此超限只标记并建议压缩/重录，不能靠单增益修复。

### 残余跃变

候选位置：

- 相邻小节接缝；
- 每个弱奏段的起止采样；
- 弱奏段内部按检测帧移滑动的检查点。

每处在左右各取 `detection.window_length/2` 的短时 RMS，计算电平差；同时计算相邻采样绝对差。任一超过阈值即写入清单，包含位置、所属小节、声部、弱奏段编号、左右电平、电平差、采样跃变量与触发原因。

## 局部重算与全量对照

调整 `--voice V --bars B [--target-db T] [--gain-delta-db G]` 后：

1. 用量测缓存保留未受影响声部小节，只重新测量并求解 `(V,B)`；
2. 增益后 PCM 只替换 `(V,B)` 切片，其余采样逐字节复制上一轮结果；
3. 跃变检测对依赖集合重算：`(V,B)` 的左右接缝分别属于结果键 `B-1`、`B`，因此依赖集合为 `{B-1,B}`（存在时）；
4. 从同一原始声部 PCM、同一配置状态从零全量重算；
5. 逐声部与混录按 16-bit PCM 逐采样比较，记录 SHA-256；若不同，定位首个分歧采样及其小节/声部/两边的采样值。

`incremental/summary.json` 中的 `recomputed_gain_cells`、`reused_gain_cells`、`recomputed_measurement_cells`、`recomputed_detection_cells` 用于审计局部重算范围。正常结果应输出“无分歧”。

## 快照与版本

每个快照包含配置指纹、逐小节增益、输入/输出电平、受限状态、跃变清单与弱奏覆盖。`SnapshotStore` 按版本号单调递增保存，`changes.json` 比较最新两轮并报告：

- `version_changed`；
- `config_changed`；
- `gain_changed_cells`；
- `limit_status_changed_cells`；
- `target_changed_cells`。

每轮增益后 PCM 保存到独立 `gained_vNNNN/` 或 `local_gained_vNNNN/` 目录，旧快照仍可复核。

## 验收

`python3 -m voicebalance verify` 会检查：

- 内嵌逐小节声部功率与加窗响度测量一致；
- 纯正弦声部可达到目标响度，且输出峰值不超过满幅上限；
- 纯正弦峰值约束触发时增益确实回退；
- 注入弱奏段全部出现在遮蔽清单中且可测得遮蔽；
- 弱奏段边界/内部跃变被检测；
- 调整后局部重算与从零全量重算逐采样一致。

演示配置当前验收结果为 10/10 通过，增量对照无分歧。
