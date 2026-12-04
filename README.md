种质资源库的数字展厅里，讲解员沿着密集成列的种子标本架边走边讲，每件标本的形态特征由讲解员依次介绍。展厅音频目前是固定立体声，标本一密集，当前讲解标本的声音便与后方几件标本的讲解声混在一起，听者只能凭讲解词猜测声源方位。讲解员希望系统依据种子三维形态网格与标本陈列位置建立声源对象，结合讲解员头部朝向轨迹实时渲染不少于四声道的对象音频，并能在讲解视角回放时确认同一条路线两次渲染的增益与方位一致，从而把听觉焦点与讲解焦点对齐。

任务环境与准备：
在 WSL Ubuntu 上准备 Python 3 运行环境，安装 NumPy 用于种子几何与增益矩阵计算。
在仓库内提供种子形态与标本布局样本目录及固定种子参数文件，程序入口从该目录读取并输出结果。

业务要求：
1. 解析种子三维形态网格、标本陈列位置与朝向、种子类别表与发声强度映射曲线，按标本逐一建立声源对象，输出每个对象的发声强度映射参数、有效时间区间与所在陈列分区。
2. 依据讲解员头部朝向轨迹，把每个声源对象在每一时刻的方位转换到听者头坐标系，输出方位角与仰角轨迹，并在头部朝向跨越分区边界时标记方位突变时刻。
3. 采用矢量基幅值平移结合球面距离衰减计算每一时刻不少于四声道的增益曲线，在给定能量守恒容差内完成归一，并输出归一前后的增益对照记录。
4. 统计声场能量在水平方位上的分箱分布，识别讲解焦点切换时声像跳变的时刻与对应标本，输出焦点切换一致性报告，指出听感焦点与讲解词所指标本不一致的段落。
5. 对讲解员返程回放同一路线逐时刻重算多声道增益与方位，与实时渲染结果按帧比对，在增益与角度容差内判定一致并列出首个不一致时刻。
6. 提供确定性种质标本布局与讲解轨迹生成器，按固定种子产出带已知种子中心坐标、陈列朝向与头部朝向序列的样本，供方位与增益核对使用，且重复执行结果一致。
7. 提供声源方位与能量分布诊断视图，在展厅分区示意上标出各标本声源方位、分箱能量与跳变时刻，便于讲解员定位受干扰的标本。
8. 把每轮讲解路线的声源方位、增益与能量分布摘要以整体替换方式写入快照并带版本号，重放时按版本识别后复现，历史快照不被后续追加就地改动。

验收：
以解析声源方位公式与固定种子布局样本核对逐帧方位角、多声道增益能量守恒及回放与实时渲染一致性，并确认焦点跳变时刻可定位到具体标本。

---

## 实现与运行（GSB 种子展厅空间音频流水线）

本仓库已按上述需求实现一个仅依赖 **NumPy**（诊断 PNG 可选使用 Matplotlib）的确定性流水线，核心代码在 `src/gsb_audio/`，样本在 `samples/seed_hall/`，运行结果写入 `outputs/`，版本快照写入 `snapshots/`。

### 环境准备（WSL Ubuntu / Python 3）

```bash
bash scripts/setup_env.sh        # 检查 Python3 与 NumPy，缺失时 pip 安装
python3 -m pip install -r requirements.txt   # 等价的显式安装
```

当前环境已具备 Python 3.14 与 NumPy 2.5.5；`python3 tests/test_core.py` 可快速核对几何与 VBAP 核心公式。

### 一键运行

```bash
bash scripts/run_all.sh
# 或分步：
python3 generate_samples.py      # 用固定种子重新生成 samples/seed_hall（逐字节可复现）
python3 main.py                  # 读取样本 -> 全流程 -> outputs/ + snapshots/ + 验收报告
python3 verify_acceptance.py     # 等同 main.py run，输出 11 项验收
python3 main.py replay-snapshot --version v001   # 按版本号识别快照并复现核对
```

`main.py` 默认读取仓库内 `samples/seed_hall`（可用 `--sample-dir/--output-dir/--snapshot-dir` 覆盖）；样本缺失时 `run` 会先用固定种子生成。

### 样本目录（固定种子参数文件）

- `params.json`：`master_seed=20261205` 及布局/轨迹/渲染/容差参数（固定种子参数文件）。
- `layout.csv`：36 件标本的已知中心坐标、陈列分区（Z1/Z2/Z3）与陈列朝向（yaw/pitch）。
- `categories.csv`：6 类种子类别表（形态先验尺寸与类别基础增益）。
- `intensity_curve.csv`：种子网格体积 `mm³ → 发声幅度` 的分段线性映射曲线。
- `meshes/S001..S036.obj`：每件标本一个确定性参数化三维种子网格（流水线真实解析 OBJ 并计算体积等特征）。
- `narration.csv`：逐段讲解词脚本（讲解焦点标本、帧区间、稳定帧、文案）。
- `head_track.csv`：1470 帧头部位姿序列（0.1s/帧，含 outbound 讲解段与 return 返程段）。
- `trajectory_events.csv` / `route.json` / `sample_manifest.json`：分区跨越、头部扫视事件、路线帧核算与文件哈希。

### 模块与业务要求对应

- `generator.py`：要求 6 的确定性布局/轨迹生成器（固定种子、无时钟、重复执行逐字节一致，验收含漂移比对）。
- `scene.py` / `mesh.py`：要求 1，解析网格/布局/类别/映射曲线，逐标本建立声源对象，输出映射参数、有效时间区间与分区（`outputs/source_objects.json`、`outputs/source_objects.csv`）。
- `geometry.py`：要求 2，世界坐标→听者头坐标系的解析方位公式 `az=atan2(d·e_r, d·e_f)`、`el=atan2(d·e_u, hypot(...))`，输出 `outputs/azimuth_elevation.csv`；分区跨越与边界头部扫视突变标记见 `outputs/azimuth_jumps.json`。
- `panning.py`：要求 3，6 声道（≥4）矢量基幅值平移（相邻扬声器对正弦基求解 + 能量归一）+ 球面 1/r 距离衰减 + 陈列朝向指向性；归一前后对照见 `outputs/gain_before_after.csv`、`outputs/gain_normalization_records.csv`、曲线见 `outputs/gain_curves.csv`。
- `analysis.py`：要求 4，12 个水平方位分箱能量（`outputs/energy_bins.csv`）、主导声源/声像跳变检测、35 个焦点切换事件逐一定位到标本与时刻；`outputs/focus_switch_report.json` 与 `outputs/focus_consistency.csv` 列出 21 个听感焦点与讲解词不一致段落及证据。
- `replay.py`：要求 5，重新加载样本逐帧重算并与实时渲染比对（角度/增益容差），输出 `outputs/replay_comparison.json`、`outputs/replay_frame_diff.csv`（含返程分段统计与首个不一致时刻；确定性重算最大差为 0）。
- `snapshot.py` / `pipeline.py`：要求 8，每轮路线以版本目录 `snapshots/hall_tour_main/vNNN/` 整体写入 `snapshot.json` + `render_arrays.npz`，原子落盘、历史版本不可变、`index.json` 整体替换；`replay-snapshot --version` 按版本复现。
- `diagnostics.py`：要求 7，`outputs/diagnostic_view.svg`（展厅分区俯视示意：标本位置/能量半径/类别配色/不一致红圈/边界突变星标/方位分箱柱状/时间线/受干扰段落清单），并在 Matplotlib 可用时生成 `outputs/diagnostic_view.png`。
- `verify.py`：验收套件（`outputs/acceptance_report.json`），含独立旋转矩阵公式逐帧核对、 cardinal 手算用例、VBAP 定律、能量守恒、回放一致性、扰动自检（证明首不一致帧可检出）、跳变定位、SVG 几何、生成器确定性、快照不可变。

### 验收结论（本次固定样本）

- 独立公式逐帧方位角最大偏差约 `2.8e-14°`（容差 `1e-7°`）；归一后多声道能量相对误差最大约 `6.1e-16`（容差 `1e-6`）。
- 实时渲染与回放重算逐帧完全一致（最大角度差/增益差均为 0），首个不一致时刻为 `无`；扰动注入自检可在指定帧检出。
- 35/35 个焦点切换均带时刻与具体标本；两处分区边界突变分别定位到 `S012`（t≈38.6s，x=12m 边界）与 `S024`（t≈77.8s，x=24m 边界）。
- 固定种子生成器两次运行及与仓库样本逐字节一致；快照 v001→v002 写入后 v001 哈希不变。
