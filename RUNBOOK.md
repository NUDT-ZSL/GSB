# 地热站隔行监测档案修复程序 · 运行手册

面向「井下摄像 + 换热过程隔行录制」素材的本机反复运行修复程序：
奇偶场分离 → 双假设场序裁定 → 行序重建 → 运动量自适应去交错 →
质量核验与行区定位 → 快照/标记修订/局部增量重算 → 局部与全量对照归因 →
合并诊断视图。所有数值计算仅依赖 NumPy + Python 标准库，全程确定性。

## 1. 环境准备（Python 3.10 + NumPy）

```bash
./setup.sh            # 用 uv 创建 .venv（CPython 3.10）并安装 requirements.txt
# 或手动：
# uv venv --python 3.10 .venv && uv pip install --python .venv/bin/python -r requirements.txt
```

已在本机验证：`.venv` 为 Python 3.10.22 + NumPy 2.2.6；系统 Python 3.14 + NumPy 2.5.5
同样可运行（`python3 run_pipeline.py <cmd>`）。

## 2. 一键端到端运行

```bash
./run.sh all
```

依次执行：固定种子素材生成 → 首轮全量修复+快照 → 应用标记修订单+局部增量重算+
修订后全量重算+逐帧对照与归因自检 → 合并诊断视图 → 两次计算确定性自检 →
按真值验收核验。核验全部通过时进程退出码为 0。

也可分步运行（入口 `run_pipeline.py`）：

| 命令 | 作用 |
| --- | --- |
| `generate` | 按固定整数种子 `20261206` 生成隔行帧序列、清单、标记表、真值与修订单 |
| `run` | 读取 `config/field_config.json` 与 `data/manifest.json`，全量修复并写 `outputs/round1` 与首轮快照 |
| `revise` | 应用 `config/marker_revision.json`，仅重算受影响帧区间，合并写出 `outputs/round2_local`，再全量重算 `outputs/round2_full` 并对照 |
| `compare` | 局部 vs 全量逐帧比对，输出首个分歧帧与归因 |
| `diagnostic` | 导出合并诊断 CSV/HTML/总览 PNG（默认基于 `outputs/round1`，保留错误标记争议现场） |
| `determinism` | 同一输入两次独立计算，逐元素比对全部能量/数组 |
| `verify` | 按 `data/truth.json` 执行 23 项验收检查，写 `outputs/reports/verification_report.{json,md}` |

`run` 支持 `--markers/--out/--snapshot` 重定向，便于双跑一致性比对。

## 3. 数据与行序约定

- 几何：每帧 `96×128` uint8，取值 `[0,255]`；0-based 偶数行（1-based 奇数行）为奇场 O，
  奇数行为偶场 E，每场 `48×128`。配置见 `config/field_config.json`。
- 组装规则：`odd_first` → `recon[0::2]=O, recon[1::2]=E`；
  `even_first` → `recon[0::2]=E, recon[1::2]=O`。
- 三段固定种子素材（每段 24 帧）：
  - `wall_static`：静止井壁构造样本（同心井筒环+结垢层理），真值 `odd_first`，标记正确；
  - `flush_fast`：快速冲刷构造样本（强竖向流痕+快速运动），真值 `odd_first`，标记正确；
  - `scale_scratch`：结垢横纹片段，真值 `even_first`；`data/markers.csv` 中
    `[6,22)` 段被注入错误标记 `odd_first`（修订单将其修订为 `even_first`）。
- 生成器同时写出 `data/frames/<clip>_reference.npy`（按场序真值组装的参照帧）、
  `data/truth.json`（真值场序、逐帧运动幅度、注入段、横纹轨迹行）与
  `data/motion_gt/<clip>_motion.csv`。

## 4. 算法要点

1. **场分离与双假设残差**：对每帧分离 O/E；按两种顺序假设构建场时间线
   （`odd_first`: O₀,E₀,O₁,E₁…；`even_first`: E₀,O₀,E₁,O₁…），对相邻场做
   确定性整数平移/块匹配运动估计（固定搜索半径与平局规则，无随机数），
   以运动补偿 MSE 组成逐帧 `residual_odd_first` / `residual_even_first`
   （含 intra/inter 组成项，见 `field_order_table.csv` 与快照 npz）。
2. **场序裁定与置信度**：残差能量更小的假设获胜，置信度为两能量相对差距
   `(Rmax-Rmin)/(Rmax+Rmin)`。注入段所有帧均判出与错误声明相反且等于真值的场序。
3. **行序重建**：按逐帧判定码交织重组，输出 `reconstructed.npy`；与真值参照帧
   `np.array_equal` 逐像素一致，形状/ dtype/范围符合声明。
4. **自适应去交错**：在正确行序帧上用 8×8 块匹配估计场内运动量（场行位移按行距 2
   换算为重建像素）。`motion <= 2.5px` → `field_merge`（场合并，保留垂直分辨率）；
   否则 → `mc_spatial`（两场纵向空域插值 + 全局运动矢量对齐融合）。
   静止样本全部 `field_merge`（运动量 2.0），快速冲刷样本全部 `mc_spatial`（4–13px），
   结垢段在阈值边界逐帧交替（2.0↔4.0）。
5. **质量核验与行区**：`comb_residual` 为纵向 Nyquist 二阶残差均方（交错残留能量）；
   `jag_ratio` 为其与纵向梯度能量之比（边缘锯齿度量）；条带得分按
   `max(绝对阈值 58, 0.5×最强条带)` 显著性合并为行区，坐标为重建帧 0-based 半开像素行。
   超阈值清单 `outputs/reports/over_threshold_frames.csv` 精确落在结垢段
   frame 6–22 的场合并帧，行区峰值带与真值横纹轨迹逐帧重合
   （证据 `outputs/reports/scratch_tracking.json`）。

## 5. 快照、修订与对照

- 首轮每段保存 `outputs/snapshots/round1/<clip>/<clip>_snapshot.npz`
  （全部逐帧数组）与 `_snapshot.json`（每帧 SHA-256）。
- `revise` 仅重算修订单区间 `[6,22)`（末帧出场链接访问邻域帧 22），
  其余 8 帧与另两段从首轮快照原样恢复并校验逐元素相同
  （`outputs/round2_local/incremental_log.json`）。
- 修订后全量重算于 `outputs/round2_full`；`outputs/compare/local_vs_full.csv`
  72 帧全部 `match=1`，`comparison_report.{json,md}` 给出首个分歧帧（无）与归因规则。
  归因函数覆盖 `field_order_change` 与 `threshold_boundary` 两类，
  自检见 `outputs/compare/attribution_selftest.json`（3 个构造样例全部通过）。

## 6. 主要产物

- `data/`：清单 `manifest.json`、配置 `../config/field_config.json`、标记表、真值、帧数组。
- `outputs/round1/<clip>/`：`field_order_table.csv`（双能量+判定+置信度+标记对照）、
  `method_selection_table.csv`（运动量+阈值比较+方式）、`quality_table.csv`
  （残留/锯齿/行区 JSON）、`diagnostic_rows.csv`（合并诊断行）、
  `reconstructed.npy`、`deinterlaced.npy`、`marker_baseline.npy`、
  `contact_<clip>.png`、`annotated/*_compare.png`（错误标记|裁定重建|去交错三联）。
- `outputs/round2_local/`、`outputs/round2_full/`：修订后局部合并与全量重算产物。
- `outputs/reports/`：`diagnostic_view.html`（自包含合并诊断视图，含嵌入图像与全表）、
  `diagnostic_view.csv`（72 行合并视图）、`diagnostic_overview.png`、
  `over_threshold_frames.csv`、`scratch_tracking.json`、
  `determinism_report.json`、`verification_report.{json,md}`。
- `outputs/compare/`：逐帧对照 CSV、对照报告、归因自检。

## 7. 验收结论（本机最近一次 `./run.sh all` / `verify`）

`outputs/reports/verification_report.json` 中 23 项检查全部通过：
环境、确定性（两次运行 max_abs_diff=0，跨进程双跑 CSV 字节一致）、
三段场序判定与真值全一致且注入段与错误声明相反、重建帧与参照帧逐像素一致、
方式选择与阈值规则及两类样本分属不同方式、质量行区坐标合法且横纹轨迹对应、
快照未受影响帧逐元素相同、局部与全量 72 帧一致、归因自检通过、诊断视图完整、
标记修订落盘可追溯。

## 8. 复现与调参

- 改种子：编辑 `config/field_config.json` 的 `generation_seed` 后重新 `generate`/`all`。
- 调阈值：`processing.motion_threshold_recon_px`（方式切换）、
  `comb_energy_threshold` / `jag_ratio_threshold` / `region_prominence_ratio`
  （质量闸门与行区）均在同一配置文件，程序与生成器共同读取。
- 重新生成会覆盖 `data/` 与 `config/marker_revision.json`；`outputs/` 可随时删除后重跑
  `./run.sh all`（程序会重建目录与产物）。
