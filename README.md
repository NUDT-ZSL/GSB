# FacePipe：离线配音驱动面部动画与穿插修正

本项目针对“配音 + 剧本情绪 → 逐帧面部动作 → 绑定越界/网格穿插判定 → 局部修正 → 可读回二进制动画”的完整离线流程。样本生成器使用固定种子与 NumPy，不访问网络。

## 环境准备

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
```

要求 Python 3，运行时依赖仅 `numpy`。在 WSL Ubuntu 下可直接使用系统 `python3`。

## 快速开始

```bash
# 1. 生成固定种子样本（网格、绑定、双轨 WAV、情绪段、真值）
python3 -m facepipe generate-sample --output-dir samples/synthetic --seed 20261204

# 2. 运行完整流水线（默认帧移与容差来自 samples/synthetic/sample.json）
python3 -m facepipe run \
  --sample-dir samples/synthetic \
  --output-dir out/run_a

# 3. 强制指定帧移（秒）、容差与输出目录
python3 -m facepipe run \
  --sample-dir samples/synthetic \
  --output-dir out/run_explicit \
  --frame-shift 0.04 \
  --tolerance 0.18

# 也可用毫秒帧移
python3 -m facepipe run --sample-dir samples/synthetic --output-dir out/run_ms \
  --frame-shift-ms 40 --tolerance 0.18

# 4. 使用真值做外部验收（真值只在 verify 阶段读取，run 阶段绝不读取）
python3 -m facepipe verify \
  --sample-dir samples/synthetic \
  --output-dir out/run_a
```

同一输入重复运行时，`out/run_a` 与 `out/run_b` 下所有生成文件逐字节一致：

```bash
python3 -m facepipe run --sample-dir samples/synthetic --output-dir out/run_a
python3 -m facepipe run --sample-dir samples/synthetic --output-dir out/run_b
for f in $(cd out/run_a && ls); do
  [ "$f" = "verification.json" ] || cmp "out/run_a/$f" "out/run_b/$f"
done
```

## 样本输入

`samples/synthetic/` 由 `python3 -m facepipe.generator` 生成：

- `mesh.json`：顶点、三角形、顶点/三角形区域名。
- `rig.json`：关节父子和局部位置、绑定欧拉顺序与影响半径。
- `bind_constraints.json`：每个关节的 x/y/z 角度上下限与耦合规则。
- `audio/manifest.json`、`audio/dialogue.wav`、`audio/laugh.wav`：分轨配音。
- `emotions.json`：情绪 profile 与按时间连续的剧本情绪段。
- `sample.json`：默认帧移、容差、条件向量口径和驱动参数。
- `truth.json`：已知越界帧、已知穿插帧与三角形对，仅用于外部核对。

真值由生成器独立写出，`facepipe run` 的加载器不包含任何真值路径。

## 算法流程

1. **音频与情绪条件**
   - 以固定帧移在每条音轨上取短时窗，输出均方能量与 RMS 归一化能量。
   - 用加窗自相关估计基频；静音帧原始 F0 记为 `0`，控制特征对相邻有声帧的自然对数 F0 做线性插值。
   - 剧本情绪段给出逐帧 `intensity`，profile 给出 `valence/arousal`；条件向量为：
     `[combined_energy, f0_norm, valence, arousal, intensity, track:dialogue, track:laugh, ...]`。
   - 口径固定写入 `frame_conditions.json` 与 `report.json`。

2. **蒙皮与驱动**
   - 由顶点区域、关节影响半径与父子树构造归一化、最多四关节的蒙皮权重。
   - 按条件向量驱动 `jaw/chin/corner_L/corner_R/brow_L/brow_R/head` 的欧拉旋转增量。
   - 前向运动学累积世界矩阵，用 `world_current @ inverse(bind_world)` 做线性蒙皮。
   - 原始逐帧曲线与完整变形顶点写入 `motion_raw.json`。

3. **绑定核对**
   - 校验约束表的关节项、x/y/z 三个轴、上下限和耦合规则。
   - 逐帧输出类型、关节、轴、实际角度、允许区间和超限量。
   - 字段缺失、未知轴、未知关节或非法区间均抛 `E_BIND`，并给出行号或条目路径。

4. **穿插检测**
   - 每帧按三角形 AABB 重建均匀格点索引，只测试共享格点且不共享顶点的邻近三角形对。
   - 使用分离轴三角形相交测试；穿透深度来自顶点到对侧三角形平面的投影穿透，另有交叉边回退估算。
   - 同一三角形对相对上一帧标记为 `carried`，否则标记为 `new`。
   - 样本可检出嘴角 ↔ 脸颊与下颌 ↔ 下唇区域穿插。

5. **局部修正**
   - 先按关节上下限和耦合规则截断。
   - 对仍穿插的帧，以最大穿透深度确定惩罚因子，缩小下颌/嘴角/颏部驱动。
   - 对碰撞帧及邻帧做局部曲线平滑，再重新检测；重复至清零或达到上限。
   - 对情绪包络不足的帧，在眉、颏、头部等安全关节的合法范围内补足，并再次平滑。
   - 输出修正曲线、逐帧改动量与包络偏差；仍不满足的帧进入 `stubborn_frames`。

6. **动画二进制**
   - `animation.bin` 为 128 字节定长头 + 4 个 32 字节块描述符和数据块：
     `JROT` 关节旋转、`ROOT` 根位移、`VERT` 顶点抽样坐标、`SVID` 抽样顶点索引。
   - 头部声明帧数、毫帧率、关节数、抽样数、块数、payload 长度与 CRC32。
   - 写入后由读取器校验 magic、版本、头长、各块 dtype/count/offset、payload 长度和校验和。

7. **报告**
   - `report.json` 与 `report.md` 逐帧列出修正前后最大越界角、穿插对数量、最大穿透深度、包络偏差、归因和顽固标记。

## 输出文件

| 文件 | 内容 |
|---|---|
| `frame_conditions.json` | 帧移、窗口、条件向量、能量/F0/情绪 |
| `rig_tree.json` | 关节父子树 |
| `skin_weights.json` | 每顶点归一化蒙皮权重 |
| `motion_raw.json` | 原始旋转曲线、根位移、完整顶点 |
| `motion_corrected.json` | 修正后旋转曲线、根位移、完整顶点 |
| `correction_deltas.json` | 逐帧改动关节、轴与角度差 |
| `bind_check.json` | 修正前后绑定越界明细 |
| `collision_report.json` | 修正前后三角形对、状态、穿透深度 |
| `animation.bin` | 最终可读回二进制动画 |
| `animation_readback.json` | 头部声明与实际数据核对结果 |
| `report.json` / `report.md` | 机器可读与人类可读汇总报告 |
| `run_manifest.json` | 输入/输出 SHA-256、计数、校验和 |
| `verification.json` | 仅 `verify` 生成的真值核对结果 |

## 业务错误码

- `E_INPUT`，退出码 `2`：输入目录、文件、音轨缺失或输入无法解析；错误对象包含 `missing` 列表。
- `E_BIND`，退出码 `3`：绑定约束字段缺失、轴名未知、关节未知、区间非法；错误对象包含 `entry`。
- `E_RUN`，退出码 `4`：运行时或二进制一致性失败。

错误以单行 JSON 写入 stderr，例如：

```json
{"code":"E_INPUT","message":"missing required input path(s): ...","missing":["..."],"ok":false}
```

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试会从零生成样本、连续运行两次流水线，并检查：

- 真值越界帧与穿插帧召回为 1.0；
- 修正后关节合法、穿插为零、包络在容差内、无顽固帧；
- 二进制头声明与实际数据一致、CRC32 正确；
- 两次运行所有生成文件逐字节相同；
- 缺失输入返回 `E_INPUT`，未知约束轴返回 `E_BIND`。

预期样本统计：165 帧、98 个原始越界帧、52 个原始穿插帧，修正后均为 0。
