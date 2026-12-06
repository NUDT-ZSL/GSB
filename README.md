# rigcheck — 标记点 IK × 蒙皮缺陷诊断内核

面向“旧作角色搬到新骨骼节奏”的本机可反复运行诊断程序：从带噪声/遮挡的
标记点轨迹恢复逐帧关节角，正向蒙皮三角网格，基于蒙皮后的真实顶点位置与
面片朝向检测穿透与边拉伸，结合标记残差与关节角真值偏差，把动作片段分别
判定为 **重采标记点（RECATURE_MARKERS）** 或 **重修蒙皮权重（REWORK_WEIGHTS）**，
并输出离屏诊断视图与结构化报告。仅依赖 Python 标准库 + NumPy + Pillow，
样本由内置固定种子生成器产出，不访问网络与外部设备。

## 环境准备（Linux / WSL Ubuntu）

```bash
python3 --version          # 推荐 Python 3.10+（开发环境为 3.14）
python3 -m pip install -r requirements.txt   # numpy、Pillow
# 若系统 Python 受 PEP 668 限制，可： python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

当前容器已安装 `numpy 2.5.5` 与 `Pillow 13.0.0`，可直接运行。

## 一分钟快速开始

```bash
# 1) 生成固定种子样本数据集到 samples/（重复生成逐字节一致）
python3 -m rigcheck generate --out samples --seed 20261206

# 2) 严格解析与校验，输出输入清单与单位记录
python3 -m rigcheck validate --data samples --out output/validate

# 3) 全量流水线：平滑 -> IK -> 限位投影 -> LBS -> 穿透/拉伸 -> 诊断 -> 渲染
python3 -m rigcheck run --data samples --out output/full

# 4) 一键验收套件（生成临时数据、全量/增量/双跑/错误码/视图全部核对）
python3 -m rigcheck verify --report output/acceptance_report.json

# 或直接运行端到端验收脚本（含两次全量 diff 与单片段增量演示）
bash run_acceptance.sh

# 单元/验收测试
python3 -m unittest tests.test_acceptance -v
```

单片段修正后的局部重算（需求 6）：

```bash
# 用内嵌干净真值轨迹模拟“重采标记点”，生成修正 CSV
python3 -m rigcheck make-correction --data samples --segment seg_marker_bad

# 仅重算该片段并重建聚合报告，其他片段产物保持不变
python3 -m rigcheck recompute-segment --data samples --out output/full \
    --segment seg_marker_bad \
    --markers samples/markers/corrected/seg_marker_bad.csv
```

## 内置样本与预期结论

生成器产出 4 个动作片段（每段 56/64 帧 @30fps），数据包含 11 个关节
（脊柱 + 左右臂）、33 个标记（每关节 origin/axis_x/axis_y 三标记簇）、
268 顶点 / 532 三角面 / 798 边的左臂管网格、每顶点 ≤4 骨骼且权重和为 1
的权重表、固定相机，以及独立判对基准：

| 片段 | 场景 | 注入问题 | 程序结论 |
| --- | --- | --- | --- |
| `seg_baseline` | 近静止对照 | 2mm 噪声，无缺失 | `OK` |
| `seg_weight_spike` | 极端快速挥击 | 干净标记；权重含尖刺/穿透绑定缺陷 | `REWORK_WEIGHTS` |
| `seg_marker_bad` | 捕捉故障 | 噪声突发、离群点、9 帧连续遮挡 | `RECATURE_MARKERS` |
| `seg_mixed` | 混合问题 | 挥击 + 标记突发 + 权重缺陷 | `BOTH`（两份独立证据） |

固定种子下验收套件 11 项检查全部通过；种子缺陷清单见
`samples/expected_defects.json`（24 条拉伸边、穿透顶点 `[2,6,11]`
在两个权重片段峰值窗口内全部命中）。

## 需求实现对照

1. **解析与归一**：`rigcheck/ingest.py`、`rigcheck/naming.py` 解析
   标记轨迹 CSV、`skeleton.json`、`marker_map.json`、网格 CSV、权重长表、
   真值 CSV/NPY、相机与片段登记；统一为右手 Y-up、米/弧度/秒、30fps；
   关节名经显式别名表归一（`LeftElbow`/`L_Shoulder`/`Shoulder.R`/
   `left_wrist`/`左肩` 等）。输出 `input_manifest.json`（按帧时间与关节
   索引的完整清单 + `units` 单位记录）。对应关系缺失、权重和≠1、>4 骨骼、
   结构不完整等一律抛带稳定错误码的 `RigCheckError`（CLI 退出码 2），
   不做静默修正。错误码目录见 `rigcheck/errors.py`。
2. **IK 与真值比对**：`rigcheck/ik.py` 用每关节三标记簇正交化恢复局部
   旋转（父链按 `parent_indices` 取各自父世界旋转，支持左右分支），
   旋转向量按 `limits_rad` 逐轴投影并记录违背量；输出 `joint_angles.csv`
   （rotvec + 四元数）、`angle_errors.csv`（逐帧关节测地偏差度）与统计。
   干净片段最大偏差约 8°（2mm 噪声 + 平滑），均值 < 3°；故障片段
   p95 > 37°、最大 > 90°。
3. **平滑与插值**：`rigcheck/trajectory.py` 先对缺失段做最近邻线性插值
   （边界保持），再做窗口局部二次（Savitzky–Golay 风格）平滑以保留快速
   运动；输出 `trajectory_smoothed.csv`、`frame_residuals.csv`
   （逐帧 RMS/最大残差、抖动标记、缺失计数）。`StreamingTrajectorySmoother`
   提供延迟提交账本：帧残差提交即冻结，事后改窗口只影响未提交帧；验收
   专门断言已提交残差不变。`seg_marker_bad` 9 帧遮挡的重建 RMSE ≈ 5mm、
   最大 ≈ 12mm（对干净真值轨迹）。
4. **正向蒙皮与缺陷检测**：`rigcheck/math3d.py` 的 LBS 与生成器中独立
   实现的解析参考顶点最大差 ≈ 1.5e-9 m。`rigcheck/defects.py`：
   - 拉伸：每条唯一边的蒙皮后长度/静止长度比与绝对伸长，超
     `stretch_ratio_limit=2.0` 或 `stretch_abs_excess_m=0.06` 即记录，
     并按两端权重归属主关节；
   - 穿透：两条互补判据——(a) 蒙皮后三角面法向 + 顶点-面重心包含的
     有向带通判定（排除关联面与图距离 ≤2 的同片表面）；(b) 边–三角形
     Möller–Trumbore 真实相交检测。全部基于蒙皮后真实坐标与面片朝向，
     不看权重数值。输出 `stretch_edges.csv`、`penetration_vertices.csv`。
5. **片段诊断与双因分离**：`rigcheck/diagnose.py` 分别计算
   `marker_evidence`（残差分位/最大值、抖动帧、IK 偏差、限位违背、
   插值残差）与 `weight_evidence`。权重结论使用**真值角度归因 pass**
   （`weight_attribution_defects.json`：同一交付权重 + 内嵌真值角度再跑
   同一检测器），从而把“坏标记 → 坏 IK → 网格变形”与“权重本身错误”
   分开；混合片段输出两个独立证据块与 `BOTH` 结论，绝不合并。聚合报告
   `report.json` 给出 `recapture_markers` / `rework_weights` /
   `mixed_with_separate_evidence` 三份清单。
6. **单片段增量重算**：`rigcheck/pipeline.py` 的 `recompute_segment`
   只重算目标片段目录并从各片段 `segment_summary.json` 重建聚合报告；
   验收断言修正片段 `skinned_positions.npy` 与“修正数据全量重算”逐顶点
   `np.array_equal`，其余片段产物 SHA256 树完全一致、报告字段不变、
   `input_manifest.json` 不变。
7. **固定种子生成器与独立基准**：`rigcheck/generator.py` 用每数据流
   独立 `default_rng(seed+stream)`，同一配置两次生成的整棵文件树
   SHA256 完全相同；内置真值关节角 CSV、无噪声完整标记 CSV、独立实现的
   解析参考顶点 NPY 与 `expected_defects.json` 种子清单。
8. **诊断视图**：`rigcheck/render.py` 用 Pillow 离屏渲染，相机参数
   （`camera.json`）与诊断共用；画面叠加网格明暗、IK 骨架、平滑/原始
   标记与残差线段、超限拉伸边（橙红粗线）、穿透顶点（红色叉圆）与
   HUD 指标/图例；每片段输出若干 `*_fNNN.png` 与 `*_contact.png`
   联系表。渲染直接消费诊断的同一 `skinned_positions`、拓扑/权重归属与
   缺陷清单。

## 输出结构

```
output/full/
  input_manifest.json                 # 需求1：帧/关节/标记索引清单 + 单位记录
  report.json                        # 聚合诊断报告与片段索引
  file_hashes.json                    # 全部产物 SHA256
  segments/<segment_id>/
    trajectory_smoothed.csv           # 平滑轨迹 + 逐标记残差
    frame_residuals.csv               # 逐帧残差统计/抖动/缺失
    joint_angles.csv                  # 逐帧关节角(rotvec+quat)
    angle_errors.csv                  # 对真值的角度偏差
    limit_violations.csv              # 限位违背记录
    skinned_positions.npy              # (F,N,3) IK 蒙皮顶点（诊断/视图同源）
    fk_joint_positions.npy
    stretch_edges.csv                # 拉伸超限边 + 关节归属
    penetration_vertices.csv         # 穿透顶点/面/边 + 方法 + 深度
    defects_summary.json              # IK 蒙皮缺陷统计
    weight_attribution_defects.json   # 真值角度归因 pass（权重根因依据）
    skinning_reference_check.json     # 对解析参考顶点的一致性
    diagnosis.json                    # 双证据诊断
    segment_summary.json              # 片段摘要 + 产物哈希（增量重建用）
    views/*.png                       # 离屏诊断图 + 联系表
```

## 错误码

| 代码 | 含义 |
| --- | --- |
| `E_INPUT_FORMAT` | 文件缺失/JSON/CSV 结构或列错误 |
| `E_UNIT_UNSUPPORTED` | 声明的单位/坐标系无法归一 |
| `E_JOINT_NAME_UNKNOWN` | 关节名无规范 id 或对称别名 |
| `E_SKELETON_STRUCTURE` | 父级/环/根/限位结构错误 |
| `E_MARKER_JOINT_MISSING` | 标记映射到骨架中不存在的关节 |
| `E_CORRESPONDENCE_INCOMPLETE` | 跟踪关节缺少完整三标记簇或反向不完整 |
| `E_MARKER_FRAME` | 轨迹帧不连续/重复/标记缺失 |
| `E_WEIGHT_SUM` | 顶点权重和不为 1（容差 1e-6） |
| `E_WEIGHT_BONE_UNKNOWN` | 权重引用未知骨骼 |
| `E_WEIGHT_STRUCTURE` | 权重缺失/重复/单顶点 >4 骨骼 |
| `E_MESH_STRUCTURE` | 网格顶点/面/边引用或枚举不一致 |
| `E_TRUTH_DATA` | 真值角/参考顶点形状或行数不匹配 |
| `E_SEGMENT_NOT_FOUND` | 片段 id 不存在 |
| `E_CONFIG` / `E_OUTPUT` | 配置非法 / 产物写入失败 |

CLI 遇到领域错误打印 `ERROR <code>: ...` 并以退出码 2 结束；未预期异常
打印堆栈并以 3 结束。

## 验收结果

`python3 -m rigcheck verify` 与 `python3 -m unittest tests.test_acceptance`
执行同一套 11 项检查（报告写入 `output/acceptance_report.json`）：

- 固定种子两次生成逐字节一致（31 个文件哈希）；
- 解析/别名/单位/输入清单正确；5 类坏输入错误码 + CLI 退出码 2 命中；
- IK 干净片段最大偏差 < 10°、故障片段 > 20°；超限角记录违背量并投影；
- 缺失帧插值 RMSE ≈ 5mm；流式账本窗口变更不改变已提交残差；
- 蒙皮对独立解析参考最大差 ≈ 1.5e-9 m；
- 种子拉伸边 24/24、穿透顶点 [2,6,11] 在两个权重片段窗口内全部命中；
- 四段结论分别为 `OK / REWORK_WEIGHTS / RECATURE_MARKERS / BOTH`；
- 单片段修正后局部重算与全量重算顶点数组完全相等，其余片段 125 项级
  产物哈希不变、报告字段不变；
- 两次全量运行 125 个输出文件字节相同；
- 66 张 PNG 可被 Pillow 打开、尺寸等于相机配置、含足量异常 overlay 像素。

## 代码布局

```
rigcheck/
  cli.py          命令行入口（generate/validate/run/make-correction/
                  recompute-segment/verify）
  verify.py       验收套件（tests 与 CLI 共用）
  generator.py    固定种子数据集 + 种子缺陷 + 独立解析参考
  ingest.py       严格解析与校验
  naming.py       关节别名/坐标系/单位归一
  math3d.py       旋转/Kabsch/SVD/FK/LBS
  topology.py     网格拓扑、规范边枚举、邻接、拓扑近邻掩码
  trajectory.py   插值、窗口平滑、残差、抖动、提交账本
  ik.py           标记簇 IK、限位投影、真值偏差
  skinning 见 math3d.linear_blend_skinning
  defects.py      拉伸 + 朝向穿透 + 边面相交检测
  diagnose.py     双证据片段诊断与聚合清单
  pipeline.py     编排、产物落盘、全量/增量
  render.py       Pillow 离屏诊断视图
  store.py        确定性 IO 与哈希
  errors.py       错误码目录
tests/test_acceptance.py
run_acceptance.sh
```
