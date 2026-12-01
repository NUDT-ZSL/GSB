潜水教练在复盘学员的开放水域训练录像时，常被水体中悬浮颗粒的漂移与折射扰动带偏判断：学员的手势动作与身后水体、周围颗粒混在同一片画面里，教练难以确认某个手势阶段是否完成、何时切换到下一动作。录像只能整段回看，缺少可对照的运动证据。为了让手势识别建立在可解释的运动证据之上，需要一个本机运行的视觉分析内核：从水下训练帧序列与相机参数出发，估计逐像素运动，将画面按运动一致性拆分为潜水员主体、悬浮颗粒和水体背景三类运动层，在分层结果上恢复手部与躯干轨迹，检测手势阶段切换点并输出活动事件时间线，同时给出光流估计的质量报告与超阈值帧清单。输入序列与解析运动真值由固定种子程序生成，内含潜水员变动手势、颗粒漂移与背景扰动，便于逐帧核对。

任务环境与准备：
准备 Python 运行环境并安装 NumPy；帧渲染、光流求解、掩码聚类与报告输出均在本机离线执行，样本由固定种子生成器现场产生，无需外部数据。
在仓库根目录运行命令行入口，结果目录、超阈值帧清单与结果记录文件均由程序生成，回读校验在同一台机器上完成。

业务要求：
1. 实现固定种子的水下训练视频与解析真值生成器：逐帧绘制潜水员关节骨架与手部姿态、悬浮颗粒漂移场与水体扰动背景，并同步导出每像素的解析光流向量、三类运动层标签掩码以及关节像素坐标真值表；同一配置重复生成时，帧像素、光流数组与标签必须逐字节一致。
2. 对输入帧序列估计逐像素稠密光流，输出整型量化的二维运动向量场，并给每个像素附一个表示该处估计可靠性的置信度；光流求解需在同一套参数下可重复，且在对亮度恒定的合成帧对上与解析光流保持同向、幅值误差受控。
3. 依据光流方向与幅值的一致性聚类，并结合局部外观纹理特征，把每帧像素划分为潜水员主体、悬浮颗粒与水体背景三类运动层，输出带层编号的掩码与每层占比；在颗粒密集遮挡潜水员边缘的片段中，分层边界应贴合解析真值的层间交界而不错分到颗粒上。
4. 在分层掩码约束下提取潜水员的手部与躯干关节像素轨迹，逐段输出轨迹点序列与坐标，并统计每个关节轨迹的平滑度（相邻帧位移方向变化的分位数）与相对解析轨迹的漂移量；轨迹在颗粒短暂遮挡造成的掩码空洞处需按前后可见帧延续而非中断。
5. 根据手部运动的朝向与速度变化切分手势动作阶段，输出阶段起止帧、阶段内主导运动方向与阶段编号组成的时间线，并按时间线汇总观察到的活动事件；阶段切换点应与解析真值中手势变更的帧位置在容差内对应。
6. 以解析光流与解析层标签为参照，计算整段序列的平均光流端点误差和逐帧分层一致率，将端点误差或一致率越出入参所给阈值的帧标入超阈值清单，并输出含逐帧指标、阈值与清单的质量报告。
7. 把每段训练视频的分层掩码、关节轨迹与手势阶段时间线落盘为可回读的结果记录，回读后重新汇总出的层占比、阶段编号序列与轨迹点数必须与写入前一致；对同一段视频再次载入记录时不得把旧阶段与新阶段混拼。
8. 提供命令行入口，按参数字典一次完成生成、光流、分层、轨迹、阶段切分与质量报告全流程；当输入帧尺寸与生成器设定不符或相机参数缺失时，以非零整数退出码结束并向标准错误写入含 E_ 前缀业务码的说明，其余正常路径以零退出并输出结果目录。

验收：
用固定种子生成的解析光流与层标签核对端点误差与分层一致率，并检查手势阶段时间线与结果记录回读一致。

---

## 实现与运行（UVKernel 本机视觉分析内核）

本仓库已按上述需求实现完整离线内核，核心代码在 `uvkernel/`，仅依赖 NumPy 与 Python 标准库（PNG 由内置 `zlib` 写出，无需 PIL/OpenCV）。

**环境准备**

```bash
python3 -m pip install -r requirements.txt   # numpy>=1.24（当前环境为 2.5.5）
```

**一键全流程（在仓库根目录）**

```bash
python3 run_pipeline.py                 # 固定种子 20261202，256x192，64 帧
# 等价入口：python3 main.py 或 python3 -m uvkernel
```

正常路径退出码为 0，标准输出末尾打印 `PIPELINE_RESULT {...}` 与 `RESULT_DIR=<绝对结果目录>`，默认结果目录为 `results/uv_run/`（`results/LATEST.txt` 记录最近一次目录）。全流程约 1 分钟（稠密光流为窗式 SSD 块匹配）。

**按参数字典运行**

```bash
python3 run_pipeline.py -c params.json                 # JSON 参数（与默认值深合并）
python3 run_pipeline.py --params-json '{"seed":7}'     # 内联参数
python3 run_pipeline.py --seed 7 --output-dir results/run7
python3 run_pipeline.py --aepe-threshold 1.0 --agreement-threshold 0.95
python3 run_pipeline.py --strict-config -c full_params.json  # 配置即完整字典，不合并默认
```

主要参数：`seed/width/height/num_frames`、`camera{fx,fy,cx,cy}`（针孔相机，用于 3D 骨架投影）、`scene.particle_count`、`flow{block_radius,search_radius,...}`、`layers{...}`、`tracking{...}`、`gesture{turn_threshold_deg,switch_tolerance,...}`、`thresholds{aepe_max,layer_agreement_min}`、`output{dir,write_png_frames,write_overlays}`、`input_frames`（可选外部帧 `.npy/.npz/目录`，仅做尺寸预检）。

**结果目录内容**

- `frames.npy` / `frames/frame_XXXX.png`：生成的 uint8 帧序列（N,H,W,3）。
- `flow_true.npy`：解析光流（N-1,H,W,2 float32）；`labels_true.npy`：解析三层标签（0 背景 / 1 颗粒 / 2 潜水员）；`joints_true.npy`：关节像素真值（N,16,2）；`gesture_truth.json`：手势切换帧 `[12,26,40,52]` 与五阶段真值。
- `flow_int.npy`：整型量化稠密光流（int16）；`flow_conf.npy`：逐像素置信度（float32, [0,1]）。
- `layers.npy`：估计三层掩码；`cluster_labels.npy`：光流+纹理 K-means 聚类证据；`layer_ratios.json`：逐帧/平均层占比。
- `traj_points.npy`（N,10,2）、`traj_observed.npy`、`trajectories.json`：头/颈/胸/骨盆/双肩/双肘/双腕轨迹、可见段、遮挡间隔、转向分位数平滑度与相对解析轨迹漂移。
- `gesture_timeline.json`：阶段起止帧、主导方向（up/left/right/down/hold）、阶段编号、活动事件、与真值切换帧的容差匹配。
- `quality_report.json`、`per_frame_metrics.csv`、`over_threshold_frames.csv`：逐帧 AEPE 与分层一致率、阈值、超阈值清单。
- `result_record.json` + `sha256`：可回读结果记录；`readback_check.json`：回读重汇总（层占比/阶段编号序列/轨迹点数）一致性；`acceptance_summary.json`：内置验收结论。
- `visualizations/`：帧、真值/估计标签、光流色轮、轨迹骨架对照图。

**业务错误码（非零退出 + stderr 的 `E_` 前缀）**

- `E_CAMERA_PARAMS_MISSING`：`camera` 缺少正数 `fx/fy/cx/cy`（可用 `--strict-config` 传不完整配置复现）。
- `E_FRAME_SIZE_MISMATCH`：输入帧 HxW 与 `width/height` 设定不符（如 `python3 run_pipeline.py --input-frames /path/wrong.npy`）。
- `E_CONFIG_INVALID` / `E_INPUT_NOT_FOUND`：参数或输入路径非法。

**自检与验收**

```bash
python3 -m pytest tests/test_kernel.py -q     # 快速契约测试（确定性/光流方向/错误码/切分）
python3 scripts/acceptance_check.py          # 30 项端到端验收（含 CLI、指标、回读、隔离、错误路径）
```

固定种子生成器使用单一 `numpy.random.default_rng(seed)` 且消耗顺序固定，数组以无时间戳的 `.npy` 落盘：同一配置重复生成时帧像素、解析光流与标签逐字节一致（验收脚本自动比对）。当前默认种子的实测指标：平均 AEPE ≈ 0.68 px、平均分层一致率 ≈ 0.983、四个手势切换点检测为 `[10,27,40,53]`（真值 `[12,26,40,52]`，容差 ±2 内全部对应）、默认阈值下超阈值帧为 0、记录回读全部一致。
