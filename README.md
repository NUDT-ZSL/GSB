# 手语数学课时：确定性样本生成 · 四声道空间声像 · 遮挡诊断与一致性校验

面向特殊教育学校手语数学录制场景的本机程序：按固定种子生成手势视频帧、
词汇标签与口播事件，从帧序列切出手势区域建立声源对象，跟随观看者头部朝向
计算四声道增益并渲染整数 PCM，同时标注字幕安全区遮挡、输出跳变/分箱/重算/
守恒等可复算报告。全程只读写本地文件，运行期仅依赖 NumPy 与 Python 标准库，
不访问网络、不依赖外部视频或音频文件。

## 环境准备（Python 3.10 + NumPy）

推荐使用 `uv` 准备 Python 3.10 虚拟环境（仓库已按此验证：CPython 3.10.22 + NumPy 2.2.6）：

```bash
uv python install 3.10
uv venv --python 3.10 .venv
.venv/bin/python -m pip install -r requirements.txt
```

也可以使用系统 Python 3.10：

```bash
python3.10 -m venv .venv && .venv/bin/pip install numpy
```

代码同时兼容 Python 3.10+ 与较新的 Python/NumPy（已在 3.14 + NumPy 2.5 上试跑通过）。

## 快速开始

在项目根目录直接运行主脚本，一次完成「生成样本 → 字节级复现核对 → 提取声源 →
空间增益与 PCM 渲染 → 分箱/跳变/遮挡分析 → 局部重算 → 解析核对 → 诊断可视化 →
验收与报告」：

```bash
.venv/bin/python run_pipeline.py
```

可选参数：`--seed 20261206 --out outputs`。主脚本退出码为 0 当且仅当全部验收项通过。

也可以分步运行两个入口脚本：

```bash
# 1) 样本生成入口（默认写入 outputs/sample）
.venv/bin/python scripts/generate_samples.py --seed 20261206 --out outputs/sample

# 2) 渲染入口（读取样本，产出全部派生结果与报告）
.venv/bin/python scripts/render_audio.py --sample outputs/sample --out outputs

# 3) 独立验收脚本（重跑流水线并逐项断言）
.venv/bin/python tests/test_acceptance.py
```

## 目录结构

```
run_pipeline.py              # 根目录主脚本（生成+渲染+校验+报告）
scripts/generate_samples.py # 样本生成入口
scripts/render_audio.py     # 渲染与分析入口
tests/test_acceptance.py     # 验收脚本（真值框/解析方位/遮挡/局部重算/守恒/PCM）
requirements.txt
signmath/
  config.py      # 固定参数（帧率、分辨率、视场、声道布局、阈值、容差）
  rng.py         # 计数式 SplitMix64 确定性哈希/噪声
  samples.py    # 样本生成器、像素绘制、真值框、轨迹、样本读写
  extraction.py  # 时序中值背景、帧差、最大连通域外接框、声源对象与包络
  spatial.py     # 坐标/方位公式、头部旋转、VBAP、球面距离衰减、四声道增益
  audio.py       # 确定性谐波样音合成 + 四声道 int16 PCM WAV 渲染/读回
  analysis.py    # 方位分箱、焦点跳变、主声像摘要、CSV/JSON 写出
  occlusion.py   # 字幕安全区 × 手势区域重叠检测与调整标记
  recompute.py   # 改口播时刻/头部朝向的局部重算 vs 全量重算
  verify.py      # 独立标量解析方位公式、能量守恒与越界清单
  diagnostics.py # 逐帧 JSONL 标注 + 每帧 PPM 叠加图 + 联系表
  acceptance.py  # 八项验收检查
  report.py      # consistency_report.json / .md
  pipeline.py    # 端到端编排与文件清单
outputs/                      # 运行产物（见下）
```

## 样本与产物

默认种子 `20261206`，样本为 `160×120` RGB、`25 fps`、共 200 帧（8.0 s），
包含 5 个词汇手势（`一 / 加 / 二 / 等于 / 三`）与 6 个口播事件：

- `outputs/sample/frames.npy`：`(200,120,160,3)` uint8 整数像素帧（含确定性传感器噪声）。
- `outputs/sample/head_trajectory.npy`：`(200,2)` 头部轨迹 `[偏航角(偏振角)°, 俯仰角°]`。
- `outputs/sample/subtitle_rects.npy`：`(200,4)` 字幕安全区逐帧矩形 `[x,y,w,h]`。
- `outputs/sample/truth.json`：词汇标签、口播事件（时刻/时长/强度/基频）、
  每个手势的**逐帧矩形动作区域真值** `gt_boxes`、坐标约定与配置。
- `outputs/checks/determinism/rerun_sample/`：同种子第二次生成的样本，用于逐字节比对。

派生结果：

- `outputs/analysis/source_objects.json`、`active_sources.csv`：逐时刻 × 声源对象清单
  （提取框、世界/头部方位仰角、距离、权重、`pan_*`、`gain_FL..RR`）。
- `outputs/audio/gain_curve.npy` / `gain_curve.csv`：逐帧四声道增益曲线（全部声源求和的混合视图与主声像摘要）；
  `focus_gain_curve.npy` 为当前焦点声源的 `(T,4)` 增益曲线；
  `source_gains.npy` 为 `(T,S,4)` 每声源增益，`pan_gains.npy` 为归一化 VBAP 系数。
- `outputs/audio/quad_4ch_s16le_44100.wav`：44.1 kHz、4 声道、16-bit 小端整数 PCM。
- `outputs/analysis/azimuth_bins.csv` / `azimuth_bin_distribution.json`：水平方位 24 箱能量分布；
  `focus_jumps.json/.csv`：焦点切换跳变时刻；`pan_summary.csv`：逐帧主声像方位与能量占比。
- `outputs/occlusion/occlusion_per_frame.csv`、`occlusion_marks.json`：逐帧重叠指标与调整条目，
  每条标记带 `sound_source_id` / `associated_focus` 关联声源对象。
- `outputs/checks/recompute_timing.json`、`recompute_head.json`、`recompute_summary.json`：
  局部重算与全量逐帧比对。
- `outputs/checks/verification.json`：解析方位核对、能量守恒误差与 `out_of_bounds_times` 越界清单。
- `outputs/checks/acceptance.json`：八项验收的逐项证据与结论。
- `outputs/diagnostics/annotations.jsonl`：每帧声源方位/主声像/重叠的结构化标注；
  `diagnostics/annotated/frame_XXXX.ppm`：每帧叠加图（绿/黄/青/品红/橙=五个提取框，
  蓝=字幕安全区，红=重叠区，顶部黑条=方位标尺与声源/主声像标记）；`contact_sheet.ppm` 联系表。
- `outputs/report/consistency_report.md` / `.json`：可复算渲染一致性报告；
  `outputs/manifest.json`：全部产物 SHA-256 清单。

## 算法与约定

- **确定性**：帧噪声使用计数式 SplitMix64 哈希流（不依赖 NumPy 随机流版本），
  轨迹与绘制全部为确定算术；序列化不带时间戳。同一题种子两次运行的帧、真值、轨迹
  以及整棵 `outputs/` 树均逐字节一致（已用递归 SHA-256 验证）。
- **真值隔离**：`gt_boxes` 只写入 `truth.json` 并被 `tests/` 与验收模块读取；
  提取链路 `extract_gesture_boxes` 只接收 `frames` 与词汇标签帧区间。
- **区域提取**：时序中值估计静态背景 → 最大通道帧差（阈值 14）→ 最大 4-连通分量
  外接框；再按口播事件的攻击-保持-释放包络生成对象有效区间与强度映射。
- **坐标与方位**：图像 x 向右、y 向下；世界坐标 X 右、Y 上、Z 指向观看者，屏幕在 Z=-D；
  `az=atan2(X,-Z)`（正向右），`el=atan2(Y,hypot(X,Z))`（正向上）；
  头部偏航正角=视线左转、俯仰正角=上看；声源方向按 `d_head=R_x(-φ)R_y(-ψ)d_world` 旋转。
- **四声道平移**：声道为头坐标系 `FL/FR/RL/RR`，方位 `[-45°,45°,-135°,135°]`；
  VBAP 取方向与声道基向量正投影并归一化到平方和为 1（相邻 90° 扬声器对等价标准 VBAP）；
  球面幅度衰减 `att=r_ref/r`（`r_ref=1 m`，`r_min=0.3 m`）；最终
  `g_{t,i,k}=w_i(t)·att_i(t)·pan_{i,k}(t)`。
- **遮挡标记**：交集面积相对手势框比例 ≥10% 记为遮挡帧；连续帧聚合成条目，
  按最大比例与持续帧数给出 `move_subtitle_safe_area`（强/长）或 `move_gesture_window` 建议。
- **局部重算**：平移 S0 口播 +0.40 s（受影响 30 帧）或给第 60–110 帧偏航 +25°
  （51 帧）；仅重算受影响行并与基线拼接，再与修改后全量结果逐帧比较。
- **独立核对**：`verify.py` 用标量 `math` 展开的解析旋转公式独立复算方位/仰角；
  每帧每声源核对 `Σ pan²≈1` 与 `Σ g²≈(w·att)²`（容差 `1e-10`），越界时刻写入清单。

## 当前样本的验收结果（种子 20261206）

- 字节级复现：两次生成 4 个核心文件哈希全部一致，整棵输出树两次运行递归哈希一致。
- 提取 vs 手工真值：165 个手势帧全部比对，框中心最大误差 0 px、平均 IoU = 1.0。
- 解析方位：GT 框中心公式 vs 流水线世界方位一致；头部旋转 165 组最大角度差 ≈ `1.1e-14°`。
- 遮挡：提取框与 GT 框重算得到相同标记（`src_S3` 帧 130–164、最大重叠 62.1%，
  建议移字幕；`src_S4` 帧 170–194、最大重叠 48.7%，建议移字幕），并关联 `src_S3/src_S4`。
- 跳变时刻：帧 54（2.16 s，`S0→S1`，124.2°）、帧 93（3.72 s，`S1→S2`，55.9°）、
  帧 133（5.32 s，`S2→S3`，41.1°）、帧 173（6.92 s，`S3→S4`，104.5°），均超过 25° 阈值。
- 局部重算：两种修改的最大增益差均为 `0.0`（容差 `1e-9`），结论一致。
- 能量守恒：1000 项检查最大误差 ≈ `3.3e-16`，越界清单为空；方位越界为空。
- PCM：WAV 为 4 声道 / 44100 Hz / 16-bit / 352800 帧，四路均有真实能量。
- `tests/test_acceptance.py` 与 `run_pipeline.py` 退出码均为 0，8/8 验收项 PASS。

## 复算提示

所有阈值、种子、轨迹关键帧、声道布局都集中在 `signmath/config.py` 与
`signmath/samples.py`；修改后重跑 `run_pipeline.py` 即可刷新全部产物与报告。
报告 `outputs/report/consistency_report.md` 内含跳变表、遮挡清单、重算结论、
守恒越界项与完整复算命令。
