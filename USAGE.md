# 木偶剧场多机位 25fps 映射与核验组件

纯 Python + NumPy 的本地可重复组件，用于把 50 场隔行、25fps、30fps、24fps 木偶素材对齐到统一 25fps 时间基，完成最近帧/插帧决策、双向运动补偿、质量核验、节拍偏差归因、持久化报告和修订后增量一致性校验。无需网络、数据库或外部视频服务。

## 环境与快速开始

```bash
python3 -m pip install -r requirements.txt
python3 run.py all
```

`python3 run.py all` 会在 `runtime/` 下完成：

1. 用固定种子 `20261203` 生成四机位工程、逐帧 uint8 RGB、50 场奇偶标识、节拍真值和 201 帧目标真值。
2. 装载并校验工程，执行时间基映射、隔行还原、块级双向运动补偿插帧和质量报告。
3. 输出 CSV/JSON/Markdown/NPZ 报告与历史映射基线。
4. 把 `B06` 节拍从 `5.37s` 修订到 `5.42s`，只重算 S3 闭包，并与修订后全量重算逐镜头逐帧比较。
5. 执行手算帧号核验和 `E_SCHEMA` 容错检查，写入 `runtime/reports/acceptance_summary.json`。

也可以运行测试：

```bash
python3 run.py test
```

## 常用命令

```bash
python3 run.py generate --output runtime/project
python3 run.py process --project runtime/project --output runtime/reports/original

python3 run.py revise-beat --project runtime/project --beat B06 --time 5.42
python3 run.py incremental \
  --project runtime/project_revised \
  --baseline runtime/reports/original \
  --output runtime/reports/revised_incremental \
  --revision runtime/project_revised/revision.json \
  --compare-full runtime/reports/revised_full

python3 run.py revise-camera \
  --project runtime/project \
  --camera C4 \
  --field start_timestamp_s \
  --value 5.98
```

## 样本工程约定

- 目标时间基：25fps；目标帧 `k` 的时刻为 `k / 25` 秒，帧号用 `floor(t * 25 + 0.5)` 四舍五入。
- 四个镜头均为 2 秒，使用半开帧区间：S1 `[0,50)`、S2 `[50,100)`、S3 `[100,150)`、S4 `[150,200)`。
- 主机位分别为 C1（50 场隔行）、C2（25fps）、C3（30fps）、C4（24fps）；每个镜头另有一个辅助机位轨迹。
- C1 的 50 个场记录/秒按奇偶场配对，还原为 25 个逐行帧/秒；偶场写入偶数行，奇场写入奇数行。还原帧时间取顶场时间，场间中点偏移为 `0.01s`，场跨度为 `0.02s`。
- 源位置公式：`source_position = (target_time - camera.start_timestamp_s) * restored_source_fps`。
- 转换判据使用 `restored_source_fps / target_fps` 到最近整数的距离；距离不超过 `integer_ratio_tolerance=0.02` 时使用最近帧并记录 `frame_offset_s`，否则走运动补偿插帧。
  - C1 还原后和 C2：比值 1.000，最近帧。
  - C3：30/25=1.200，插帧。
  - C4：24/25=0.960，距离 0.040，超过容差，插帧；恰好与源帧重合的目标帧计为真实源帧。

## 主要输出

目录：`runtime/reports/original/`

- `shot_timebase.csv`：逐镜头主机位起止帧号、起止时刻、时长、帧率和转换模式。
- `shot_frame_table.csv`：全部 8 条机位-镜头轨迹的转换依据、取帧偏移、插帧比例和依赖闭包。
- `frame_mapping.csv`：400 条逐目标帧映射，包含源位置、左右源帧、权重、方法、输出 SHA256 和运动统计。
- `interpolation_frames.csv` 与 `artifacts/interpolated_frames.npz`：148 个插帧的编号、左右源帧、权重、像素、遮挡/冲突掩码、前后向运动向量和统计。
- `beat_diagnostics.csv`：8 个节拍的目标帧、重采样偏差、镜头边界距离、归因代码和可追溯中间量 JSON。
- `shot_diagnostics.csv` 与 `over_threshold_shots.csv`：每镜头插帧比例、节拍偏差、超阈值原因和重拍/剪辑建议。
- `quality_report.csv` 与 `quality_failures.csv`：每个插帧对生成器内嵌真值的 MSE/MAE/PSNR/SSIM，以及 ME 失败或遮挡过大分类。
- `frame_accounting.json`：真实帧、合成插帧、RGB/Zlib 载荷和剔除插帧后的码率统计。
- `diagnostic_view.md`：面向技术员的汇总视图。
- `baseline/mapping_baseline.json`：历史映射基线，供修订后局部重算读取。

一键验收的一致性结论在 `runtime/reports/incremental_consistency.json`；手算核验在 `runtime/reports/hand_checks.json`；schema 容错演示在 `runtime/reports/schema_guard.json`。

## Schema 错误

装载器对每个机位、镜头和节拍独立收集问题，错误码统一为 `E_SCHEMA`，并给出实体和字段路径，例如：

- `camera:C_BAD_FPS` / `cameras[1].fps`：帧率非正。
- `camera:C_BAD_TIME` / `cameras.C_BAD_TIME.timestamps_s`：时间戳非单调。
- `beat:B2` / `beats[1].seq`：节拍序号重复。
- `beat:B2` / `beats[1].time_s`：节拍时刻越界。

无效机位不会阻止其他有效机位和节拍装载；`schema_guard.json` 中的自动化演示验证了这一点。

## 增量重算范围

- 节拍修订只影响该节拍所属镜头；本次 B06 修订只重算 S3 的 `S3|C3` 与 `S3|C2`，其余 6 条轨迹复用历史基线。
- C4 起录时间修订只影响绑定 C4 的 S4 区间；本次验证重算 `S4|C4` 与 `S4|C3`，S1–S3 全部复用。
- 比对覆盖 400 条帧映射记录、输出 SHA256、8 个节拍诊断、148 行质量结果以及全部插帧像素/掩码/运动向量数组；当前验收结论均为 `CONSISTENT`。

## 当前确定性样本的验收结果

- 8/8 个节拍的手算目标帧、源帧编号和插值权重全部匹配 `runtime/project/truth/hand_check_expected.json`。
- 4/4 个镜头帧区间手算匹配：S1 `0–50`、S2 `50–100`、S3 `100–150`、S4 `150–200`（右端为排他边界）。
- 统一 25fps 主时间基共 200 个目标帧；主机位轨迹中真实帧 102、合成插帧 98，插帧不计入真实帧/码率统计。
- 超阈值镜头为 S3（主机位 C3，插帧比例 100%）和 S4（主机位 C4，插帧比例 96%），建议重拍或把剪辑点调整到源帧节奏。
- 质量下限默认/工程声明为 PSNR `27dB`、SSIM `0.90`；当前有 2 个插帧低于下限：
  - `S4|C4|T0183`：运动估计失败与遮挡过大同时标记。
  - `S4|C3|T0182`：主要原因为遮挡区域过大。
- `python3 run.py test` 的 7 个测试全部通过。
