一批同层位出土的骨骼碎片在清洗台上摊开后，多块碎骨的整体外轮廓高度相似，修复员按外形摆放拼出的结构却与相邻骨骼部位对不上，说明其中混入了仅整体形似、断裂边并不咬合的碎片。修复员手头有每块碎片的高分辨率灰度影像、碎片在影像坐标系下的外轮廓多边形与断裂边标注、出土位置与层位记录、骨骼部位参考模板，以及人工标注的可拼接碎片对与所属部位真值，需要用一套本机离线运行的分析内核先筛掉误配再确定拼接组。

任务环境与准备：
准备 Python 3 运行环境，安装运行所需的 NumPy 与 Pillow。
在仓库内放置固定种子生成的碎片灰度影像、轮廓多边形与断裂边标注、骨骼部位参考模板及人工标注的碎片配对真值文件。
提供本机入口命令读取碎片目录与配置并输出候选匹配清单、拼接组与低置信复核清单。

业务要求：
1. 对每块碎片影像提取外轮廓与断裂边轮廓段，按等弧长重采样得到轮廓曲率序列，并输出以轮廓采样点为基准的形状上下文描述子，保证表征结果对平移与整体缩放不敏感。
2. 从碎片表面区域计算纹理密度、主导走向与风化程度，形成与形状表征一一对应的纹理签名，并标记纹理因风化置信度偏低而不可用的碎片，此类碎片后续匹配只能依据形状与断裂边。
3. 以形状上下文描述子距离与纹理签名距离合成分片两两相似度，为每块碎片生成按相似度排序的候选匹配清单，清单需记录形状分与纹理分各自的贡献，避免单一分数掩盖参与决策的依据。
4. 对候选匹配对做断裂边轮廓段的局部几何一致性验证：沿两条断裂边做弧长参数化对齐后比较法向夹角与曲率走势，配合方向连续性检查，剔除整体形似但断裂边不咬合的误配，并记录每条被判负的匹配对所违反的具体几何条件。
5. 依据验证通过的匹配关系与骨骼部位参考模板把碎片归入拼接组，输出每组内的匹配证据与所属部位，对依赖证据不足或存在组别冲突的碎片单独列入低置信人工复核清单，不得强行归组。
6. 在新一批清洗后的碎片影像到达时，仅重算新增与清洗状态变化的碎片表征及其相关相似度与匹配验证，更新拼接组，并核对更新后的拼接组与整批全量重算结果一致，不一致时定位到具体受影响的碎片与匹配对。
7. 把每块碎片的表征、候选匹配清单、几何验证结论、拼接组与复核清单持久化到本地存储，支持按碎片编号、层位与拼接组检索回看，并保留每次更新的版本以便修复进度交接。
8. 对影像缺失轮廓多边形、断裂边标注不完整、轮廓点数不足或断裂边过短无法做几何验证的输入须给出明确业务错误码，且不得产生该碎片的匹配与归组结论。

验收：
以人工标注的可拼接碎片对与部位归类为真值，检验候选排序、几何验证剔除形似负样本及局部重算与全量重算的拼接组一致。

---

# 实现与使用指南（离线分析内核 GSB-BoneAssembly）

本仓库在上述任务书基础上交付了一套纯本机离线运行的骨骼碎片拼接分析内核（仅依赖 NumPy 与 Pillow，无 scipy / OpenCV / 网络服务），并内置固定种子合成数据与人工真值，可直接复现验收。

## 目录结构

- `bone_assembly/`：分析内核包
  - `geometry.py`：等弧长重采样、无量纲曲率序列、切线相对形状上下文（平移/缩放/旋转容差）、影像分割与 Moore 轮廓追踪、Otsu 阈值、多边形掩码/IoU。
  - `texture.py`：表面区域纹理密度、结构张量主导走向（并换算为相对轮廓主轴的夹角）、风化/坑斑/粗糙度与置信度，低置信标记 `usable=false`。
  - `features.py`：单碎片表征提取与输入校验闸门（业务错误码）。
  - `matching.py`：形状上下文距离 + 全轮廓曲率 + 断裂边曲率的形状分，与纹理签名分按权重融合；逐碎片全量排序候选清单，记录形状/纹理各自贡献。
  - `fracture.py`：断裂边弧长参数化对齐（双向遍历 + 弧移搜索）、法向夹角残差、曲率走势相关/RMSE、方向连续性；逐条记录违反条件；并由对应点 Kabsch 估计碎片间相似变换。
  - `templates.py`：部位参考模板加载；组级“配准拼合整体轮廓 → 与模板完整形状匹配”的部位归类（另有碎片级外轮廓子序列匹配用于冲突检测）。
  - `grouping.py`：验证通过边建图、并查集连通分量成组、模板部位判定、冲突/证据不足分流复核，不强行归组。
  - `incremental.py`：增量视图 vs 全量重算视图的分区/通过边/候选判定比对，定位受影响碎片与匹配对。
  - `store.py`：SQLite 版本化存储（runs/fragments/representations/pair_scores/verifications/groups/reviews）与按编号/层位/组检索。
  - `pipeline.py` / `cli.py`：批次编排、内容哈希增量复用、产物落盘与本机命令行入口。
  - `synth.py`：固定种子数据生成器（互补断裂边真组、形似硬负样本、风化片、坏输入、第二批增量）。
  - `evaluate.py`：对照人工真值的验收指标。
- `scripts/generate_data.py`：重新生成全部夹具数据（种子 `20261204`）。
- `scripts/acceptance.py`：全新临时存储端到端验收（batch1 → batch2 增量+一致性 → 真值评估）。
- `tests/test_core.py`：不变性、错误码、并查集与影响定位的轻量测试。
- `configs/default.json`：全部阈值与权重。
- `data/templates/TPL_*.json`（+ `*_preview.png`）：5 个骨骼部位参考模板（股骨/肱骨/胫骨/指趾骨/肋骨）。
- `data/batches/batch_001/`：首批 19 条（14 块有效碎片 + 5 个缺陷输入），含 `manifest.json`、`images/*.png`、`annotations/*.json`。
- `data/batches/batch_002/`：第二批 4 条（新增 `RIB1/RIB2` 真对；`FEM1/FEM2` 重新清洗、影像与清洗状态变化、几何不变）。
- `data/truth/ground_truth.json`：6 个可拼接真对、5 个真值组与部位标签、3 对形似硬负样本、风化/清洗标记、5 个错误码期望。
- `store/assembly.db`：已按下列流程运行生成的本地存储（含两个运行版本与 v1/v2 表征）。
- `output/`：最新清单与 `output/runs/<run_id>/` 每版快照（candidates/verifications/groups/review/errors/report/representations/consistency）。

## 环境准备

```bash
python3 --version          # 已验证 Python 3.14.4
python3 -c "import numpy, PIL; print(numpy.__version__, PIL.__version__)"
pip3 install -r requirements.txt   # numpy>=2.0, Pillow>=10（当前环境已满足：2.5.5 / 13.0.0）
```

运行期完全离线；若要重建数据：`python3 scripts/generate_data.py`（会覆盖 `data/` 下生成文件，固定种子保证可复现）。

## 本机入口命令

入口为 `bin/bone-assembly`（自动设置 `PYTHONPATH`，优先使用 `.venv` 否则用 `python3`），等价于 `python3 -m bone_assembly.cli`。在仓库根目录执行：

```bash
# 第一批：全量提取表征、候选排序、几何验证、归组、落库与产物
./bin/bone-assembly run --fragments-dir data/batches/batch_001 \
    --config configs/default.json --store-dir store --output-dir output

# 第二批：仅重算新增/清洗状态变化碎片及其相关配对与验证，更新组，并核对增量==全量
./bin/bone-assembly run --fragments-dir data/batches/batch_002 \
    --check-consistency

# 对照人工真值验收（排序/负样本剔除/分组部位/错误码/纹理标记/增量一致性/定位自测）
./bin/bone-assembly evaluate

# 检索回看
./bin/bone-assembly query fragment FEM2
./bin/bone-assembly query layer T3-L2
./bin/bone-assembly query groups
./bin/bone-assembly query group GRP-FEMUR
./bin/bone-assembly history
./bin/bone-assembly verify          # 对最新运行重新做增量 vs 全量核对

# 一键端到端验收（独立临时存储，不污染仓库 store/）与核心单测
python3 scripts/acceptance.py
python3 tests/test_core.py
```

`run` 的标准输出会直接打印：每组 `group_id/状态/部位/成员/证据对数/置信度`、复核碎片及原因、错误碎片业务码、增量复用计数与一致性结论；JSON 明细在 `output/` 与 `output/runs/<run_id>/`。

## 输入标注约定

批次目录含 `manifest.json`，其 `fragments[]` 给出 `fragment_id` 与相对路径 `annotation`/`image`（缺 manifest 时自动扫描 `annotations/*.json` 并推断 `images/<id>.png`）。标注 JSON 关键字段：

```json
{
  "fragment_id": "FEM1", "layer": "T3-L2",
  "find_spot": {"grid": "G3", "x_cm": 12.4, "y_cm": 5.1, "depth_cm": 32.0},
  "cleaning_state": "raw|cleaned",
  "contour": [[x, y], ...],
  "fracture_edges": [
    {"edge_id": "FEM1-E1", "points": [[x, y], ...], "contour_index_range": [90, 145], "cut_id": "C-FEM-1"}
  ]
}
```

坐标均为该碎片影像坐标系下的像素坐标；每块碎片影像是独立裁切/摆放的，生成器对每块施加了随机旋转、统一缩放与平移，以验证表征的不变性。

## 业务要求到实现的映射

1. 表征：外轮廓等弧长重采样 128 点 → 无量纲曲率序列 + 128×60 形状上下文（径向按中位距离归一、角度相对局部切线）；断裂边各自重采样 64 点并输出切线/法向角与曲率。SC 距离用循环移位取最优；平移/缩放不敏感，且对平面旋转容差。
2. 纹理：内部区域（多边形腐蚀后）letterbox 归一到 128×128 计算密度、结构张量主导走向（并给相对轮廓主轴夹角）、风化与置信度；低于 `texture.min_confidence=0.40` 标记 `usable=false` 与 `BONE_W5001_TEXTURE_LOW_CONFIDENCE`，配对自动退化为纯形状+断裂边（候选行 `texture_used=false`、纹理贡献记 0）。
3. 候选：`shape_dist = 0.35*SC距离 + 0.50*断裂边曲率距离 + 0.15*全轮廓曲率距离`；纹理距离可用时 `sim = 0.70*(1-shape_dist) + 0.30*(1-tex_dist)`，不可用时 `sim = 1-shape_dist`。每碎片输出完整排序，行内同时给出 `shape_contribution`、`texture_contribution` 与各子距离。送验集合 = 每碎片 Top10 ∪ 全局 SC≤0.22 的形似对 ∪ 断裂边距离≤0.24 的高相似对。
4. 几何验证：对候选对枚举所有断裂边组合，弧长归一参数化对齐（正/反遍历 × ±0.18 弧移），比较对齐后法向角残差 RMS、曲率相关/归一 RMSE、方向连续性与重叠率；阈值见 `configs/default.json` 的 `fracture`。判负对在 `verifications.json` 与数据库中记录具体违反码：`GEOM_NORMAL_ANGLE_MISMATCH`、`GEOM_CURVATURE_TREND_MISMATCH`、`GEOM_DIRECTION_DISCONTINUITY`、`GEOM_ALIGNMENT_OVERLAP_LOW` 及实测值/阈值。
5. 归组：通过验证的边构成图，并查集连通分量即拼接组；组内用验证边对应的 Kabsch 相似变换把各碎片轮廓配准到同一帧、光栅化求并集并追踪整体外轮廓，再与 5 个模板做完整 SC+曲率匹配定部位（正确组距离 0.02–0.06，显著低于错误模板）。证据含每条边的边段 id 与全部几何指标。无通过边的带断裂边碎片（如 `REV1` 与 4 个干扰片）进入 `REVIEW_INSUFFICIENT_EVIDENCE`；模板/组冲突进入 `REVIEW_TEMPLATE_AMBIGUOUS`/`REVIEW_GROUP_CONFLICT`/`REVIEW_CROSS_PART_CONFLICT`，绝不强行归为 confirmed 组。
6. 增量：以影像+标注 SHA256 组合内容哈希判定新增/清洗状态变化；仅重算脏碎片表征、涉及脏端点的配对分数与候选验证，其余沿用最近运行结果并在统计中计数（本数据第二批：新增表征 2、变化 2、复用 0；重算配对 54、沿用 66；重验 43、沿用验证 56）。随后对存储中全部有效碎片从路径重新全量计算，比对分区/通过边/当前候选判定；本批结果 `consistent=true`、0 受影响碎片/配对。若不一致，报告 `affected_fragments` 与 `affected_pairs` 精确定位；`tests`/验收中的注入错位自测证明定位器可抓到 `B` 碎片与 `A|B` 对。
7. 持久化与版本：SQLite `store/assembly.db` 保存碎片登记、按 `(fragment_id, rep_version)` 的表征历史、每个 `run_id` 的候选/验证/组/复核行与运行统计；`output/runs/<run_id>/` 保存同版 JSON 快照。`query fragment/layer/group/history` 支持按编号、层位（如 `T3-L2`）、拼接组与版本时间线回看（`FEM1/FEM2` 可看到 v1 首批原始影像 → v2 清洗后影像）。
8. 输入错误码：`BONE_E1001_IMAGE_MISSING`（影像缺失/不可读）、`BONE_E1002_ANNOTATION_MISSING`（标注缺失/解析失败）、`BONE_E2001_CONTOUR_POLYGON_MISSING`（无外轮廓多边形/格式无效）、`BONE_E2002_CONTOUR_TOO_FEW_POINTS`（顶点<6）、`BONE_E2003_CONTOUR_DEGENERATE`（面积退化）、`BONE_E3001_FRACTURE_ANNOTATION_INCOMPLETE`（断裂边缺坐标/点数不足）、`BONE_E3002_FRACTURE_EDGE_TOO_SHORT`（弧长<24px）。错误碎片只写入 `errors.json`/`fragments.status=error`，不产生表征、候选与归组结论。

## 本次固定数据的验收结果（`output/acceptance_report.json`）

- 候选排序：6 个真值对在至少一个方向排名均为第 1，`MRR=1.0`，Hit@1/3/5/8 均为 6/6。
- 几何筛选：6/6 真对通过（法向 RMS ≤0.2°、曲率相关 ≈1.0、方向连续性 1.0）；3/3 人工硬负样本全部判负并记录违反条件（如 `FEM1|NEG1` 法向 RMS 65.5°、曲率相关 0.07；`NEG3|NEG4` 法向 RMS 47.4° 且方向连续性 0.70）。
- 归组与部位：预测 5 组与真值成员集精确一致 5/5，部位正确 5/5，11 个真值碎片标签 11/11，配对 precision/recall/F1 = 1.0；真值碎片无一直入复核。
- 错误码：5/5 与 `ground_truth.json.error_cases` 一致。
- 纹理标记：清洗后 `FEM1` 可用（conf≈0.54），重度风化的 `FEM2`（conf≈0.32）与 `NEG3`（conf≈0.28）不可用，符合期望。
- 增量一致性：batch2 增量结果与全量重算分区完全一致（0 受影响碎片/配对）；影响定位注入自测通过；`tests/test_core.py` 3 项测试通过；`scripts/acceptance.py` 8 项检查全部 PASS。

## 调参与复现提示

- 阈值集中在 `configs/default.json`，可用 `--config` 指向自定义配置；运行统计与报告含每次运行的配置指纹（`config_fingerprint`），配置变化时增量会自动退化为全量重算相关结果。
- 重新生成数据后建议清空 `store/` 与 `output/` 再按上述两批命令运行（或直接运行 `python3 scripts/acceptance.py` 做隔离验收）。
- 合成数据中真断裂边为同一曲线的互补反向副本，形似负样本共用近似外轮廓但使用不同曲率风格的假断裂边，因此验收同时覆盖“高外形/纹理相似但边不咬合”的剔除路径。
