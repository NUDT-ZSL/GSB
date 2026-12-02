# SmokeEgress · 含烟尘疏散通道应急照明可达照度评估内核

面向消防战训评估场景的本地可复现内核：在**固定种子**生成的 L 形（带 90° 转角）
疏散通道几何、面元划分、非均匀烟尘浓度场与消光系数、近端/转角应急光源、观察视点序列
和解析参考辐照度采样点之上，完成
**场景校验 → 形态因子矩阵（含解析核对）→ 无烟尘漫反射辐射度迭代 → 路径透射率积分
（采样敏感性 + 独立精确参考）→ 含烟尘照度合成与深度排序视点透明合成 → 可见区段判定与
补光/排烟建议 → 修订增量重算与全量对照 → 版本化快照防过期** 全流程。

仅依赖 **NumPy + Python 标准库**，不访问网络、不依赖外部服务。题目原文见
[`TASK_PROMPT.md`](TASK_PROMPT.md)。

## 一键运行（WSL Ubuntu / Linux，Python 3.10+）

```bash
# 0) 准备环境（环境已自带 NumPy 时可跳过；脚本只在缺 numpy 时 pip 安装）
bash scripts/setup_env.sh            # 或 python3 -m pip install -r requirements.txt

# 1) 生成固定种子场景（运行一次即产出 scene/ 全部数据文件）
python3 -m smoke_egress.cli generate --scene-dir scene

# 2) 校验 + 输出面元清单/面积/光源列表
python3 -m smoke_egress.cli validate --scene-dir scene

# 3) 求解并写出全部照度/透射率数据与诊断报告、快照
python3 -m smoke_egress.cli run --scene-dir scene --out outputs/run1

# 4) 验收：解析一致性、衰减方向、增量=全量、错误码、快照过期拒绝（含两轮修订演示）
python3 -m smoke_egress.cli verify --scene-dir scene --run-dir outputs/run1

# 或一条命令完成 生成→校验→求解→验收（推荐）
./run.sh all                          # 等价 make all / python3 -m smoke_egress.cli all

# 单元/端到端测试（16 个，约 8 秒，使用小型同构场景）
./run.sh test                         # 或 python3 -m unittest discover -s tests -v
```

也可 `pip install -e . --no-deps` 后使用控制台命令 `smoke-egress ...`。

**退出码约定**：`0` 成功；`2` `E_SCHEMA`（结构/面元完整性）；`3` `E_IO`；
`4` `E_SNAP`（快照版本过期）；`5` `E_ACCEPT`（验收未过）；`6` `E_EXTINCTION`
（消光系数越界）；`7` `E_POWER`（光源功率非法）；`8` `E_GEOMETRY`；`1` 其它错误。

## 业务要求 → 实现与产物映射

| 要求 | 实现模块 | 关键产物（`outputs/run1/`） |
| --- | --- | --- |
| 1 读取/校验场景，错误码拒绝，输出面元清单/面积/光源 | `schema.py` `generator.py` `errors.py` | `patch_list.json`、`patches.csv`、`lights.json`；越界分别抛 `E_EXTINCTION/E_POWER/E_SCHEMA` |
| 2 形态因子矩阵、行和归一化、对称性误差、逐对解析核对 | `geometry.py` | `form_factors.npy`、`form_factor_report.json` |
| 3 无烟尘漫反射辐射度迭代、逐轮残差、收敛次数、轨迹留存 | `radiosity.py` | `radiosity_trace.json`、`base_illuminance.csv` |
| 4 面元间/面元-视点路径透射率、采样敏感性、独立参考比对 | `smoke_field.py` `transport.py` | `transmittance_pair_paths.csv`、`transmittance_view_paths.csv`、`transmittance_report.json` |
| 5 透射率乘入间接贡献合成含烟尘面元照度；深度排序透明合成逐视点、次序无关 | `synthesis.py` `pipeline.py` | `smoke_patch_illuminance.csv`、`viewpoint_illuminance.csv`、`viewpoint_composite.json`、`viewpoint_order_check.json` |
| 6 可见区段/不可见清单/照度-阈值差值/补光或排烟建议 | `visibility.py` `responses.py` | `visibility_segments.csv/.json`、`recommendations.json` |
| 7 浓度/功率修订后仅重算受影响范围，并与全量逐面元逐视点一致 | `revisions.py` `incremental.py` | `incremental_smoke.json`（+diff CSV）、`incremental_power.json`、`revision_smoke/`、`revision_power/`、`scene_revisions/` |
| 8 带浓度场/光源版本的快照；旧快照识别版本变化并拒绝用于比较 | `snapshot.py` | `snapshot.json`、`snapshot_manifest.json`；`snapshot check` 返回 `E_SNAP` |
| 总验收与中文诊断报告 | `verify.py` `report.py` | `acceptance.json`、`diagnostic_report.md` |

## 场景与数据契约（固定种子 `20261203`）

通道为 L 形挤压空间：近腿中心线上 `(0,0)→(14,0)`，转角中心 `(14,0)`，远腿
`(14,0)→(14,12)`；净宽 `2.4 m`（半宽 1.2）、高 `3.0 m`，总长 `26 m`。

- `scene/scene.json`：schema `smoke-egress-scene/v1`，含 `corridor` 参数、`patches[]`
  （`patch_id/role/center/normal/u/half_u/half_v/area/reflectance/emission/...`）、
  `lights[]`、`viewpoints[]`、`reference_points[]`、`form_factor_checks[]`、
  `smoke_field` 元数据与 `versions`。
- `scene/smoke_field.npz`：节点网格 `xs/ys/beta`（间距 0.5 m，`beta` 单位 1/m，
  合法区间 `[0, 2.0]`）；`scene/smoke_field_grid.csv` 为可读网格。
- `scene/reference_irradiance.json`：8 个路线采样点的 Lambert 点光源余弦律解析
  直接照度（无烟尘）。
- `scene/scene_manifest.json`：文件 SHA-256 与版本号。

本次生成规模：**108 个面元**（地板 18、顶棚 18、墙体 68、两端开口黑面 2、
灯具面元 2）、**2 个应急光源**（`L_NEAR` 近端 `(2.0,0,2.97)` 1800 lm；
`L_CORNER` 转角 `(14.0,0,2.97)` 2600 lm，灯具 0.60×0.24 m 朗伯面）、
**16 个视点**（沿中心线弧长每 1.6 m，水平照度传感器高 0.15 m、法向 +z）、
8 个解析辐照参考点、24 对形态因子解析核对（18 对地板-顶棚正对、2 对外角
垂直共边、4 个独立标准构型）。

版本标识（内容哈希）：浓度场 `smoke-v1-0a13cad9bf`，光源配置
`lights-v1-076874fa32`。修订后分别产生 `smoke-v2-…` / `lights-v2-…`。

## 数值方法要点

- **形态因子**：`F[i,j]` 为面元 `i→j` 的角系数，满足互易 `A_iF_ij=A_jF_ji`、
  封闭包络行和 ≈1。所有面元为轴对齐矩形；目标矩形的内层积分使用**微分面元→
  矩形的闭式解**（由二维散度定理得到的 `T0/Tu/Tv` 初等原函数），源面元用
  Gauss-Legendre（默认 16 阶）积分；共边奇异对因此仍可达 ~1e-7 精度。
  对 L 形转角凹口处跨弯、视线离开通道体积的约 1.5k 对路径，改用带
  `segments_inside_union` 板层区间可见性掩码的双 GL 积分。解析核对采用
  平行正对矩形与垂直共边矩形的标准闭式公式（`vf_parallel_opposed` /
  `vf_perpendicular_shared_edge`）。
- **辐射度**：`B = E + diag(ρ) F B`，Gauss-Seidel 不动点迭代，记录每轮更新残差与
  方程残差；主场景 17 轮收敛到更新残差 `5.8e-12`。发射面元 `E=P/A`（lm/m²），
  输出照度单位 lux。
- **透射率**：`τ=∫β(x,y) ds_3D`，`T=e^{-τ}`。主积分用 128 区间复合 Simpson；
  敏感性用梯形法 N∈{8,16,32,64,128,256}；独立参考 `T_ref` 通过在每条网格线
  交点处切分线段、在单元内对双线性场限制出的二次函数**精确积分**得到，并记录
  每条路径穿越的网格单元供增量失效判定。
- **含烟尘合成**：`H_smoke[i]=Σ_j F[i,j]·T[i,j]·B0[j]`，显式拆分为
  直接项 `(F·T)E` 与间接（反射）项 `(F·T)(ρH0)`；因 `0≤T≤1` 且非负，
  必有 `H_smoke≤H0`。视点照度为 `Σ_v,i w[v,i]·B_smoke[i]·T_view[v,i]`，
  按深度远→近排序做透明合成台账，最终用 `math.fsum` 归约并做打乱次序核对。
- **可见性与建议**：相邻视点构成区段，以最差端点含烟尘照度与阈值
  `1.0 lx`（疏散走道地面最低水平照度常用判据，可在 `SolveConfig` 调整）比较；
  利用缓存的逐流明响应系数 `ViewResp` 计算最有效灯具的补光功率（含 1.25
  安全系数与 `[1,5000] lm` 合法上限），并由等效透射率反解排烟消光系数缩放
  目标 `κ`（需降低百分比）。
- **增量**：烟尘修订按“变化节点→变化单元→脏路径→受影响行/视点”依赖传播，
  仅重算脏路径与受影响记录；功率修订利用线性响应 `x_new=x_old+ΔP·response`
  零路径/零辐射度重算。两者均与同配置全量重算逐值比对。

## 本次实测结论（`outputs/run1/acceptance.json`，15/15 PASS）

- 形态因子：24/24 解析核对通过，高阶数值对闭式最大相对差 `7.5e-8`；矩阵内
  地板-顶棚/外角共边条目与闭式一致到 ~1e-15；行和区间 `[0.99995, 1.02707]`
  （最大偏差 2.71%，容差 5%）；显著对最大相对互易误差 `3.66e-3`（容差 1%）；
  功率平衡 吸收/发射 = `1.0053`。
- 透射率：Simpson 对精确网格参考最大差 面元间 `4.2e-5`、面元-视点 `6.1e-5`
  （容差 2e-3）；N=256 敏感性对照最大差 `≤2.3e-5`。
- 解析参考辐照度：8/8 点一致，点光源余弦律与有限面积光源数值最大相对差 `0.68%`
  （容差 6%，差异来自灯具有限面积）。
- 衰减方向：108 面元、16 视点均无 `含烟尘>无烟尘` 违约；面元
  `H_smoke/H0∈[0.067,0.797]`，视点 `E_smoke/E_base∈[0.011,0.542]`；
  打乱面元处理次序重算最大差 `0.0`。
- 场景故事：无烟尘视点照度全程 `≥1.38 lx`（辐射度方案看似达标）；非均匀浓烟
  集中在远腿纵深 `y≈4.6–9.4 m`，含烟尘后 `SEG-10…SEG-14`（里程约
  `17.0–25.0 m`）共 5 段不可见，最差点 `V13` 仅 `0.048 lx`，对阈值缺口
  `0.952 lx`。
- 调整建议：`SEG-10`（烟团边缘，最差 0.755 lx）把 `L_CORNER` 由 2600 提至
  约 4368 lm 即可达标（合法）；`SEG-11…14` 单灯补光需 3.0万–8.2万 lm，
  远超 5000 lm 上限，建议排烟把消光系数场缩放到 `κ≈0.44/0.28/0.28/0.03`
  （即降低约 56%/72%/72%/97%）或增设灯具。
- 修订一致性：排烟演示（深烟区 β×0.30）增量 vs 全量 面元最大差
  `1.4e-14`、视点 `5.6e-17`；132 个网格单元变化，仅 66/108 面元与相关视点
  重算，不可见段 5→3。功率演示（`L_CORNER` 2600→4200 lm）面元最大差
  `1.2e-8`、视点 `4.7e-9`（相对 ~2e-9，迭代容差量级），不可见段 5→4
  （`SEG-10` 被补光消除，与建议一致）。
- 快照版本：当前 `snapshot.json` 对 `scene/` 新鲜；对 `scene_revisions/`
  两个修订场景执行 `snapshot check` 均被拒绝并返回 `E_SNAP`（退出码 4）。
- 业务错误码：构造越界 β（99）、负功率（-120 lm）、删除面元三类变异场景，
  分别得到 `E_EXTINCTION/6`、`E_POWER/7`、`E_SCHEMA/2`，CLI `validate`
  进程退出码一致；16 个 unittest 全部通过。

## 反复调整参数的方式

- 调整阈值/采样阶数/容差：写一个 JSON 配置（字段见 `smoke_egress/config.py`
  的 `SolveConfig`），用 `--config config.json` 传给 `run/verify/incremental/all`。
- 调整烟尘浓度或光源功率：可直接改 `scene/smoke_field.npz` 或
  `scene/scene.json` 中 `lights[].power_lm` 与对应灯具面元 `emission`
  （`power/area`）后重新 `run`；或用内置修订演示：
  `python3 -m smoke_egress.cli incremental --revision smoke --exhaust-scale 0.3`
  与 `--revision power --light L_CORNER --new-power 4200`，结果写入
  `outputs/run1/incremental_*.json` 与 `revision_*/`。
- 加载旧快照做方案比较前必须 `python3 -m smoke_egress.cli snapshot check
  --snapshot outputs/run1/snapshot.json --scene-dir scene`；版本不一致会以
  `E_SNAP` 拒绝。

## 目录结构

```
smoke_egress/          # 内核包（仅 NumPy + 标准库）
  __init__.py          # 版本、错误码、退出码、合法物理范围
  errors.py            # 带业务码的异常类型
  config.py            # SolveConfig 与配置哈希
  generator.py         # 固定种子通道/面元/烟场/光源/视点/解析参考生成
  schema.py            # 加载与业务校验（面积预算、范围、引用完整性）
  geometry.py          # 面元帧、GL 积分、闭式角系数、矩阵、可见性
  smoke_field.py       # 双线性烟场、Simpson/梯形积分、精确网格参考
  radiosity.py         # Gauss-Seidel 辐射度迭代与轨迹/能量平衡
  transport.py         # 路径表与透射率批量计算
  synthesis.py         # 含烟尘照度合成、视点深度排序透明合成
  responses.py         # 逐流明线性响应（建议与增量复用）
  visibility.py        # 区段判定与补光/排烟建议
  revisions.py         # 排烟/功率修订场景构造
  incremental.py       # 增量更新 + 全量对照 + 演示编排
  snapshot.py          # 版本化快照与过期拒绝
  report.py            # CSV/JSON/NPY 写出与中文诊断报告
  verify.py            # 15 项验收与错误码/快照契约测试
  cli.py / __main__.py # 命令行入口
scripts/               # setup_env.sh、run_tests.sh、generate_scene.py
tests/                 # 16 个 unittest（小型同构场景，离线）
scene/                 # 固定种子生成的场景数据（运行 generate 产出）
outputs/run1/          # 完整结果、报告、快照、修订对照（运行 all 产出）
run.sh / Makefile / pyproject.toml / requirements.txt
TASK_PROMPT.md         # 任务原文
```

## 模型边界说明

本内核按任务规定的工程化路径建模：烟尘对**已求解的无烟尘辐射度贡献**按逐路径
Beer 透射率做衰减合成（含直接/间接拆分），未在衰减后的 `F·T` 上重做完整
多跳辐射度；视点为路线上的水平照度传感器与深度排序透明累加。所有数值均为确定性
（固定种子、无随机采样进入主结果；仅次序无关性检查使用固定 permutation），
重复运行结果可复现。
