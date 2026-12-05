# PaperFold Studio · 纸艺立体模折叠求解与灯幕影子复核

面向纸艺教学工作室的本机命令行程序：从固定整数种子生成的平面展开图出发，
校验顶点 / 折线 / 连接边 / 限位 / 目标点 / 灯幕参数，构建折面邻接图与折线
关节链，用循环坐标下降（CCD）+ 关节限位钳制求解各折线旋转角，沿关节链
累乘正运动学得到折叠后折面位置，核对连接边不可伸长性，检测折面三角形穿透，
把折面正交投影并光栅化为灯幕影子轮廓（连通块 / 闭合环 / 缺口 / 灯架遮挡），
并支持目标微调后的“祖先链局部重解 vs 全量重解”逐折线、逐像素比对。

运行只需 Python 3 与 NumPy；PNG/PGM 编码、JSON、连通标记、轮廓追踪均使用
Python 标准库 + NumPy 自行实现，不依赖网络或外部数据。

## 快速开始

```bash
cd paperfold_studio

# 一键：检查 NumPy（缺失时按 requirements.txt 安装）-> 固定种子生成样本 -> 全流程 -> 10 项验收
bash run.sh

# 等价入口
python3 main.py check            # 生成数据并运行全部验收，退出码 0=全部通过
python3 -m paperfold check       # 模块方式等价
```

`check` 会写出 `output/acceptance_report.json` 与 `output/acceptance_report.txt`，
当前固定种子 `20261206` 下为 **10/10 PASS、退出码 0**；并附带 9 个回归测试：

```bash
python3 -m pytest tests -q          # 或
python3 -m unittest discover -s tests -v
```

仅准备环境（可选）：

```bash
python3 -m pip install -r requirements.txt   # numpy（pytest 仅测试用）
```

## 命令行入口

所有命令支持 `--config config/config.json`（默认即项目内配置）。

| 命令 | 作用 |
| --- | --- |
| `python3 main.py generate` | 按配置种子生成全部样本、真值与手工投影响应掩码到 `data/` |
| `python3 main.py validate --input data/sample_reachable.json` | 只做需求 1 校验，输出带编号错误清单；失败退出码 2 |
| `python3 main.py topology --input data/sample_reachable.json` | 输出邻接图、唯一关节链位置与每个折面的祖先折线集合 |
| `python3 main.py run --input data/sample_reachable.json --out output/reachable --reference data/reference/reachable_shadow_mask.pgm` | 单样本完整流程：求解→FK→边长→干涉→影子图→报告 |
| `python3 main.py tune` | 读取 `data/tune_override.json` 与 `output/reachable/solution.json`，做局部/全量重解对照 |
| `python3 main.py check` / `all` | 生成 + 负例拒绝 + 两个场景 + 微调对照 + 字节确定性 + 产物完整性验收 |

## 生成的样本（固定整数种子，本地生成）

`config/config.json` 可调种子、三角形边长、分支数 / 链长、限位与真值角度范围、
求解容差、栅格分辨率、灯幕视窗、灯架尺寸、微调量与不可达构造搜索参数。

| 文件 | 内容 |
| --- | --- |
| `data/sample_reachable.json` | 7 个三角形折面（根 F0 + A/B 两条 3 折分支）、6 条折线、15 条连接边、6 个折面端点目标；目标由种子真值角度正运动学生成，**可达** |
| `data/sample_unreachable.json` | 同一拓扑的故意构造样本：两条分支根折线限位 ±120°，目标由 ±142° 生成（超出限位）；确定性搜索选出在钳制姿态下使 `F_A1 × F_B2` 三角形穿透的构型，内嵌设计碰撞与求解器黄金碰撞 |
| `data/sample_invalid.json` | 需求 1 负例：重复编号、区间反转、区间退化、连接边引用不存在的折面下标、折线引用不存在顶点、重复连接边 |
| `data/sample_chain_conflict.json` | 通过 schema 校验但 `L_A_0` 声明的折面 `F_B1` 与其连接边 `E01` 引用的 `[F0,F_A1]` 不一致（需求 2 负例） |
| `data/tune_override.json` | 把 `T_A_TIP`（F_A3 端点 V_A3）按 `L_A_2 + 7.5°` 确定性微调后的新目标位置与祖先集合 |
| `data/reference/*.pgm` | 独立纯 Python 光栅化器从真值/设计姿态渲染的手工正交投影像素掩码 |
| `data/generation_manifest.json` | 每个生成文件的 SHA-256；同参数重跑逐字节一致（验收自动双生成比对） |

样本 JSON 的关键字段：`vertices[{id,x,y}]`（展开图 z=0 平面）、
`facets[{id,vertices:[3 个顶点]}]`、`fold_lines[{id,v0,v1,facet_a,facet_b,edge_id,min_deg,max_deg}]`
（角度为度，绕存储的 `v0→v1` 单位轴按右手定则为正）、
`connection_edges[{id,v0,v1,facets:[折面 id 或下标],orig_length_mm,kind}]`、
`targets[{id,facet,vertex,position_mm:[x,y,z]}]`、
`screen{origin_mm,u,v,normal,view_width_mm,view_height_mm,pixel_width,pixel_height,center_u_mm,center_v_mm}`、
`occluders[{id,kind,center_mm,size_mm}]` 与 `ground_truth`（解析边长、可达性、真值角、期望碰撞 / 遮挡 / 参考图哈希）。

## 算法与需求对应

1. **校验拒绝**（`paperfold/schema.py`）：收集式错误清单，每条含 `code / target_kind / target_id / reason`；
   覆盖编号重复 `E_ID_DUPLICATE`、角度区间反转 `E_RANGE_ORDER` 与退化 `E_RANGE_DEGENERATE`、
   连接边引用折面不存在 `E_EDGE_FACET_REF`、顶点 / 目标 / 灯幕参数错误等；有错误即拒绝求解（CLI 退出码 2）。
2. **拓扑关节链**（`paperfold/topology.py`）：折线经 `edge_id` 或端点匹配到连接边，
   核对边引用折面与折线声明一致、折线段确为两折面公共边；建邻接图并从 `root_facet` BFS 定向，
   每条折线获得唯一 `chain_index`，输出每个折面的根→叶祖先折线集合；不一致抛 `TopologyError`，
   带具体 `facet_id` 与 `fold_line_id`（写出 `output/topology_conflict.json`）。
3. **CCD 求解**（`paperfold/solver.py`）：每轮按链顺序逐关节做单轴最小二乘闭式更新
   （在垂直 crease 轴的平面内用复数相位 `arg Σ z_target·conj(z_actual)`），再钳制到 `[min,max]`；
   越界即置边界并累加 `clamp_count`；输出每条折线的最终角、`convergence_residual_deg`（末次更新量）、
   是否钳制 / 贴哪条边界 / 钳制次数，以及逐目标距离误差、迭代历史与停止原因。支持
   `active_joint_ids` 与暖启动，供局部重解使用。
4. **正运动学与边长**（`paperfold/kinematics.py`、`paperfold/edges.py`）：
   `M_f = J_L0(θ0)·J_L1(θ1)·…`，`J_L` 为绕展开图 crease 直线的 4×4 刚体变换；
   共享顶点在相邻折面下映射一致。逐条连接边比较折叠长度与内嵌解析原长，
   输出 `edge_id / original_length_mm / folded_length_mm / length_delta_mm / relative_elongation`
   与超差清单（本刚性模型偏差约 1e-12 相对量，容差默认 1e-6）。
5. **三角形干涉**（`paperfold/intersect.py`）：枚举折面三角形对，先剔除共享顶点（含共享折线）的
   邻接对并记录原因；对剩余对做 Möller–Trumbore 边-三角形穿透 + 共面重叠检测，
   输出 `pair_id / triangle_a / triangle_b / penetration_depth_mm / 两法向穿深 / 交弦长`。
   不可达样本命中 `F_A1__F_B2`（设计深 7.875 mm，求解复现 7.8750 mm），且清单精确到三角形。
6. **灯幕影子**（`paperfold/shadow.py`）：按灯幕 `(u,v)` 正交投影并映射到像素；
   向量化半平面光栅化 + 独立纯 Python 手工光栅化（验收逐像素一致）。
   分析输出前景 8-连通块数、边界角点图追踪的闭合环数、孔洞、凸包亏缺缺口
   （像素坐标 / 包围盒 / 宽度 / 质心）、与真值参考掩码的差异缺口；
   金属灯架（立杆 + 底座盒体）投影为遮挡掩码，逐连接边采样求覆盖段，
   输出 `occlusion_segments.json`（遮挡体 id、边 id、端点像素、进出点、覆盖比例）。
   产物：`shadow_mask.pgm`（精确掩码）、`shadow.png`（黑白轮廓）、
   `shadow_annotated.png`（折面边 / 蓝色闭合环 / 品红缺口标记 / 灰色灯架 / 红色遮挡段 / 橙色穿透三角形）、
   `shadow_preview.svg`（矢量复核图）、`shadow_report.json`。
7. **微调局部 vs 全量**（`paperfold/pipeline.py::run_tune_compare`）：以已存
   `output/reachable/solution.json` 为共同暖启动；局部仅更新 `T_A_TIP` 所属 F_A3 的祖先集
   `[L_A_0,L_A_1,L_A_2]`，其余折线冻结；全量更新全部折线。两者祖先关节浮点轨迹完全相同
   （角度差 0），冻结分支因基准解已收敛到 1e-9 mm 容差，再 refinement 差异约 1e-9°
   （容差 1e-8° 内）；影子掩码逐像素相同。报告 `output/tune/tune_compare.json` 给出
   逐折线 `local/full/abs_diff/consistent`、`all_angles_consistent`、`first_inconsistent_fold`
   与像素哈希 / 差异数。
8. **确定性生成**（`paperfold/generator.py`）：`np.random.default_rng(seed+流偏移)` 固定抽取
   限位半宽与真值角；所有 JSON `sort_keys + indent=2`、数值保留 9 位小数；
   验收在两个临时目录各生成一次并比对全部 SHA-256，且对主数据再生成一次比对，
   另对全部 JSON/PGM 输出在两次 `check` 间做哈希比对，均逐字节一致。

## 输出目录

```
paperfold_studio/
├── run.sh                     # 一键入口（环境检查 + check）
├── main.py                    # python3 main.py <command>
├── requirements.txt
├── config/config.json         # 全部可调参数（种子 / 几何 / 容差 / 灯幕 / 构造样本）
├── paperfold/                 # 程序包
│   ├── schema.py              # 需求1 校验
│   ├── topology.py            # 需求2 邻接图 / 关节链 / 祖先集
│   ├── geometry3d.py          # 刚体变换 / Rodrigues / 绕线旋转
│   ├── kinematics.py          # 需求4 正运动学与目标误差
│   ├── solver.py             # 需求3 CCD + 限位钳制
│   ├── edges.py               # 需求4 连接边长度核对
│   ├── intersect.py           # 需求5 三角形相交与穿透深度
│   ├── shadow.py              # 需求6 投影 / 双光栅化 / 连通环缺口 / 遮挡 / 绘图
│   ├── generator.py           # 需求8 固定种子生成器与不可达构造
│   ├── pipeline.py            # 单场景流程 + 微调对照
│   ├── acceptance.py         # 10 项验收编排与报告
│   ├── io_utils.py            # 确定性 JSON / PGM / 纯标准库 PNG
│   └── cli.py                 # 命令行
├── tests/test_paperfold.py    # 9 个回归测试
├── data/                      # 生成样本、微调覆盖、参考 PGM、清单
└── output/
    ├── acceptance_report.json / .txt
    ├── validation_errors.json          # 需求1 负例清单
    ├── topology_conflict.json          # 需求2 冲突清单
    ├── reachable/                      # 可达样本全套结果与图
    ├── unreachable/                   # 不可达样本全套结果与图
    └── tune/                           # 局部/全量对照与两张影子图
```

## 复核建议

- 先看 `output/acceptance_report.txt`：10 项检查逐条 PASS/FAIL 与关键数值。
- 打开 `output/reachable/shadow_annotated.png` 与 `shadow_preview.svg`：
  蓝色外轮廓应为单一闭合环、品红标记为检出缺口、红色段为灯架遮挡区段；
  `shadow_mask.pgm` 可与 `data/reference/reachable_shadow_mask.pgm` 直接做像素比对（验收为 0 差异）。
- 打开 `output/unreachable/shadow_annotated.png`：橙色加粗边即穿透三角形对
  `F_A1/F_B2`，红色密集段为灯架遮挡；`intersections.json` 给出精确到三角形的
  对编号与穿透深度，`out_of_bounds.json` 给出两条被钳制折线（各 65 次）与 6 个
  残余超差目标。
- 微调对照见 `output/tune/tune_compare.json`：`all_consistent=true`、
  `first_inconsistent_fold=null`、`shadow_pixel_comparison.pixels_identical=true`。
- 换种子 / 参数后重跑 `bash run.sh` 即可复现新样本与全套报告；同参数重跑结果逐字节一致。

## 备注

- 角度统一以度存储与报告，内部用弧度；投影为正交投影，灯幕平面由 `u/v/normal`
  与视窗 / 像素参数定义，像素坐标约定为像素中心 `(col+0.5, row+0.5)`、y 轴向下。
- 程序不写入任何绝对路径到报告以外的状态；所有输出路径由 `--out` 或配置相对项目根解析。
