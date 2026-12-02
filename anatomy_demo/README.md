# 解剖层级交互演示内核（anatomy-kernel）

面向解剖教学课件的本机可反复运行的交互演示内核：读取固定种子生成的器官层级
（编号、父子关系、AABB 包围盒、三角网格、默认可见性/透明度）与教师操作事件
（选中、显隐、透明度、剖切），逐操作输出：

- 完整器官状态表：有效可见性、继承隐藏来源（具体祖先编号）、乘法继承透明度；
- 剖切判定：AABB 粗筛 → 三角网格平面求交 → 截面多边形/面积/命中三角形数，
  未命中三分类（`plane_outside_bbox` / `grazing_boundary` / `target_hidden`）；
- 同屏可见器官对的固定密度视线采样遮挡面积比、由近及远排序的遮挡对清单与冲突项；
- 每条都引用依据（冲突项或未命中原因）的可执行调整建议，按可解除覆盖面排序；
- 单次操作的局部重算范围与“局部 vs 全量”逐项比对；
- 版本化快照、任意版本回退、回退后同序列重放一致性、层级版本不符 `E_SNAPSHOT`；
- stdin 逐行交互入口、整数退出码、`E_HIER/E_SNAPSHOT/E_OP` 同时写入 stderr 与报告。

仅使用 Python 3 标准库，无第三方依赖。开发与验证环境：WSL Ubuntu 26.04 + Python 3.14。

## 快速开始

```bash
cd anatomy_demo

# 1) 生成固定种子数据集（data/ 下已附带一份生成结果，可重复生成）
python3 -m anatomy_kernel.generate --out data --seed 20261203

# 2) 一键演示：生成数据 + 把脚本化操作序列管道送入 stdin 入口
./run_demo.sh

# 3) 人工边界样本 + 局部/全量比对 + 回退回放 + CLI 端到端校验
./verify.sh            # 或 python3 -m anatomy_kernel.validate

# 4) 本机交互：逐行键入操作，help 查看语法，Ctrl-D 结束
./interactive.sh
# 也可以直接：
python3 demo.py --hierarchy data/anatomy_hierarchy.json \
  --report work/report.json --markdown work/report.md --snapshot-dir work/snapshots
```

校验通过后查看 `work/validation_summary.json`（含每个样本的逐项断言、
局部/全量差异、回放差异、CLI 冒烟结果）与 `work/report.md`（课堂可读报告）。
工作区根目录另有便捷脚本 `../run_anatomy_checks.sh` 直接运行全部校验。

## 目录结构

```
anatomy_demo/
├── anatomy_kernel/
│   ├── model.py        # OrganDef / Hierarchy 数据模型与祖先/子树查询
│   ├── errors.py       # E_HIER / E_SNAPSHOT / E_OP 业务错误
│   ├── geometry.py     # 向量、Möller-Trumbore 求交、平面-三角形、缝合、面积、采样、原语网格
│   ├── hierarchy.py    # 层级 JSON 装载、重复编号/缺父/成环校验、层级版本指纹
│   ├── state.py        # 可见性继承传播 + 透明度乘法
│   ├── clipping.py     # 剖切两级判定与未命中三分类
│   ├── occlusion.py    # 视线采样遮挡比、遮挡对排序
│   ├── suggestions.py  # 证据驱动建议与覆盖面排序
│   ├── snapshot.py     # 版本化快照存储与层级版本校验
│   ├── engine.py       # Session：行解析、分派、局部重算、全量核对、轨迹记录
│   ├── report.py       # work/report.json 机读报告 + work/report.md + stdout 摘要
│   ├── cli.py          # stdin 交互入口与退出码
│   ├── generate.py     # 固定种子数据集生成器
│   ├── boundary.py     # 人工构造边界样本与可执行断言
│   └── validate.py     # 校验编排，产出 validation_summary.json
├── data/
│   ├── anatomy_hierarchy.json   # 种子 20261203 的 11 个胸腹腔器官
│   ├── ops.jsonl                # 14 步课堂叙事操作序列（含回退分支演示）
│   ├── bad_ops.jsonl            # 未知码/越界/不存在器官的 E_OP 夹具
│   └── boundary_checklist.json  # 人工边界样本清单（校验基准）
├── work/                        # 运行产物（报告、快照、校验摘要；可随时删除重建）
├── demo.py                      # 按路径直接运行的入口包装
├── run_demo.sh / verify.sh / interactive.sh
└── requirements.txt             # 仅标准库说明
```

## 输入格式

层级定义为 JSON：`{"seed": int, "meta": {viewpoint, sample_step, conflict_threshold},
"organs": [ {id, name, parent|null, bbox:[[min],[max]], mesh:[[[x,y,z],...],...],
default_visible, default_opacity, aliases} ]}`。
器官编号全局唯一；`parent` 必须存在且不得成环，否则装载即失败并报 `E_HIER`，
错误节点指向冲突编号（重复 id、缺父引用节点或回环闭合节点）。

操作事件逐行读取，支持两种行格式（空行跳过）：

```json
{"op":"select","id":"O05"}
{"op":"show","id":"O02"}
{"op":"hide","id":"O02"}
{"op":"opacity","id":"O01","value":0.45}
{"op":"clip","target":"O05","normal":[0,1,0],"offset":1.2}
{"op":"clip_off"}
{"op":"rollback","version":7}
{"op":"snapshots"}
```

透明度 `value` 必须在 `[0,1]`；平面方程为 `n·p = offset`。
等价的空格文本语法：`select O05`、`hide O02`、`opacity O01 0.4`、
`clip O05 0 1 0 1.2`（目标 + 法向三分量 + offset）、`clip-off`、`rollback 7`、`help`。
未知操作码、透明度越界、法向为零、引用不存在器官均为 `E_OP`：拒绝该操作、
不产生新快照、已提交状态保持不变，错误进入 stderr 与报告 `errors`。

CLI 参数：`--hierarchy`（必填）、`--report`（默认 `work/report.json`）、
`--markdown`（默认 `work/report.md`，传 `""` 关闭）、`--snapshot-dir`
（默认 `work/snapshots`）、`--ops-file`（从文件读操作，默认读 stdin）、
`--restore-snapshot`（启动时加载快照并校验层级版本）。

退出码：`0` 全部行处理完且无被拒操作；`1` 完成但存在 `E_OP/E_SNAPSHOT` 行级错误；
`2` 层级装载失败 `E_HIER`；`3` 启动快照层级版本不符 `E_SNAPSHOT`。

## 关键语义

- **可见性传播**：每个器官有自身显隐标志；有效可见 = 自身标志且所有祖先有效可见。
  不可见时 `hidden_by` 标注链上最近的显式隐藏器官编号（自身隐藏时为自身），
  `blocking_path` 给出根→目标中所有被显式隐藏的节点，供“先展开祖先路径”建议使用。
- **透明度继承**：`opacity_effective(节点) = opacity_own(节点) × opacity_effective(父)`，
  根的父因子为 1；隐藏不影响透明度链计算，重新显示后即时恢复。
- **剖切判定**：先对全部器官做 AABB 与平面的点积区间粗筛（记录 `bbox_candidates`）；
  再对目标三角网格逐三角形求交，线段端点按容差缝合为截面多边形并以三维叉积
  鞋带公式求面积。未命中优先级：目标有效不可见 → `target_hidden`；
  平面与目标 AABB 无交 → `plane_outside_bbox`；截面面积为零或截面中心 ±法向微探针
  不能同时落在实体内部（点内奇偶测试，交点距离聚类以消除共边双计数）→
  `grazing_boundary`。命中时输出 `section_area` 与 `hit_triangle_count` 及多边形坐标。
- **遮挡面积比**：视点默认 `[0,0,14]`（可在 meta 配置）。每对可见器官按包围盒
  沿视线方向的最近投影深度确定前后；在较远（被遮挡）器官朝向视点的 AABB 面上按
  `sample_step` 固定密度布细胞中心网格点，若当前剖切目标正是该器官则额外在截面
  多边形内同密度补点；每条采样向视点发射线段，用 Möller–Trumbore 判定是否穿过
  较近器官的三角网格（开区间命中），`ratio = 被挡采样数 / 总采样数`。
  `ratio > conflict_threshold`（默认 0.5）记为冲突。清单按遮挡器官近面深度由近及远排序。
- **建议**：每个冲突按遮挡器官聚合，给出 `hide_upper`（若遮挡者是目标祖先会附
  `cascade_warning`，因为隐藏祖先会按继承规则连带隐藏目标）与 `lower_opacity`
  （具体可执行数值）；剖切偏出/擦边给出 `reposition_plane`（法向方向、移动幅度、
  新 offset、可直接重放的 clip 动作）；目标被隐藏给出 `expand_ancestors`
  （根→叶 `show` 动作序列）。每条建议带 `evidence_refs`（`conflict:O02->O05:ratio=...`
  或 `clip_miss:O05:reason`），按覆盖冲突/未命中数降序排列。
- **局部重算**：选中不改变状态；显隐/透明度影响 `subtree(目标)`；剖切影响目标子树
  以及“新/旧剖切目标”相关遮挡对（切换剖切目标时旧目标的截面采样域失效，必须重算）；
  回退为全量恢复。未受影响器官与遮挡对沿用缓存；每步随后用独立全量重算逐器官
  （可见性、来源、路径、有效透明度）与逐遮挡对（方向、计数、比值、冲突标志）比对，
  差异写入记录 `recompute.state_diffs/pair_diffs`，校验摘要要求全部 `match=true`。
- **快照与回退**：v0 为装载基线，每个成功提交的操作写 `snapshot_vXXXX.json`
  （含层级版本指纹、种子、选择、自身显隐/透明度、当前剖切配置）。`rollback k`
  恢复 vk 并截断其后版本，随后新操作从 k+1 重新编号；同序列重放的状态表/剖切/
  遮挡对与原轨迹逐操作一致（`validate` 覆盖基线回退与中途回退两种重放）。
  加载快照时比对 `hierarchy_version`（层级定义 canonical SHA-256 前 16 位）与种子，
  不符即 `E_SNAPSHOT` 并在 `details` 中给出双方版本。

## 人工边界样本与校验基准（`data/boundary_checklist.json`）

| 样本 | 覆盖边界 | 关键基准 |
| --- | --- | --- |
| `B1-deep-hidden` | 深层隐藏、继承来源、透明度乘法、隐藏致剖切 C、建议可执行 | 孙节点来源=`B1-A`；有效 α=0.125；展开建议动作执行后剖切命中 |
| `B1b-root-source` | 根隐藏时来源标注根 | 深层 `hidden_by=B1-R`；展开路径 `[B1-R]` |
| `B2-clip-offset` | 剖切整体偏出包围盒（正/负向） | `plane_outside_bbox`，间隙 8/3；重定位到中心 offset=1 后面积≈4 |
| `B3-clip-graze` | 角点相切零面积、与顶面共面仅擦边界 | 均 `grazing_boundary`；中心平面正对照面积≈4 |
| `B4-overlap-full` | 器官完全重叠、投影全覆盖、非祖先遮挡 | 16/16 被挡 ratio=1.0 冲突；隐藏建议执行后对消失；透明度建议可落值 |
| `B5-overlap-partial` | 部分重叠与阈值边界 | 8/16 ratio=0.5；阈值 0.4 记冲突、0.5 严格不记 |
| `B6-same-name` | 父子同名不同编号 | 装载成功；状态表与遮挡对全程以编号区分，来源=`B6-P` |
| `E1/E2/E3` | 重复 id / 父引用成环 / 父引用缺失 | 均 `E_HIER` 且指出冲突节点 |
| `E4-op-rejection` | 未知操作码、透明度越界 | `E_OP` 拒绝且状态不变，合法后续操作照常提交 |
| `E5-snapshot-version` | 快照层级版本不符 | CLI 退出码 3、stderr/报告含 `E_SNAPSHOT` 与双版本；同版本恢复退出 0 |

最近一次 `./verify.sh` 结果：**VALIDATION PASSED**——7 个边界样本 73 项断言、
3 个层级错误基准、7 项操作拒绝核对、20 项 CLI 端到端核对（合计 103 项显式检查）
全部通过；全部操作步局部/全量比对一致，基线回退与中途回退两种重放零差异；
CLI 四条路径（演示 rc=0、坏操作 rc=1、快照版本不符 rc=3、同版本恢复 rc=0）
符合预期。明细见 `work/validation_summary.json`。

## 课堂演示脚本（`data/ops.jsonl` 叙事线）

选中躯干 → 调低躯干透明度（观察 α 沿树乘法）→ 切肝脏水平截面命中 →
两次切心脏分别演示“偏出包围盒”和“仅擦边界” → 隐藏胸腔 O02 →
再切心脏得到 `target_hidden` 并给出展开路径 → 显示 O02 后同一平面命中
（面积约 0.55、24 个命中三角形）→ 调低左肺透明度 → `rollback 7` 回到
“胸腔隐藏 + 心脏未命中”版本 → 重新显示胸腔并再次剖切，演示回退后分支续跑。
`work/report.md` 含每步完整状态表、冲突清单、建议与局部重算核对。
