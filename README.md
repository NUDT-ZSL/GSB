机器人课程录制中，教师讲解关节高速摆动与碰撞区域连续性时，单帧采样的演示帧会出现频闪与轨迹断裂，学生看不清运动轨迹与碰撞边界的连续性。教师希望调整关节角速度、曝光时长与相机视角后，快速得到可读的运动模糊教学演示帧。输入来自固定种子生成的机器人关节运动序列、相机矩阵、深度缓冲与法线缓冲、逐帧颜色缓冲、关节角速度与曝光时长参数，以及解析真值模糊参考。系统需从相机与深度反投影得到逐像素运动矢量，按曝光区间分配子帧时刻并自适应确定采样数，锥形时间加权累积后能量归一出模糊帧，还要在参数变更后做局部重算并与全量结果一致。

任务环境与准备：
准备 Python 运行环境，并安装运行所需的 NumPy。
在 WSL Ubuntu 下执行本机脚本，样本由固定种子生成器写入仓库内文件，无需外部服务。

业务要求：
1. 实现确定性机器人运动与解析模糊真值生成器：按固定种子产出若干帧的关节轨迹、相机矩阵、深度缓冲、法线缓冲与颜色缓冲，并记录每帧关节角速度、曝光时长与解析真值运动模糊参考，作为后续全部核对的独立依据。
2. 从相机矩阵与深度缓冲反投影，按当前帧与前驱子帧时刻的相机变换计算每像素运动矢量场，并与按关节角速度与相机投影解析导出的期望位移长度在给定容差内比对，输出带置信度的运动矢量图。
3. 依据曝光开闭时刻与逐像素位移长度自适应确定每像素时间采样数，使相邻采样间隔对应的像素位移不超过给定阈值，同时受最大采样数与曝光时长双重约束，输出采样数分布。
4. 对每个采样时刻重投影历史颜色，施加锥形时间权重累积后按权重和归一化，得到无亮度漂移的运动模糊帧，并与解析真值模糊参考在快速运动区域的平均绝对误差达标。
5. 对静止与慢速像素回退为单采样，避免过度采样引入噪声与无效计算，并保证其颜色与原始帧逐像素一致，差异不超过一档量化步长。
6. 将颜色缓冲、运动矢量与采样聚集结构持久化存储，支持在曝光时长或最大采样数变更后识别受影响的帧区间与像素，仅重算该部分，并与全量重算结果逐像素比对一致。
7. 输出模糊帧与采样数分布诊断视图，标注快速运动区域像素是否达到采样阈值、是否出现亮度漂移，便于教师定位采样不足或能量归一异常的像素。
8. 对越界曝光时长、非正角速度、缺失缓冲与错序基线的输入注入，返回整数退出码与 E_ 前缀业务码的 JSON 错误记录，不修改源码即触发并验证。

验收：
以解析真值运动模糊与逐像素反投影结果核对运动矢量、模糊帧误差、静止区亮度一致性与局部重算一致性。

---

# 实现说明：`robotblur` 机器人关节运动模糊教学内核

本仓库在上述任务书下实现了一个纯 NumPy（标准库 + zlib 写 PNG）的确定性内核，
覆盖“固定种子样本生成 → 相机/深度反投影运动矢量 → 自适应时间采样 → 锥形权重累积与
能量归一 → 持久化与局部重算 → 诊断视图 → 验收核对 → 错误注入”的完整闭环。

## 环境准备

- 需要 Python 3.10+ 与 NumPy（当前验证环境：Python 3.14.4 + NumPy 2.5.5）。
- 安装依赖：`python3 -m pip install -r requirements.txt`（仅 `numpy>=1.24`）。
- 无需网络服务、外部数据集或额外硬件；所有样本由固定种子生成器在本机写入仓库。
- 可选：`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`；
  `run.sh` 会在存在 `.venv/bin/python` 时自动使用它。

## 快速开始

```bash
./run.sh all            # 生成 samples/ -> 全量运行 outputs/run1 -> 全部验收（含局部重算与错误注入）
./run.sh generate       # 仅生成固定种子样本（默认 seed=20261203, view=front, exposure=0.09）
./run.sh validate       # 校验样本契约（形状/ dtype / 基线顺序 / 角速度 / 缺失缓冲）
./run.sh run             # 运行模糊流水线并写出存储与诊断视图
./run.sh verify          # 读取 outputs/run1 执行全部验收，写 acceptance.json
./run.sh incremental     # 曝光/最大采样数变更的局部重算 vs 全量一致性演示
./run.sh inject          # 运行四类错误注入自检（写 outputs/injection/injection_report.json）
./run.sh test            # pytest tests -v（20 个用例）
```

等价的模块调用：`python3 -m robotblur.cli <子命令>`；也可用 `make all|test|...`。
教师可调参数示例：

```bash
python3 -m robotblur.cli generate --view side --angular-speed 3.4 --exposure 0.10
python3 -m robotblur.cli run --samples-dir samples --out outputs/run1 \
    --exposure 0.10 --max-samples 48 --step-px 1.0
python3 -m robotblur.cli inject --case baseline_order   # 单类注入：输出 JSON 错误记录并返回业务退出码
```

## 代码结构

- `robotblur/__init__.py`：常量、阈值、退出码与 `E_` 业务码。
- `robotblur/errors.py`：`RobotBlurError` 体系与 JSON 错误记录。
- `robotblur/config.py`：`RunConfig`（曝光、最大采样数、步长阈值、容差）与配置哈希/校验。
- `robotblur/geometry.py`：针孔相机、`look_at` 视角预设、反投影/投影、Rodrigues 绕轴旋转、
  锥形权重、单元中心采样时刻、双线性采样。
- `robotblur/scene.py`：确定性机器人场景（摆动连杆 + 碰撞分区板 + 基座）、矢量化软件光栅器、
  解析期望运动矢量/路径长度与 48 子帧锥形加权解析真值。
- `robotblur/generator.py`：固定种子生成器，写出全部输入缓冲、`baseline.json` 与 `manifest.json`。
- `robotblur/schema.py`：样本加载与契约校验（缺失缓冲、形状、非正角速度、错序基线/哈希）。
- `robotblur/motion.py`：由相机矩阵 + 深度反投影得到逐像素运动矢量与置信度，并与解析场核对。
- `robotblur/sampling.py`：自适应采样数 `n=clip(ceil(L/step),1,max)`、计划指纹、分布与欠采样掩码。
- `robotblur/blur.py`：逐像素（可对任意像素子集）锥形权重重投影累积、权重和归一、单采样精确回退。
- `robotblur/store.py`：`outputs/<run>/` 下颜色/运动矢量/采样聚集结构的持久化与目录比对。
- `robotblur/pipeline.py`：全量/增量编排、受影响帧区间与像素识别、A→B 局部重算 vs 全量一致性演示。
- `robotblur/diagnostics.py` + `robotblur/png.py`：零依赖 PNG 编码/位图字体/色图与诊断视图。
- `robotblur/inject.py`：四类注入用例与套件；`robotblur/verify.py`：验收与 `acceptance.json`；
  `robotblur/cli.py`：命令行入口。
- `tests/test_robotblur.py`：20 个 pytest 用例（确定性、契约、MV、MAE、静止一致、增量一致、
  诊断产物、子进程错误码、侧视角全链路）。

## 数据契约（`samples/`）

`manifest.json`（种子/视角/分辨率/帧间隔/曝光）、`baseline.json`（严格递增帧序与逐帧颜色 SHA-256）、
`camera.npz`（`k` 3×3、每帧 `rotation/translation/eye`）、`joint_trajectory.npz`
（`t/theta/omega/exposure` 与关节原点/轴/连杆参数）、`color.npy`(N,H,W,3 uint8)、
`depth.npy`(N,H,W float32 相机 Z)、`normals.npy`(N,H,W,3 float32)、
`dynamic_mask.npy`(N,H,W bool)、`flow_expected.npy`(N,H,W,2)、`path_expected.npy`(N,H,W)、
`truth_blur.npy`(N,H,W,3 uint8 解析锥形真值)。默认 N=8、320×240、帧间隔 0.12s、曝光 0.09s、
固定种子 `20261203`、正角速度剖面 `ω(t)=2.8·(1+0.3cos(2πt/0.9+0.5))` rad/s。

## 算法要点

- 运动矢量：像素 `(u,v)` 用深度与 `K⁻¹` 反投影到相机坐标，经 `R,t` 变到世界系；
  对动态连杆像素绕关节轴按 `Δθ=ω_f·(t_s−t_f)` 旋转，再用子帧时刻相机变换投影回像面，
  得到 `flow=uv(t_s)−uv(t_f)`；置信度由重投影往返误差与解析场长度一致性合成。
- 自适应采样：以曝光区间内精细细分得到的逐像素路径长度 `L` 决定
  `n=min(max_samples, max(1, ceil(L/step_px)))`（默认 `step_px=1`、`max_samples=64`）；
  第 `k` 个样本取该像素 `n` 个等时单元的中心时刻，锥形权重
  `w(t)=clip(1−|t−t_f|/(T/2),0,1)`。
- 模糊累积：`B(p)=Σ_k w_k·sample(color_f, p−flow(t_k)) / Σ_k w_k`，
  双线性重投影历史颜色后按权重和归一（能量守恒、无亮度漂移）。
  `n=1` 的静止/慢速像素直接拷贝原始 uint8 颜色并把聚集量置为纯色/权重 1，保证逐字节一致。
- 解析真值：生成器以 48 个高分辨率子帧直接光栅化不同关节角的场景并做同一锥形加权归一，
  作为独立核对依据；运动模型与内核共享同一“帧内线性 ω”约定，但分别由光栅器/深度反投影两条
  独立代码路径实现。
- 局部重算：每个像素的采样计划指纹为 `(n, 有效曝光位)` 的 64 位哈希；参数变更后逐帧比较指纹，
  仅对指纹变化的像素调用同一逐像素内核并回写聚集数组，未变像素复用持久化结果。
  增量结果与全新全量结果对 `blur/counts/plan_signature/accum_color/weight_sum/motion_vectors`
  做 `np.array_equal`，当前两个变更场景（曝光 0.09→0.12；最大采样 64→8）均逐像素完全一致
  （浮点最大差 0.0）。

## 产物（`outputs/run1/`）

- `blur.npy`：N,H,W,3 uint8 教学模糊帧；`color.npy`：所用颜色缓冲快照。
- `motion_vectors.npy` / `motion_confidence.npy` / `motion_roundtrip.npy` / `motion_report.json`。
- `sampling_counts.npy` / `sampling_distribution.json` / `plan_signature.npy` /
  `path_length.npy` / `accum_color.npy` / `weight_sum.npy`（采样聚集结构）。
- `diagnostics/`：`blur_diagnostics.png`（模糊帧 + 快速区绿边 + 欠采样红标 + 亮度/误差品红标 +
  每帧统计头）、`sampling_distribution.png`（采样数热力图 + 快速区边界 + 欠采样标红）、
  `motion_vectors.png`（粗网格箭头）、`motion_confidence.png`、`sample_count_histogram.png`
  以及每帧 `blur_fXX/counts_fXX/motion_fXX.png`、`diagnostic_report.json`。
- `store_manifest.json`（配置哈希、数组形状/dtype/SHA-256）、`run_report.json`、
  `acceptance.json`（六项验收与总判定）。
- `outputs/verify_incremental/incremental_consistency.json` 与
  `outputs/injection/injection_report.json` 为独立证据报告（重型中间存储可删除后由
  `./run.sh incremental` / `./run.sh inject` 再生成）。

## 错误注入契约（不修改源码即可触发）

| 注入方式 | 业务码 | 退出码 |
| --- | --- | --- |
| 越界曝光（如 `--exposure 0` / `--exposure 5`） | `E_EXPOSURE_RANGE` | 10 |
| 非正角速度（`generate --angular-speed 0/-1.5` 或篡改 `omega`） | `E_ANGULAR_SPEED_INVALID` | 11 |
| 缺失缓冲（删除 `depth.npy` 等必需文件） | `E_BUFFER_MISSING` | 12 |
| 错序基线（打乱 `baseline.json` 的 `frame_order`） | `E_BASELINE_ORDER` | 13 |
| 形状/契约冲突 | `E_SCHEMA` | 14 |
| 非法运行配置（如 `--max-samples 0`） | `E_CONFIG` | 15 |
| 验收/一致性失败 | `E_INTEGRITY` / acceptance 退出码 5 | 16/5 |

错误记录为 stdout 上的单个 JSON 对象：`{"code": "E_...", "message": "...", "details": {...}}`，
进程返回对应整数退出码；`robotblur inject --case all` 自检四类注入全部被正确拒绝时返回 0。

## 当前验收结果（固定种子默认配置，本机实测）

- 运动矢量：反投影场 vs 解析场长度最大差 `4e-6 px`（容差 0.05 px），动态像素平均置信度 `1.000`。
- 模糊真值：快速运动区（解析全曝光路径 ≥ 5 px，共 11091 像素）MAE `5.06/255`（阈值 6.0），
  p99 `52/255`（护栏 80）；全帧 MAE `<0.3/255`；逐帧平均亮度差 ≤ 0.25/255。
- 静止/慢速：`598568` 个单采样像素与原始颜色缓冲逐字节一致（最大差 0/255，优于一档量化步长 1）。
- 采样分布：计数 1..53（上限 64），快速区欠采样像素 `0`；多采样像素 15832。
- 局部重算：曝光变更重算 16140/614400 像素、最大采样数变更重算 8319/614400，
  两场景与全量结果逐像素一致。
- 错误注入：四类均返回对应 `E_` 码与退出码 10/11/12/13；`pytest` 20 用例全部通过；
  `./run.sh all` 退出码 0 且 `outputs/run1/acceptance.json` 中 `passed=true`。
