皮影剧团在数字彩排时，制作人员把影人关节层级、灯幕平面与观众圈层关系一并交给调度员复核：手指关节一旦超出限位，灯幕上的影子轮廓就会扭曲，而上一场观众圈的口碑波动又会改变下一场交涉指令的档位。目前制作人员只能凭肉眼判断哪一段影子变形，也说不清是哪一圈的声誉变化把交涉推到了临界档，排练往往要反复试演才能定下方案。剧团希望有一套本机可反复运行的程序，从固定种子生成的关节与圈层样本出发，逐关节裁决姿态、投影出影子轮廓、逐轮传播声誉、映射交涉档位，并在修改一条交涉指令后只重推受影响的圈层，与全量重推逐项核对。

任务环境与准备：
准备 Python 运行环境，并安装 NumPy 以支撑投影栅格化与声誉传播的数值计算。
在仓库内创建固定种子样本文件，使用 python3 运行程序并生成骨骼结构摘要、影子轮廓与逐轮声誉序列。
本地运行诊断视图，读取生成的轮廓图与声誉序列，核对越限关节位置与传播来源圈层。

业务要求：
1. 装载固定种子生成的皮影角色关节层级与灯幕参数，逐关节校验父子关系成树且无环、限位上下界满足下界不大于上界、灯幕平面法向非零，输出含关节编号、父编号、限位区间与层深的骨骼结构摘要；父节点缺失、成环或限位非法时返回业务码 E_SCHEMA 并指出关节编号与字段名。
2. 对每个关节按限位上下界做角度钳制，汇总越限关节清单，逐项给出越界方向、越界量（有符号角度差）与所属灯幕轮廓区域编号；未越限关节的钳制后角度等于输入角度，越限量恰为钳制前后差值，保证后续投影与钳制结果一致。
3. 以钳制后的关节角度沿骨骼链累乘变换得到各关节世界位置，按灯幕平面参数做正交投影并栅格化为影子轮廓图，输出轮廓前景像素集合与连通性诊断；统计前景连通块数量与闭合环数量，标记断裂处像素坐标与缺口宽度，并与未钳制初始角度投影结果做差异像素统计。
4. 以观众圈层为节点、圈间影响权重为边构建声誉传播图，按轮次迭代传播声誉变化，每轮传播量受衰减系数与信任度调节；输出每个圈层逐轮的声誉分值与信任度演化序列，并记录每条传播路径的贡献依据。
5. 把声誉分值与信任度按档位阈值映射为交涉裁决结论，输出裁决结论、命中的档位边界、依据的声誉数值与受影响的交涉指令编号；当声誉分值恰落在两档边界时按预定规则给出唯一结论并可复现。
6. 当调度员修改某条交涉指令后，沿圈层依赖闭包圈定受影响的圈层与指令集合，仅重算该集合的声誉传播与交涉裁决，并与全量重推结果逐项比对，输出增量与全量的逐项一致性报告及首处差异定位。
7. 按固定种子生成本地确定性样本，覆盖关节层级与限位、灯幕平面参数、观众圈层关系图（节点、圈间权重、初始声誉与信任度）与交涉指令序列，并写入仓库内文件；同一份种子重复生成逐字段一致，供姿态裁决、影子轮廓与声誉演化在相同输入上复核。
8. 提供姿态与声誉传播诊断视图：在影子轮廓图上标出越限关节对应的扭曲位置，并按轮次列出各圈层声誉分值、信任度与传播来源圈层，使制作人员能定位影子变形处与声誉传导路径。

验收：
以固定种子样本核对越限清单、影子轮廓连通性与逐轮声誉手算结果，检查档位边界裁决可复现，增量与全量重推逐项一致。

---

## 本机程序实现（`shadow_rehearsal/`）

上述任务已实现为可反复运行的 Python 程序，仅依赖 `numpy`（栅格化与传播数值计算），诊断视图另用 `matplotlib`/`Pillow`，测试用 `pytest`。当前环境为 Python 3.14 + NumPy 2.5.5，依赖见 `requirements.txt`。

### 一键运行

```bash
# 可选：安装依赖（环境已预装时会直接满足）
python3 -m pip install -r requirements.txt

# 一键流水线：生成样本 -> 全量复核 -> 诊断视图 -> pytest -> 独立验收
bash scripts/run_pipeline.sh

# 或分步执行
python3 -m shadow_rehearsal generate      # 按固定种子生成 samples/shadow_sample_seed_20261206.json
python3 -m shadow_rehearsal run           # 全流程并写出 output/ 全部产物
python3 -m shadow_rehearsal diagnose      # 读取轮廓图与声誉序列，重绘诊断视图与报告
python3 -m shadow_rehearsal check-schema --sample samples/shadow_sample_seed_20261206.json
python3 -m shadow_rehearsal incremental --instruction NEG-002 --field impact --value 12.0
python3 -m pytest -q                      # 29 项单元/集成测试
python3 scripts/verify_acceptance.py      # 独立第二套计算的验收核对（ACCEPTANCE PASS）
```

### 仓库结构

- `shadow_rehearsal/sample_gen.py`：固定种子（默认 `20261206`，`numpy.random.default_rng`）确定性样本生成；同种子重复生成逐字段、逐字节一致。
- `shadow_rehearsal/schema.py`：装载校验。父节点缺失/多根/成环/不可达、`limit_min > limit_max`、`screen.normal` 零向量等返回业务码 `E_SCHEMA` 及 `joint_id`、`field`；通过后输出含关节编号、父编号、限位区间、层深的骨骼摘要。
- `shadow_rehearsal/posture.py`：逐关节钳制。约定 `overflow_signed_deg = angle_input - angle_clamped`（越上界为正、越下界为负），未越限钳制角等于输入角；FK 采用 `W_j = W_parent·T(offset_j)·Rz(θ_j)` 沿链累乘。
- `shadow_rehearsal/projection.py`：由灯幕法向构造正交基做正交投影，粗线段/关节圆盘栅格化；8 邻接连通块、4 邻接背景孔洞（闭合环）、跨块断裂像素坐标与缺口宽度、钳制/未钳制差异像素与分区域统计。
- `shadow_rehearsal/reputation.py`：圈层有向加权图逐轮传播：`contrib = decay·weight·trust_source·wave_source`，`wave_{k+1}=Σ contrib`，声誉逐轮累积，信任按 `rate·wave/scale` 裁剪更新；每轮每条边的贡献依据与每圈层来源圈层均入台账。
- `shadow_rehearsal/negotiation.py`：`score = 0.8·mean(rep)+0.2·100·mean(trust)`（6 位量化），边界 `[60,70,80]` 采用预定规则 `lower_inclusive_take_upper`（恰落边界归入更高档），结论唯一可复现。
- `shadow_rehearsal/incremental.py`：修改指令后按有向边求圈层前向依赖闭包与受影响指令集；闭包内重算、跨边界边贡献冻结自基线台账，再与修改后全量重推递归逐项比对，输出一致性报告与首处差异定位。
- `shadow_rehearsal/diagnose.py`：`output/diagnostic_view.png`（轮廓图叠加区域网格、全部关节、越限关节红圈/未钳制橙叉、钳制-未钳制差异黄块、声誉与信任曲线）与 `output/diagnostic_report.md`（全部中文表格）。
- `scripts/verify_acceptance.py`：用独立 BFS 与独立参考传播实现核对全部关键结果。
- `tests/test_shadow_rehearsal.py`：覆盖 `E_SCHEMA` 四类错误、钳制/FK 手算、投影映射、环/断裂缺口、声誉第 1 轮硬编码手算、边界 tie 规则、增量一致性与端到端产物。

### 当前固定样本的关键结果（种子 20261206）

- 26 个关节构成单根树（根 `J_PELVIS`），越限 3 个：`J_F2_R`（越上界 +16.8173°，`REGION-r0-c1`）、`J_F3_R`（越下界 −7.5497°，`REGION-r0-c1`）、`J_ANK_R`（越上界 +12.5289°，`REGION-r2-c2`）。
- 钳制轮廓：前景 1717 px、连通块 1、闭合环 1（双腿 stance 围成）、断裂 0；与未钳制投影差异 82 px（`r0-c1` 手指区 61、`r2-c2` 踝区 21）。
- 档位锚点：`NEG-001` 依据 C0（声誉 80.0、信任 0.80）决策分恰为 80.0，命中边界 80 并按规则判 `T3 强化交涉`。
- 增量演示：把 `NEG-002.impact` 由 `-3` 改为 `+12`，依赖闭包为 `{C2,C3,C4,C5}`、受影响指令 `NEG-002..NEG-005`；增量与全量 30 个圈层-轮次字段行及 5 条裁决逐项一致（最大差 0），并使 `NEG-003` 由 T1 跨到 T2（经 `E9 C2→C3` 传播）、`NEG-005` 由 T0 跨到 T1（经 C2→C4/C5→C4 链）。

### 产物清单（`output/`）

`bone_summary.json`、`posture_verdict.json`、`contour_diagnostics.json`（含前景像素集合）、`contour_diff.json`、`shadow_mask.npz`、`shadow_contour.png`、`reputation_series.json`、`reputation_rounds.csv`、`negotiation_verdicts.json`、`incremental_report.json`、`diagnostic_view.png`、`diagnostic_report.md`、`run_summary.json`；样本文件在 `samples/shadow_sample_seed_20261206.json`。
