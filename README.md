# 排水管网内窥缺陷轨迹恢复工具

面向城市排水管网巡检场景：从固定种子生成的内窥影像帧序列、逐帧缺陷候选框与
外观特征出发，用匈牙利算法完成逐帧关联，并对积水/污物造成的连续遮挡进行
轨迹片段恢复，输出遮挡起止帧、重连证据（外观余弦距离、预测位置偏差与阈值
比较）、轨迹置信度与人工复核清单，最终按恢复后的轨迹条数统计管段缺陷数量，
并与生成器内嵌真值核对重复计数/漏计。

## 快速开始

```bash
# 1. 环境（当前环境已自带 Python 3.14 + NumPy 2.5；按需安装）
python3 -m pip install -r requirements.txt

# 2. 生成固定种子样本（写入 data/samples/，含帧影像 PGM 与内嵌真值）
python3 generate_samples.py --seed 20261202

# 3. 对某个样本运行追踪 CLI
python3 -m pipe_tracker.cli \
    --sample-dir data/samples/sample_main \
    --config config/default.json \
    --output-dir output/sample_main

# 4. 一键验收（重跑全部 CLI + 97 项断言 + 错误码负向测试 + 种子确定性）
python3 verify_acceptance.py
```

也可以直接运行 `bash scripts/run_demo.sh` 完成“生成样本 → 全部样本跑 CLI →
验收”的完整流程。

## 目录结构

- `pipe_tracker/generator.py`：固定种子生成器，产出 5 个样本；
- `pipe_tracker/hungarian.py`：纯 NumPy 匈牙利最小指派（含矩形矩阵与禁配代价）；
- `pipe_tracker/tracker.py`：样本校验、逐帧关联、遮挡分类、全局重连、置信度、
  复核清单与真值核对；
- `pipe_tracker/cli.py`：命令行入口；
- `pipe_tracker/verify.py`：验收脚本（断言 + 错误码 + 确定性）；
- `config/default.json`：默认配置（阈值/权重/容忍帧数/复核阈值）；
- `data/samples/`：生成的样本数据（134 帧 PGM、候选、特征、镜头边界、真值）；
- `output/<sample>/`：三份结果 JSON；
- `tests/test_hungarian.py`：匈牙利算法单元测试。

## 生成的样本

| 样本目录 | 构造目的 | 期望工具结论 |
| --- | --- | --- |
| `sample_main` | 2 管段、7 目标、4 段闭合遮挡加 1 段延续到末尾的遮挡，覆盖两类中断原因 | 7 条轨迹与 7 个真值一一对应，计数完全一致，无重复/漏计 |
| `case_exact_tolerance` | 连续空帧恰好等于漏检类最大容忍帧数 5（等式边界） | 重连，`5 <= 5` 判定通过，输出等式边界证据 |
| `case_appearance_drift` | 遮挡后外观特征明显漂移（余弦距离约 0.41 大于 0.30），位置仍准确 | 拒绝重连，重现候选新建为 `TRK-0002`，旧轨迹进复核清单；真值核对报告如实给出预期重复 |
| `case_crossing` | 两目标交叉、同缺 2 帧后重现，2×2 代价矩阵中交叉边也过阈值 | 匈牙利全局指派选中对角，两条轨迹正确重连，记录全部 4 条边的距离与阈值比较 |
| `case_competition` | 一个重现候选同时满足两条待定轨迹（外观相近、位置均在阈值内） | 候选按最小代价分给 `CMP-A`（`TRK-0001`）；`CMP-B`（`TRK-0002`）保持中断并标记“存在竞争候选”，进入复核清单并列出竞争轨迹编号 |

## 样本数据格式

每个样本目录包含：

- `meta.json`：`seed`、分辨率、`feature_dim`、帧总数、管段 `segments`、
  镜头边界与 `case.expectations` 构造期望；
- `frames.json`：帧清单，每项含 `frame_id`、`timestamp`、`segment_id`、
  `image`（相对路径 PGM）；
- `frames/frame_XXXX.pgm`：纯 NumPy 渲染的 640×480 灰度内窥帧（管壁渐变、
  接缝环、裂缝/腐蚀/错口 glyph、积水污物遮挡块）；
- `detections.json`：逐帧候选 `{frame, det_id, bbox:[x,y,w,h], score,
  feature:[16维], truth_target_id}`；
- `shot_boundaries.json`：镜头边界清单；
- `ground_truth.json`：内嵌目标标识与遮挡真值（起止帧、原因、关联目标）。

追踪器本身只读取前四类输入；`ground_truth.json` 仅用于计数核对报告与验收。

## 配置项（`config/default.json`）

| 键 | 默认值 | 含义 |
| --- | --- | --- |
| `appearance_threshold` | `0.30` | 外观余弦距离阈值，严格小于才允许关联/重连 |
| `position_threshold_px` | `70.0` | 预测中心欧氏偏差阈值（像素） |
| `appearance_weight` / `position_weight` | `0.55` / `0.45` | 合成代价权重（内部归一化） |
| `max_tolerated_missing_frames` | `5` | “漏检或遮挡物无候选”最大连续空帧数 |
| `max_tolerated_missing_frames_occluded_by_other` | `12` | “被其他目标遮挡”最大连续空帧数 |
| `review_confidence_threshold` | `0.80` | 置信度低于该值输出“需人工复核” |
| `overlap_iou_threshold` | `0.30` | 遮挡原因判定的预测框/候选框 IoU 阈值 |
| `recent_feature_frames` | `5` | 重连参考使用的最近有效帧数量 |
| `confidence_*_weight` | 0.35/0.25/0.25/0.15 | 置信度四因子权重 |

配置文件可只写需要覆盖的键，其余取默认值；校验失败以业务错误码退出。

## 算法要点

1. **逐帧关联（第一阶段）**：首帧候选各自初始化片段；后续帧对每条活跃轨迹用
   最近帧最小二乘匀速模型预测位置、最近若干有效帧特征均值作外观参考，构建
   `w_app*余弦距离 + w_pos*min(位置偏差/位置阈值,1)` 代价矩阵（超阈值边置为
   禁配大代价），纯 NumPy 匈牙利算法求一对一指派；未匹配候选新建片段，未匹配
   轨迹进入待定并累计空帧计数。
2. **管段硬边界**：帧清单中的 `segment_id` 界定轨迹作用域，轨迹不跨管段关联；
   进入新管段时旧管段活跃片段在管段末尾正常收口，避免把相邻管段缺陷误连。
3. **中断识别与原因分类**：对每条待定片段的尾部空帧段，逐帧按匀速预测框与
   该帧其他候选计算 IoU；任一帧 IoU 高于 `overlap_iou_threshold` 判为
   “被其他目标遮挡”，否则判为“漏检或遮挡物无候选”；两类分别使用 12 / 5 的
   最大容忍空帧数，边界比较采用 `<=`（恰好等于容忍值仍可重连）。
4. **重连参考与门控**：以最近 `recent_feature_frames` 个有效帧特征均值（L2
   归一化）和匀速预测位置生成参考，逐个评估晚于片段最后有效帧的重现候选；
   仅当外观距离 `< 阈值`、位置偏差 `< 阈值`、空帧数 `<= 该原因容忍值` 时边合法。
5. **全局一对一分配（第二阶段）**：待定轨迹 × 所有候选片段首检测建矩阵，
   匈牙利求全局最小代价指派；一个候选只归属一条轨迹；同一候选对多条轨迹合法时
   代价最小者胜出，落选轨迹保持中断并记录 `interrupted_competition` 与竞争
   轨迹编号。链接沿时间向前形成链，并用并查集合并为完整恢复轨迹。
6. **置信度**：`conf = 0.35*(1-mean_app/app_thr) +
   0.25*(1-mean_pos/pos_thr) + 0.25*(1-min(1,总中断帧数/跨度)) +
   0.15*(竞争?0.85:1)`；低于 `review_confidence_threshold` 标记需人工复核，
   复核清单包含遮挡区间、完整阈值比较证据与竞争轨迹编号。

## 输出文件

- `trajectories.json`：`tracks[]` 含 `track_id`、管段、首/末帧、检测数、
  `confidence`、`needs_review`、置信度明细、逐关联指标与 `occlusions[]`
  （起止帧、原因、IoU 证据、容忍比较、重连证据/拒绝尝试/竞争信息）；
  顶层 `reconnection_audit` 给出全部候选边评估、匈牙利指派与接受链接，便于核对
  边界行为；
- `review_list.json`：复核条目（遮挡区间、重连证据、竞争轨迹编号、建议动作）；
- `count_report.json`：按管段汇总的轨迹计数、`defect_count_list`
  （轨迹标识、首现/末现帧、遮挡次数与每次起止）以及 `truth_reconciliation`
  （轨迹与真值映射、`duplicate_counts`、`missing_truth_targets`、遮挡核对、
  管段计数核对与 `counts_consistent`）。

## 错误码（退出码 2）

| 错误码 | 触发条件 |
| --- | --- |
| `E_FRAME_MISSING` | 帧号不连续/重复、`frame_count` 不一致、帧影像文件缺失 |
| `E_FEATURE_DIM_MISMATCH` | 候选特征维度与 `meta.feature_dim` 不一致或彼此不一致 |
| `E_SAMPLE_FORMAT` | 必需文件缺失或 JSON/字段格式非法 |
| `E_SAMPLE_NOT_FOUND` | 样本目录不存在 |
| `E_CONFIG_INVALID` | 配置文件缺失/无法解析/参数非法 |

未预期异常以退出码 1 终止并打印堆栈。

## 验收结果

`python3 verify_acceptance.py` 当前输出 `验收检查：97/97 通过`，覆盖：

- 主样本 7 条轨迹与 7 个内嵌目标按检测真值标签一一对应，两管段计数 3/4 一致，
  4 段闭合遮挡区间与重连帧精确匹配，末段开放遮挡正确收口；
- 精确容忍样本 `5 <= 5` 等式边界重连成功并记录全部比较值；
- 漂移样本外观距离约 0.41（阈值 0.30）被拒绝、候选新建轨迹并触发复核；
- 交叉样本 2×2 代价矩阵中对角代价（约 0.03/0.07）显著小于交叉代价
  （约 0.35/0.38），匈牙利选中对角且映射到正确真值；
- 竞争样本候选代价 A 小于 B，全局分配给 A，B 标记竞争失败并进入复核清单；
- 缺帧与特征维度不一致坏样本分别以退出码 2 加对应业务错误码终止；
- 固定种子重复生成的 JSON 与 PGM 字节级一致；
- 匈牙利算法 5 个单元测试全部通过。

## 复现实验

```bash
python3 generate_samples.py --seed 20261202
python3 -m unittest discover -s tests
python3 verify_acceptance.py
```

所有随机过程均由固定种子派生（`numpy.random.default_rng` 与
`random.Random` 独立使用），重复运行 `data/samples/` 产物字节一致。
