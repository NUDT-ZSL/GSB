# 吉他修削/材料离线诊断工具

本项目面向制琴师工坊的本机离线分析。输入为单声道试奏 WAV、逐音标注、
面板/背板厚度与箱体尺寸、材料密度与含水率、同型号参考样本及固定种子
合成真值。工具逐音估计基频、谐波结构、前三个共振峰与音色明暗度，
再依据尺寸/材料证据区分修削因素、材料因素和组合因素，输出逐音诊断、
建议清单、跳过原因及精度/配对验收报告。

运行依赖只有 Python 3 和 NumPy，不需要联网或音频云服务。

## 环境准备

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
```

## 快速开始

仓库已包含生成好的本地数据和报告。要重新生成固定种子数据并执行完整流程：

```bash
python3 scripts/generate_samples.py --out-dir data --seed 20261204
python3 -m guitar_analysis all --data-dir data --out-dir reports
```

也可以使用便捷入口：

```bash
python3 run_analysis.py all --data-dir data --out-dir reports
```

只做诊断、不跑真值验收：

```bash
python3 -m guitar_analysis analyze --data-dir data --out-dir reports
```

`all`/`evaluate` 在合成精度或修削/材料配对验收失败时返回非零退出码。

## 本地输入

`data/guitars.json` 是数据集清单。每个琴/样本记录含：

- `sample_rate`、`recording`、`annotation`
- `model`、`role`、`reference_id`
- `panel`：`thickness_mm`、分区厚度、`density_kg_m3`、`moisture_pct`
- `back`：背板厚度、密度、含水率
- `body`：箱体长、上/中/下宽、深度、弦长
- `resonance_owners`：F1/F2/F3 对应的零件归属（如 `panel`、`back`）

`data/annotations/*.json` 是该样本的逐音标注：

```json
{
  "guitar_id": "G-001",
  "recording": "audio/G-001.wav",
  "declared_sample_rate": 48000,
  "notes": [
    {
      "note_id": "01-82p41",
      "start_s": 0.32,
      "end_s": 1.77,
      "target_hz": 82.41,
      "register": "low"
    }
  ]
}
```

`register` 可使用 `low`/`mid`/`high`；缺省时按目标音高推断。

`data/config.json` 可覆盖默认分析参数。关键参数包括分析帧长/帧移、
自相关浊音阈值、音分跳变阈值、倒谱 lifter、共振峰频率刻度与峰值
显著性阈值，以及归因/验收容差。

`data/truth/synthetic_truth.json` 内嵌合成音的已知基频偏差、共振峰中心、
带宽和谐波衰减斜率。`data/truth/paired_truth.json` 内嵌修削前后共振峰
偏移方向、预期归因和纯材料变化样本的禁止归因。

## 处理方法

### 逐音与逐帧

1. 按标注起点/终点和录音实际采样率切出音段。
2. 以 8192 点 Hann 窗、512 点帧移计算幅度谱。
3. 对归一化自相关峰做抛物线插值估计基频；仅浊音帧写 `f0_hz` 与
   `cents_from_target`，清音帧显式写 JSON `null`。
4. 相邻浊音帧音分跳变超过阈值时，将跳变两侧帧标为 `unstable`，
   并输出 `unstable_segments` 时间区间。

### 谐波与共振峰

- 谐波包络按基频整数倍取局部谱峰，并对 H1 逐次归一化。
- 对有效帧的对数幅度谱先剔除谐波线，再做低频倒谱 lifter 平滑。
- 在 `formants.grid_step_hz` 声明的固定频率刻度上寻找局部峰，
  追踪 F1-F3，输出中心频率、-3 dB 带宽和峰显著性。
- 输出 `harmonic_decay_slope_db_per_harmonic`、
  `decay_magnitude_db_per_harmonic`、高低次谐波能量差及谱质心/
  谐波质心等明暗度指标。

所有步骤无随机数、无动态时间戳，同一输入与参数重跑时报告字段逐项一致。

## 归因规则

对每个成功分析的音，将估计共振峰与同型号参考样本按零件归属对齐：

- **修削因素**：面板厚度低于参考超过容差，且高次谐波衰减显著增大
  （衰减斜率增大或高/低次谐波能量差显著下降）。
- **材料因素**：面板含水率高于参考超过容差，且 F1/F2 低频共振整体下移。
- **组合因素**：上述两类证据同时成立；输出修削/材料百分比贡献区间。
- **待复核**：关键证据缺一项或方向未形成闭环；只给补充测量建议，
  不进入修削清单。

建议条目均包含目标共振峰、依据的记录键值、调整部位、动作及预期
共振峰偏移方向。修削/音梁建议进入 `carving_worklist`；材料去湿建议进入
`material_control_list`；待复核仅进入 `review_list`。

## 输出

```text
reports/
├── diagnosis.json              # 全量逐音诊断（含逐帧数据）
├── diagnosis.md                # 制琴师可读摘要
├── precision.json              # 合成精度指标
├── precision.md                # 精度与验收摘要
├── pair_validation.json        # 修削前后与材料对照校验
├── guitars/<guitar_id>.json    # 按琴输出
└── registers/<guitar_id>-<register>.json  # 按琴+音区输出
```

逐音结果包含 `pitch`、`harmonic_envelope`、`harmonics`、`formants`、
`brightness`、`diagnosis` 和 `suggestions`；逐帧结果包含绝对/音内时间、
基频、浊音位、自相关置信度、目标音分偏差、音高不稳标记和跳变量。

## 业务错误码

单个音失败时写入 `skipped_notes`，带业务码、说明、详细原因和失败阶段，
其余音继续处理。

| 业务码 | 含义 |
|---|---|
| `GDA-E001` | 标注缺失或缺少 `target_hz`/起止时刻等必填字段 |
| `GDA-E002` | 标注采样率与录音头实际采样率不一致 |
| `GDA-E003` | 有效谐波不足或未能稳定追踪三个共振峰 |
| `GDA-E004` | 音段中没有可分析浊音帧 |
| `GDA-E005` | 音频缺失、格式不支持或不是单声道 |
| `GDA-E006` | 起止时刻无效、越界或音段过短 |
| `GDA-E007` | 有效谐波不足，无法拟合衰减斜率 |
| `GDA-E008` | 缺少尺寸与材料记录 |

仓库内 `G-EDGE` 样本覆盖 E001/E002/E003/E004/E006，便于核对跳过报告格式。

## 验收

执行 `python3 -m guitar_analysis all --data-dir data --out-dir reports`
后当前固定种子数据的验收结果为：

- 合成音基频音分误差：平均绝对 0.458，最大 1.160（容差 3.0）。
- 三个共振峰频率误差：平均绝对 3.856 Hz，最大 16.228 Hz（容差 18 Hz）。
- 谐波衰减误差：平均绝对 0.159，最大 0.659 dB/harmonic（容差 1.5）。
- 修削前后 F1/F2/F3 均正确判为 `up`，归因与建议方向匹配真值。
- 纯含水率变化样本全部判为 `material`，未出现 `carving` 或 `combined`。
- 组合样本 `G-003-combined` 全部判为 `combined`，并输出修削/材料贡献区间。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖真值精度、配对方向、纯材料误判、逐帧空值契约、音高不稳标记、
业务错误码、寄存器/特征记录、逐字段重跑一致性。

## 使用边界

本工具用于同型号琴的相对比较，不应把不同箱体型号或不同拾音链的绝对
共振峰直接互相比较。录音建议为单声道 PCM WAV，并在相同温湿度、
相同麦克风位置与增益下录制参考样本和复测样本。若真实录音的共振峰
长期落在待复核状态，应先检查标注、声卡采样率、录音信噪比和箱体记录
完整性，再决定是否修削。
