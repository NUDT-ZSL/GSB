# luthier_geom —— 乐器描述到可比琴体几何方案的离线生成与核验流水线

把制琴师笔记与试奏记录中的材料名、纹理走向、音色评语，离线转成**可复查、可比对、
可增量修改**的琴体几何方案：

```
文本解析(偏移/未识别词) -> 结构化约束清单 -> 冲突标记与双策略消解
   -> 41 维条件向量 + 固定种子 -> 四轮确定性体素场(15 个独立块)
   -> Marching Cubes 表面网格(OBJ/NPZ/STL) -> 厚度/自交/断链/比例/容积核验
   -> 方案目录持久化 -> 局部增量重算(逐体素比对) -> 多方案比选 -> 31 项已知答案验收
```

全程仅依赖 Python 3 与 NumPy（网格提取优先使用环境中已有的 SciPy，缺失时自动回退
内置 NumPy 体素边界提取），**无需网络或外部语料**。

## 快速开始

```bash
# 环境检查（本机共享 Python 已含 numpy 2.5.5 / pytest / scipy）
bash scripts/setup_env.sh

# 一键复现：样本 -> 演示方案集 -> 增量修改 -> 比选 -> 31 项验收 -> pytest
bash scripts/run_all.sh plans

# 或分步执行
python3 run.py fixtures --data-dir data --seed 20261208     # 生成 30 份确定性样本与标注
python3 run.py verify                                        # 运行 31 项验收（约 80s）
python3 -m pytest tests -q                                  # 19 个单元/已知答案测试
```

所有输入输出路径均通过命令行参数指定；默认结果写入工作目录下的 `plans/`，
验收报告写入 `artifacts/acceptance/acceptance_report.json`。

## CLI 入口

| 命令 | 作用 | 常用参数 |
| --- | --- | --- |
| `fixtures` | 按固定种子生成 `data/descriptions.json` 与 `data/morphology_annotations.json` | `--data-dir --seed` |
| `parse` | 解析样本/文本为结构化约束清单、未识别词（含字符偏移/行/列）与冲突 | `--input --sample --text --output` |
| `generate` | 生成并持久化单个方案（向量/快照/网格/表格/核验） | `--sample --policy safe\|faithful --root --grid-h --no-mesh` |
| `batch` | 24 份种子批量样本 safe 几何合法性扫描 | `--input --root --grid-h --output` |
| `modify` | 修改一项结构约束，只重算受影响块并与全量重生成逐体素比对 | `--scheme --part top\|back --region <5区>\|ALL --delta-mm --value-mm` |
| `resume` | 从第 2 轮快照继续，校验最终场校验和 | `--scheme --from-round` |
| `compare` | 按违规数/冲突数/厚度合规度稳定排序多方案 | `--root` |
| `verify` | 运行 31 项已知答案验收并写报告 | `--root --report --skip-batch` |
| `all` | fixtures + 演示方案集 + 比选 + verify | `--root --report` |

也可使用等价入口 `python3 -m luthier_geom ...` 或 `python3 cli.py ...`。

解析示例（题目退化样本）：

```bash
python3 run.py parse --input data/descriptions.json \
  --sample SMP-DEG-BROKEN --output /tmp/broken_parse
# -> unknowns=['残页缺角']，命中 KW-DEFECT-GAP（轮廓断链/侧板缺段/链不闭合）
```

局部加厚背板（只重算 `back::lower_bout` 一个块）：

```bash
python3 run.py modify --root plans \
  --scheme plans/SMP-000-PROMPT__safe__s20261208__08a2392c \
  --part back --region lower_bout --delta-mm 0.6
# 增量差异摘要写入 <新方案目录>/incremental_diff.json，mismatch_voxels=0
```

## 数据与标注（`data/`）

- `keyword_lexicon.json`：关键词规则表（材料/纹理/部位/木纹/音色/缺陷/数值/区域提示），
  每条规则带 `rule_id`、权重、来源级与量化区间提示；另含笔记套语表与噪声词表。
- `process_params.json`：工艺参数表——5 个纵向区域（`lower_bout/lower_waist/waist/
  upper_waist/upper_bout`）× 面板/背板的厚度可加工上下限、琴身长/宽/有效弦长范围、
  长宽比可行带、共鸣箱容积范围、消解顺序与网格参数。
- `descriptions.json`：固定种子 `20261208` 生成的 30 份样本：
  - `SMP-000-PROMPT`：主样本（云杉面板/通直纹理/低音醇厚/共鸣偏暖/枫木虎纹/中频略紧）；
  - 5 份退化样本：`SMP-DEG-THICK`（厚度 1.4mm 低于 lower_bout 工艺下限 2.2mm，
    噪声“咖啡渍、墨点”）、`SMP-DEG-CONFLICT`（暖/大档 vs 紧/小档描述矛盾，
    噪声“钢笔字迹”）、`SMP-DEG-SELFINT`（腰线截面回折自交，锚点 (253,131)，
    噪声“绘图尺划痕”）、`SMP-DEG-BROKEN`（腰线轮廓断链，缺口中点 (241.2,120.136)，
    宽 17.97mm，噪声“残页缺角”）、`SMP-DEG-RATIO`（身长 560/弦长 650=0.8615
    超出比例带，噪声“录音笔编号留存”）；
  - `SMP-RND-001..024`：24 份种子批量样本（含 9 份调试留痕原文）。
  每份样本内嵌 `annotations`：期望规则元组与字符偏移、期望未识别词及偏移、形态标注。
- `morphology_annotations.json`：退化样本的已知答案锚点、容差、规则来源与期望消解值。

生成器逐字节确定：`python3 run.py fixtures` 重写的 `descriptions.json` 与随仓文件
逐字节一致（验收第 3 项）。

## 约束映射与冲突消解

- 解析按“数值正则（带上下文优先级）+ 字面短语最长匹配 + 区域上下文传播”记录每条命中的
  `rule_id / matched / start_char / end_char / line / column`；未被规则或套语覆盖的
  残段即为未识别词（如咖啡渍、钢笔字迹等人为噪声批注），带原文位置输出。
- 约束按原文顺序编号 `C001…`（区域提示只传播上下文、不占编号）。因此 P000 自然得到
  `C004=KW-TIMBRE-RICH（低音醇厚）`、`C005=KW-TIMBRE-WARM（共鸣偏暖）`、
  `C009=KW-TIMBRE-MIDTIGHT（中频略紧）`，与题面验收口径一致。
- 冲突类型：`interval_disjoint`（容积区间互斥）、`thickness_below/above_process_min/max`、
  `envelope_length_out_of_range`、`envelope_ratio_infeasible`。每条冲突保留全部参与约束
  与双方区间，**不静默丢弃**。
- 消解顺序（可执行、写入报告）：`工艺硬限 > 来源级（制琴师笔记 > 试奏记录）> 词权 >
  出现顺序`。
  - `safe`（默认）：工艺硬限优先裁剪（THICK 的 1.4mm → lower_bout 面板 2.2mm），
    容积矛盾按来源/词权/顺序取优势簇（P000/CONFLICT 暖侧 `[12,13]L` 胜出，
    winner=C004，落选 C009/C010 保留为备选）；结构缺陷（自交/断链）不被裁剪，照常注入并核验。
  - `faithful`：保留最先出现的原始取值（THICK 保留 1.4mm 并在锚点定位越界；
    RATIO 保留 560/650 并定位比例不可行）。

## 条件向量与确定性体素场

- 条件向量固定 **41 维**（`luthier_geom/vectors.py` 的 `VECTOR_LAYOUT`）：23 个规则激活位
  + 18 个数值/消解/种子分量（显式厚度、L/W/弦长、容积目标与跨度、顶/背厚度目标、
  轮廓系数、暖度/紧度、缺陷标志、冲突/未识别词计数、策略码、种子与样本哈希分数）。
- 体素场按 5 区域 × 3 部件（`top/back/rib`）拆成 **15 个互不依赖的块**，每块是
  `(block_id, spec, seed)` 的纯函数；四轮沉积记录 `round / stage / applied_components /
  occupied_voxels / checksum` 并保存逐轮 NPZ 快照。相同描述、参数、种子重复运行时，
  向量与逐轮计数/校验和逐项一致。
- 坐标约定（mm）：x 为琴身长度（x=0 下 bout 尖端，x=L 上 bout），y 为宽度（居中），
  z 为深度（居中）；轮廓为余弦插值的琴身半宽曲线，容积目标通过反推侧板深度满足。

## 网格、厚度表与核验清单

- 表面网格由最终体素场经 Marching Cubes 提取，写出 `mesh/body.obj`、`body.npz`
  （`vertices/triangles`）与二进制 `body.stl`，并回读校验坐标有限、三者三角面数一致。
- `tables/stations.csv`：5 区域 × 10 x 分箱 × 5 y 分数 = **250 个测站**，每站含
  top/back 连续厚度（确定性微扰 + THICK 局部薄点高斯衰减）。
- `tables/thickness_regions.csv`：5 区域 × top/back = 10 个桶的 min/mean/max 与工艺限、
  合规标记（即“厚度 10/10 合规”）。
- `tables/contour_dimensions.csv`：5 个区域的 x 跨度与最大半宽/全宽（共鸣箱轮廓尺寸）。
- `verification.json` 的 `findings` 逐条给出：`type`（`thickness_oob/self_intersection/
  contour_broken/body_length_oob/ratio_infeasible/volume_oob`）、`region`、
  `location{x,y,z}`、`measured`、`sources{constraint_ids, rule_ids, process_ids}` 与
  回溯说明。自交检测同时包含二维轮廓线段求交（含段索引/交点）与腰部面片空间哈希
  三角相交扫描；断链检测沿主链有序线段检查端点间隙。

## 增量修改与比选

- `modify` 依据修改的部件/区域定位受影响块（如 `back::lower_bout`），仅重算该块体素，
  其余块复用父方案 `blocks/block_index.npz`；肋板 z 边界使用名义厚度，与面板/背板局部
  加厚解耦，保证块间独立。
- 同时用新规格从零全量重建，逐块逐体素比对，结果写入
  `<新方案>/incremental_diff.json`（`full_regen_compare.equal/mismatch_voxels`）。
  验收实测：单块修改重算 1 块、变化 78,034 体素、mismatch=0；全局背板加厚重算 5 块、
  变化 123,422 体素、mismatch=0。
- `resume` 从 `round_2.npz` 重建场并执行收敛轮，最终校验和与原 `round_3` 记录一致。
- `compare` 扫描 `plans/`，按 `违规数 ↑ → 冲突数 ↑ → 厚度合规桶 ↓ → 基础方案优先 →
  scheme_id` 稳定排序，输出 `comparison.json/csv`；合法 P000 方案稳定居首。
- 方案目录命名：`<sample_id>__<policy>__s<seed>__<向量哈希8>`，派生修改追加
  `__mod_<修改哈希8>`。每个目录保存 `scheme/constraints/params/spec/condition_vector/
  verification.json`、`rounds/`、`blocks/`、`mesh/`、`tables/`。

## 验收结果

`python3 run.py verify` 执行与题面验收一一对应的 31 项核对并写出
`artifacts/acceptance/acceptance_report.json`（schema `luthier-acceptance/v1`）：

- 环境/样本集/生成器逐字节确定性（30 份、seed=20261208、bytes 一致）；
- 6 个代表样本 + 24 份批量样本的关键词映射、未识别词与偏移逐项一致；
- P000/THICK/CONFLICT 冲突标记、消解顺序、取舍值与保留约束正确；
- 4 类退化定位落在标注锚点容差内（THICK 80.64,-81.97；FOLD 253,131；
  GAP 241.2,120.136；RATIO 280,0,46）；
- P000 safe 完全合法、厚度 10/10、容积 12.4682L（落入 [12,13]L）；
- 重复运行逐轮记录一致、24 批量 safe 零违规（约 7s）；
- 持久化完整、OBJ/NPZ/STL 可加载且有限、250 测站/5 区域表齐全；
- 单块/全局增量与全量逐体素一致、差异摘要落盘、快照续算校验和一致、比选稳定；
- CLI `--help` 与 `parse --input ... --sample ... --output ...` 退出码 0。

最近一次完整运行：**31/31 通过（约 83s）**；`pytest tests -q`：**19 passed**。

## 目录结构

```
run.py / cli.py            # 本地 CLI 入口
luthier_geom/              # 流水线包
  textparse.py             # 词典/正则解析、偏移、未识别词
  constraints.py           # 约束清单、冲突检测、safe/faithful 消解
  vectors.py               # 41 维条件向量
  fixtures.py              # 固定种子样本与形态标注生成
  geometry.py              # 轮廓/分区/测站/缺陷配方
  voxel.py                 # 15 块确定性体素场与四轮快照
  mesh.py                  # MC/回退网格 + OBJ/NPZ/STL + 自交扫描
  validator.py             # 厚度/自交/断链/包络/容积核验
  store.py                 # 方案目录持久化
  pipeline.py              # 生成/批量/增量/续算/比选编排
  acceptance.py            # 31 项验收套件
data/                      # 词典、工艺参数表、生成的 descriptions/标注
tests/                     # pytest 已知答案测试
scripts/                   # setup_env.sh / run_all.sh
docs/task_spec.md          # 原始任务书存档
plans/                     # 运行结果方案目录（gitignore，可重新生成）
artifacts/acceptance/      # 验收报告
```
