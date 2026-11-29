# 数字展馆轮播播控流水线

本项目从固定种子样本开始，完成历史影像与多轨口述录音的统一时基、帧率转换、50 场隔行反交错、像素宽高比校正、按纹理活动性分配码率、三终端封装，以及 ffmpeg/ffprobe 解码回验。所有时间计算使用整数 tick，所有结果可在本地重复生成。

交付重点不是“生成一个视频文件”，而是每个阶段都能从报告定位到可复算的：

- 阶段/片段/终端；
- 源时间戳、tick、目标帧号、音频采样点；
- 场序分数、抖动像素值、转换方式；
- 有效画面矩形、宽高比误差、黑边外溢像素；
- 码率分配、实测码率、解码器参数；
- 音画标记偏差、同步问题分类；
- 增量产物签名、复用哈希与逐采样比较结果。

## 环境

- Linux / WSL Ubuntu
- Python 3.10+
- NumPy
- ffmpeg / ffprobe（需要 `libx264` 与 AAC 编码器）

```bash
python3 -m pip install -r requirements.txt
sudo apt-get install -y ffmpeg
```

## 一键运行

```bash
./run_example.sh
```

脚本会依次生成样本，执行原始全量包、修订全量包、修订增量包和超预算压力包，并输出：

```text
artifacts/demo/
├── summary.json
├── sample/
└── bundles/
    ├── full_original/
    ├── full_revised/
    ├── incremental_revised/
    └── stress_over_budget/
```

正常包的终端验证应为 `pass`；`stress_over_budget` 是故意注入的异常链路，应包含 `TERM_BUDGET_INFEASIBLE` 和终端预算超限证据。

## 样本

固定种子默认 `20261130`。`generate-samples` 会生成：

```bash
python3 -m exhibit_pipeline generate-samples --out data/sample --seed 20261130
```

- `media/clips/*.npz`：带阶段闪帧标记的历史影像帧序列。
- `media/audio/*.wav`：16-bit PCM、48 kHz、口述与环境声两条单声道母版。
- `project.json`：12 秒、6 个阶段的主工程。
- `project_revised.json`：S2/S3 边界和条形屏预算修订工程。
- `project_over_budget.json`：条形屏预算不足的压力工程。
- `truth/ground_truth.json`：阶段时刻、实际场序、抖动与像素宽高比真值。
- `curation/stage_markers.csv`：策展阶段标记，含一条故意缺失的素材时间戳。

样本覆盖：

| 阶段 | 时长 | 源格式 | 异常/校正 |
|---|---:|---|---|
| stage_01 | 2 s | 24p、方形像素、4:3 画面 | 24→30 使用混合插帧 |
| stage_02 | 2 s | 25p、SAR 4:3、显示 16:9 | 音频注入 +27.3 ms |
| stage_03 | 2 s | 30p、方形像素 | 时间戳缺失；音频注入约 1 帧 |
| stage_04 | 2 s | 50i、实际 `top_first` | 干净场序 |
| stage_05 | 2 s | 50i、实际 `bottom_first`、误标 `top_first` | 场序错标 |
| stage_06 | 2 s | 50i、`top_first` | 行扫描抖动 |

三类终端：

| 终端 | 画幅 | 音频 | 总码率预算 |
|---|---:|---|---:|
| 投影幕 | 960×540, 16:9 | stereo, 48 kHz | 6500 kbps |
| 条形屏 | 1280×360, 32:9 | mono, 44.1 kHz | 3600 kbps |
| 圆厅环幕 | 1200×400, 3:1 | 5.1, 48 kHz | 8000 kbps |

## 命令

构建并自动回验：

```bash
python3 -m exhibit_pipeline build \
  --config data/sample/project.json \
  --out out/full
```

回验已有包：

```bash
python3 -m exhibit_pipeline verify --bundle out/full
```

基于旧包做增量构建：

```bash
python3 -m exhibit_pipeline build \
  --config data/sample/project_revised.json \
  --out out/incremental \
  --reuse-from out/full
```

全量/增量逐帧逐采样比较：

```bash
python3 -m exhibit_pipeline compare \
  --left out/full_revised \
  --right out/incremental \
  --report out/incremental/reports/incremental_compare.json
```

读取诊断清单：

```bash
python3 -m exhibit_pipeline diagnose --bundle out/full
```

## 关键产物

```text
bundle/
├── manifest.json
├── timeline/
│   ├── crosswalk.csv
│   ├── terminal_crosswalk.csv
│   ├── timebase_calibration.csv
│   ├── frame_conversion.csv
│   ├── conversion_summary.csv
│   ├── interlace_analysis.csv
│   ├── geometry_correction.csv
│   └── bitrate_allocation.csv
├── reports/
│   ├── audio_remap.csv
│   ├── av_sync.csv
│   ├── terminal_verification.csv
│   ├── terminal_diagnostics.csv
│   ├── verification_report.json
│   ├── diagnostics.csv
│   ├── diagnostics.json
│   ├── groundtruth_compare.json
│   └── reuse_report.json
└── packages/<terminal>/
    ├── manifest.json
    ├── program.mp4
    └── segments/
        ├── stage_01.mp4
        ├── stage_01.wav
        └── ...
```

每个 `stage_XX.mp4` 为该终端可独立解码的 H.264/AAC 片段；`program.mp4` 由同终端片段无损拼接。`stage_XX.wav` 是封装前 16-bit PCM，便于逐采样比较和定位响度/同步处理。

## 实现规则

### 时间基准

- 整数时基：`90000 Hz`。
- 目标视频：`30/1 fps`，每帧 3000 tick。
- 阶段起点同时映射为时间 tick、目标帧号和 48 kHz 采样点；终端音频采样点按各自采样率单独计算。
- 源素材位置使用有理数记录，例如 `187/1`，避免跨帧率时浮点漂移。
- 缺失素材时间戳按 `clip.archive_start_us + source_in_s*1e6` 回填，并产生 `TIMESTAMP_MISSING_RECOVERED`。

### 帧率与场序

- 24→30 使用线性混合插帧；25/30/50→30 使用最近时刻取帧。
- `frame_conversion.csv` 每输出帧记录 `method`、`is_interpolated`、`counts_as_real_for_bitrate`。
- 插帧不参与纹理活动性和码率统计：`conversion_summary.csv`、`bitrate_allocation.csv` 均带排除标记。
- 50i 通过相邻场运动差的离散系数判定场序；正确场序的时间步长更稳定。
- 扫描抖动通过固定垂直配准条逐行横向质心 MARD 检测，输出像素值、阈值和异常场数。
- 反交错只在同一场内做垂直插值（bob），不混用另一场，输出 50p 后再统一到目标时基。

### 几何与码率

- 源显示宽高比：`width * SAR / height`。
- 所有终端采用 contain 校正：保持显示宽高比、方形输出像素，只允许容器内留边。
- `geometry_correction.csv` 给出计划内容矩形、有效 DAR 误差和边界溢出。
- `terminal_verification.csv` 从实际解码帧测量有效画面 bbox，并与计划矩形、内容 DAR 和黑边阈值比较。
- 每个终端的可用视频码率 = `总预算 × (1 - 封装余量) - 音频码率`。
- 按绝对纹理档位为每个阶段独立分配码率，超预算时回退到带最低码率约束的水位分配；预算低于所有阶段最低码率之和时产生 `TERM_BUDGET_INFEASIBLE`，并阻断终端预算验证。

### 音频与同步

- 口述与环境声按阶段切片，音频标记峰值与画面闪帧标记独立检测。
- 每个阶段先估计并扣除源音画偏移，再做 BS.1770 风格 K 加权积分响度对齐。
- 声道重映射：
  - stereo：口述等功率居中，环境声左右展开；
  - mono：口述主导向单声道下混；
  - 5.1：口述进中置，环境声分配至前/后环绕并生成低频通道。
- 超差分类规则：
  - 偏移接近整数目标帧步长且残差 ≤ 2 ms：`frame_timebase`；
  - 其他超差：`audio_resample_direction`。
- 阶段音频会按各终端采样率重采样（条形屏 48→44.1 kHz），报告记录方向、偏移样本和校正量。
- 最终 `terminal_verification.csv` 用解码后的闪帧时间与 2 kHz 点击音时间计算 `av_offset_ms`，容差 20 ms。

### 增量重算

- 片段签名包含：流水线版本、目标帧率、阶段 tick/时长/起点、marker、片段文件哈希、检测场序、终端完整规格、分配码率、阶段成品 PCM 哈希。
- 整条音频母版哈希不进入片段签名，因此其他阶段的音频修订不会使无关片段失效。
- 相同签名的片段和 WAV 使用硬链接（不可用时复制）复用，再校验 SHA-256。
- `compare` 对全量与增量包逐阶段比较解码视频帧 MD5、PCM 全部采样、采样率/声道数；并检查所有应当复用的片段确实字节一致。

## 预期异常与验收

正常样本中以下诊断会保留证据但不阻断成品：

- `TIMESTAMP_MISSING_RECOVERED`：stage_03。
- `FIELD_ORDER_LABEL_MISMATCH`：stage_05，检测为 `bottom_first`。
- `SCAN_JITTER_DETECTED`：stage_06。
- `AV_SYNC_SOURCE_OFFSET_EXCEEDED`：stage_02/03，分别指向重采样方向与帧时基问题；成品已校正。

压力样本 `project_over_budget.json` 预期出现：

- `TERM_BUDGET_INFEASIBLE`；
- `TERMINAL_BUDGET_EXCEEDED`；
- 对应终端验证状态 `fail`。

`reports/groundtruth_compare.json` 会与人工真值比较阶段 tick、实际场序、抖动、几何误差和注入的音频偏移。

## 测试

```bash
PYTHONPATH=. python3 -m unittest -v tests.test_core
```

测试覆盖整数时基、24p 插帧计数、50i 错标/抖动判定、几何 contain 与 DAR 误差、同步问题分类和阶段响度。
