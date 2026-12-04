# 民俗祠堂仪式双耳还原 — 使用与验收说明

本仓库把 README 中的业务要求实现为一个可运行的 Python 包 `ritual_binaural`
与仓库内命令行脚本 `render_ritual.py`。所有数据由固定种子的本地生成器产出，
无需联网或外部素材。

## 1. 环境准备

需要 Python 3.10+（开发环境为 Ubuntu 26.04 / Python 3.14），安装
NumPy 与 soundfile（测试用 pytest）：

```bash
python3 -m pip install -r requirements.txt
# 或使用环境中已有的共享解释器 /home/liang/.feedback/python-base/bin/python3
python3 -c "import numpy, soundfile; print(numpy.__version__, soundfile.__version__)"
```

## 2. 一键流程

```bash
# 1) 生成固定种子题面数据（data/room.json、data/events.json、data/tracks/*.wav）
python3 render_ritual.py generate

# 2) 只做结构化校验（坐标/材质编号/采样率等，失败返回业务码 JSON，不渲染）
python3 render_ritual.py validate

# 3) 全量渲染：双耳 WAV + diagnostics.json/md + snapshots/snapshot_v1.json
python3 render_ritual.py render

# 4) 端到端验收（几何手算核对、DSP、错误码、快照、增量一致性）
python3 render_ritual.py acceptance
# 等价：python3 scripts/run_acceptance.py；报告写入 output/acceptance_report.json

# 5) 材质修改后的增量重算（示例：右山墙 mat_brick_dark 1k/2k 吸声增强）
python3 render_ritual.py update-material \
  --override data/override_xplus.json \
  --prev-out output \
  --out output/run_xplus_edit

# 6) 重新载入快照时校验参数指纹 / 材质版本
python3 render_ritual.py verify-snapshot \
  --snapshot output/snapshots/snapshot_v1.json \
  --room data/room.json

# 单元测试
python3 -m pytest tests/ -q
```

默认路径均相对于仓库根目录：`data/room.json`、`data/events.json`、
`data/tracks/`、输出到 `output/`。所有命令在成功时向 stdout 打印一个
`{"ok": true, ...}` JSON 摘要；业务错误向 stderr 打印
`{"ok": false, "error": {"code": ..., "message": ..., "details": ...}}`
并以退出码 `2` 结束（未预期错误码 `E_INTERNAL`、退出码 1）。

## 3. 数据格式

### `data/room.json`（`ritual-room/v1`）

- `dimensions_cm`: `{x, y, z}` 正整数厘米；坐标约定 x=面宽、y=进深
 （`y=0` 入口墙，`y=Ly` 神龛墙）、z=高度（`z=0` 地面，`z=Lz` 天花）。
- `surfaces`: 六个面 `x_minus/x_plus/y_minus/y_plus/z_minus/z_plus`，
  每个面给出 `material_id`，必须在 `materials` 表登记。
- `materials`: 材质编号 -> `name/version/absorption`，`absorption` 必须含
  125/250/500/1000/2000/4000 Hz 六个倍频程带系数，取值 `[0,1]`。
- `listener`: `position_cm`（整数厘米且在厅内）、`facing_deg`
  （0° 朝向 +y，正向右转朝 +x）、`head_radius_cm`（默认 9）。
- `sources`: 声源列表，含 `id/name/track/position_cm/gain` 与可选的
  `dry_wet/pre_delay_ms/early_gain/tail_gain`。
- `render`: `early_window_ms`（早期反射窗，默认 80）、`tail_decay_db`、
  `tail_onset_rms`、`ild_max_db`、`reflection_gain_mode`
  （`one_minus_alpha` 默认，反射幅度按 `∏(1-α)` 累乘；
  `sqrt_energy` 为物理压力系数 `∏√(1-α)`）、`dry_wet`、各通道增益、
  `pre_delay_ms`、`master_ceiling`、`segment_count`、`conv_block_new`。
- `seed` 与顶层 `sample_rate`（必须与全部干声 WAV 一致）。

### `data/events.json`（`ritual-events/v1`）

`events[]` 每项含 `event_id/source_id/track/start_s/gain/label`，
可选 `offset_s/duration_s`。事件把声源的双耳产物按仪式时刻放到时间轴；
同一声源可出现多个事件。

### `data/tracks/*.wav`

单声道干声（本任务生成器产出 48 kHz 32-bit float WAV）。若读入立体声
会先下混为单声道；采样率与房间声明不一致即报 `E_SAMPLE_RATE_MISMATCH`。

### 材质修改文件（override）

```json
{ "surfaces": { "x_plus": { "absorption": {"1000": 0.30, "2000": 0.32},
                             "material_version": "mat-brick-dark-v2" } } }
```

也支持 `{"materials": {"<id>": {"absorption": {...}, "version": ...}}}`。
未列出的频带保留原值；修改会推进材质版本号并改变房间参数指纹。

## 4. 输出产物

一次 `render --out <run>` 写出：

- `binaural_render.wav`：最终双耳立体声（48 kHz float），经峰值归一与
  上限保护；
- `sources/<source_id>.wav` 与 `<source_id>.json`：每个声源的双耳产物与
  完整指标（镜像表、RT、ILD/ITD、能量占比、相关度、输入指纹、WAV 哈希）；
- `diagnostics.json`：全量机器可读诊断（房间指纹、Sabine RT、每个声源的
  全部镜像到达时刻/方向/幅度链、全局能量占比、L/R 相关度、20 段能量分布）；
- `diagnostics.md`：研究员可读中文报告；
- `snapshots/snapshot_v1.json`：版本化快照（格式
  `ritual-binaural-snapshot/v1`、序号 `vN`、房间参数指纹、材质版本、
  各声源能量占比与产物哈希）。

`update-material` 额外写出 `incremental_report.json` 与
`snapshots/snapshot_vN.json`，其中 `decisions[]` 逐项给出
`recomputed/reused` 状态、判定依据、命中的修改面反射路径与哈希。

## 5. 算法要点与验收对应

- **镜像声源（`ritual_binaural/geometry.py`）**：在整数厘米格点轨道
  `{2kD±s}` 上枚举早期窗半径内的全部镜像，用展开直线穿网格面确定反射
  阶数与面序列；到达时刻由整数坐标差的欧氏距离除以声速精确计算，相对
  直达的延迟写入 `arrival_delay_s/tap_sample`；方位角/仰角相对听音点
  朝向基矢计算。阶数上限由 `D_max = d_direct + c·T_early` 与几何界
  `k ≤ floor(D_max·Σ1/L_i)+3` 共同决定，窗口截断即阶数上限，无写死阶数。
- **Sabine 尾音（`acoustics.py`）**：`RT60_b = 0.161·V / Σ(S_face·α_b)`
  逐倍频程带计算；尾音为分频段、按各带 RT 指数衰减的确定性随机噪声
  （共享基底 + 左右独立扩散分量），RNG 种子由房间种子 + 声源 id 派生；
  尾音 IR 前 `round(T_early·sr)` 个样本为零，起始点与早期窗截断时刻
  严格对齐。
- **快速卷积（`dsp.py`）**：自实现重叠保留法 FFT 卷积，与
  `numpy.convolve` 逐样本一致（测试覆盖短/长 IR/稀疏 IR）。早期反射与
  尾音分别卷积、各自保留独立立体声通道；直达按方位做 ILD 增益与
  Woodworth/耳距 ITD 延迟；按声源 `dry_wet` 等功率混合并加预延迟，
  混合后做峰值能量归一防止多阶叠加削波。
- **诊断（`pipeline.py`/`report.py`）**：输出直达/早期/尾音能量占比
  （按声源分量归因，三者和为 1）、最终双耳皮尔逊相关度、分段时窗
  RMS/能量占比；每个声源给出方位偏角，可直接与声源排布表比对。
- **增量（`pipeline.py:run_incremental_update`）**：修改某面材质后，
  对每个声源枚举窗内镜像路径；若任一路径序列经过被修改面（或被改材质
  附着的面）则整声源用新参数重算，否则从上一运行复制 WAV/指标并校验
  快照哈希。验收脚本在 40 ms 窗 + 右山墙修改场景下验证分区为
  5 个重算（钹/鼓/众诵/领诵/唢呐）与 1 个复用（大锣，其 x_plus 一阶
  反射 40.08 ms 落在 40 ms 窗外），且重算声源与干净全量重算逐样本相等、
  复用声源与上一版逐样本相等。
- **快照校验（`snapshot.py`）**：重新载入时重算当前房间指纹与材质版本，
  不一致即抛 `E_SNAPSHOT_FINGERPRINT_MISMATCH` 并提示重新渲染；
  快照格式版本不符抛 `E_SNAPSHOT_VERSION_UNSUPPORTED`。

## 6. 业务码

`E_ROOM_FILE_NOT_FOUND`、`E_ROOM_INVALID_JSON`、`E_ROOM_SCHEMA_UNSUPPORTED`、
`E_ROOM_DIMENSION_INVALID`、`E_COORD_NOT_INTEGER`、`E_COORD_OUT_OF_BOUNDS`、
`E_SURFACE_MISSING`、`E_MATERIAL_UNREGISTERED`、
`E_MATERIAL_COEFFICIENT_INVALID`、`E_SAMPLE_RATE_MISMATCH`、
`E_TRACK_NOT_FOUND`、`E_TRACK_LOAD_FAILED`、`E_EVENTS_INVALID`、
`E_EVENT_SOURCE_UNKNOWN`、`E_EVENT_TRACK_MISMATCH`、`E_OVERRIDE_INVALID`、
`E_SNAPSHOT_NOT_FOUND`、`E_SNAPSHOT_INVALID_JSON`、
`E_SNAPSHOT_VERSION_UNSUPPORTED`、`E_SNAPSHOT_FINGERPRINT_MISMATCH`、
`E_RENDER_FAILED`、`E_INTERNAL`。

## 7. 自测结果

- `python3 -m pytest tests/ -q`：19 项测试全部通过（几何手算、OLS 一致性、
  声像符号、错误码、小型端到端确定性与增量不变量）。
- `python3 scripts/run_acceptance.py`：37 项端到端检查全部通过，报告见
  `output/acceptance_report.json`。
