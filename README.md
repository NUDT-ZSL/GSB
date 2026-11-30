# TrackLab 影视多镜轨迹复核台

TrackLab 是一个无 GPU、无外部数据集依赖的本地工作台，用于从按镜头分组的检测候选、外观特征和镜头边界中恢复：

- 镜头内目标连续轨迹；
- 同一主体跨剪辑镜头的关联；
- 每条轨迹和关联的置信度、外观/运动/时间证据；
- 低置信度与长遮挡片段的人工复核记录；
- 边界或外观库变化后的受控增量重算范围。

样本由固定种子程序生成，包含交叉时外观退化、漏检、长遮挡、跨镜光照/角度漂移和高度相似干扰主体。

## 快速开始

环境要求：Linux / WSL Ubuntu、Python 3.10+、NumPy。

```bash
python3 -m pip install -r requirements.txt

# 生成样本、执行分析并输出验收报告
python3 run.py demo --regenerate

# 启动交互式工作台
python3 run.py serve
```

浏览器打开 `http://127.0.0.1:8765/`。服务只监听本机地址，不需要 GPU、数据库或网络资源。

常用命令：

```bash
# 单独生成固定种子样本
python3 run.py generate --out data --seed 20260701

# 全量/增量分析
python3 run.py analyze --data data --state runtime/state.json
python3 run.py analyze --full

# 分析并执行自动验收
python3 run.py evaluate --data data --out artifacts/acceptance.json

# 自动化测试
python3 -m unittest discover -s tests -v
```

## 已实现能力

1. **候选构建与初始相似度**
   读取 `library.json`、`boundaries.json` 和按镜头拆分的帧文件；为每个候选计算与特征库全部主体的余弦相似度，输出 Top-3 主体和带 `initial_similarity` 的候选清单。
2. **镜头内二分关联**
   每帧构建“活跃轨迹 × 当前候选”的代价矩阵：
   `cost = appearance_weight × 外观距离 + motion_weight × 运动残差`。
   使用 NumPy 匈牙利算法做全局最小代价匹配；默认外观/运动权重为 `0.56 / 0.44`，可通过 CLI 或 JSON 配置。
3. **轨迹生命周期**
   轨迹连续空帧超过 `max_missing_frames` 后终止并标记 `LONG_OCCLUSION`。新候选优先与近期终止轨迹按外观、预测位置和唯一性余量重连；严格的门限避免把相似干扰主体合并。
4. **跨镜关联**
   根据镜头顺序和时间间隔划分候选范围，综合轨迹均值外观相似度、主体标签一致性和时间衰减分做跨镜匹配。相似度处于边界区间时保留至少两条目标轨迹候选及各自相似度、时间差。
5. **置信度与证据**
   镜头内轨迹置信度综合外观一致性、运动连续性、遮挡比例和匹配竞争余量。跨镜关联置信度综合外观、标签、时间、候选余量及两端轨迹置信度。每条结果均带证据摘要；低置信和边界关联自动进入待复核。
6. **人工复核**
   页面支持对关联执行确认、拒绝和改绑，并可记录备注。决策写入 `runtime/state.json`，后续增量或全量重算均按时间顺序重放，人工决策优先于自动结果。
7. **增量重算**
   对每个镜头保存数据指纹，并保存特征库、边界清单和配置快照。仅当镜头内容、相关边界、受影响主体或配置变化时重算对应镜头；跨镜只重算涉及受影响镜头的镜头对，并输出范围与变更摘要。
8. **容错与跳过**
   坏字段、特征维度不一致和边界冲突不会中断整体任务。每个坏镜头输出结构化错误码、原因和跳过状态，其余镜头继续处理。

## 合成样本

默认样本包含三个有效镜头：

- `SUBJ_A` 是跨三个镜头出现的主对象；
- `SUBJ_B` 与 `SUBJ_A` 的外观高度相似，用于制造交叉和跨镜歧义；
- `SUBJ_C` 是普通干扰对象；
- `SUBJ_E` 仅在第三个镜头出现，用于演示特征库局部变更的增量范围；
- `SUBJ_D` 只存在于特征库或坏样本中。

画面场景以 JSON 帧序列保存，工作台根据帧尺寸、检测框和外观特征重绘可交互轨迹画布。每个目标包含随机化漏检帧，`SUBJ_A` 在第二镜还有跨越最大空帧限制的长遮挡，用于验证终止、重连和待复核标记。

样本目录结构：

```text
data/
├── manifest.json
├── library.json
├── boundaries.json
└── shots/
    ├── shot_01.json
    ├── shot_02.json
    └── shot_03.json
```

候选检测的关键字段：

```json
{
  "candidate_id": "S01-F000-C00",
  "bbox": [x, y, width, height],
  "score": 0.93,
  "feature": [0.12, -0.03, "..."],
  "_gt_subject": "SUBJ_A",
  "_gt_target": "A"
}
```

`_gt_*` 字段仅供样本验收评分使用，关联算法和 Web 输出不读取这些字段。

## 错误码

错误报告写入分析结果和“数据质量”页签，结构统一为：

```json
{
  "code": "E_FEATURE_DIM_MISMATCH",
  "shot_id": "S05",
  "reason": "候选 ... 特征维度 8，特征库要求 16",
  "message": "检测外观特征维度与外观特征库不一致，镜头已跳过",
  "severity": "error",
  "skipped": true,
  "details": ["frame=S05-F006"]
}
```

| 错误码 | 含义 |
| --- | --- |
| `E_DET_MISSING_FIELD` | 检测候选缺少 `candidate_id`、`bbox`、`score`、`feature` 或字段格式非法 |
| `E_FEATURE_DIM_MISMATCH` | 候选特征维度与特征库声明维度不一致，或含 NaN/Inf |
| `E_BOUNDARY_FRAME_CONFLICT` | 镜头边界清单与帧文件归属、帧数、全局帧号矛盾 |
| `E_FRAME_MISSING_FIELD` | 帧记录缺少必要元数据 |
| `E_SHOT_FILE_MISSING` | 边界清单中的镜头找不到对应文件 |
| `E_SHOT_JSON_INVALID` | 镜头 JSON 无法读取或解析 |
| `E_DET_DUPLICATE_ID` | 同一镜头内候选 ID 重复 |
| `E_LIBRARY_INVALID` | 特征库主体或维度声明非法 |

生成一个同时含三类坏样本的数据集：

```bash
python3 run.py generate --out data_invalid --seed 20260701 --with-invalid-shots
python3 run.py analyze \
  --data data_invalid \
  --state runtime/invalid_state.json \
  --out artifacts/analysis_invalid.json
```

预期有效镜头仍为 `S01`–`S03`，同时报告：

- `S04 / E_DET_MISSING_FIELD`
- `S05 / E_FEATURE_DIM_MISMATCH`
- `S06 / E_BOUNDARY_FRAME_CONFLICT`

## 增量重算演示

工作台运行期间可直接修改磁盘上的样本，然后点击“增量重算”：

```bash
# 只改变 S02 的镜头时间，S01/S03 轨迹应原样保留
python3 run.py mutate --data data --kind boundary --shot S02 --shift 0.5

# 只改变仅出现在 S03 的 SUBJ_E 外观，S01/S02 轨迹应原样保留
python3 run.py mutate --data data --kind library --subject SUBJ_E --drift 0.15
```

页面“增量报告”会列出：

- `affected_shots` / `preserved_shots`；
- 重算的跨镜镜头对；
- 保持原结果的跨镜关联数量；
- 变化的主体、边界镜头；
- 轨迹和关联数量变化；
- 本次跳过镜头及错误码。

边界变更示例中，若只修改 `S02` 的时间，通常得到：

```text
重算镜头: S02
沿用镜头: S01, S03
重算跨镜范围: S01→S02, S02→S03
沿用跨镜关联: S01→S03 的三条关联
```

## 人工复核规则

- `confirm`：确认自动关联，清除该条的待复核状态，但保留置信度和证据。
- `reject`：保留自动证据并将关联状态改为 `rejected`，不计入有效关联输出。
- `rebind`：在同一目标镜头内改绑到另一条轨迹；原目标关联标为 `superseded`，人工目标标为 `confirmed`。
- 每个动作写入决策 ID、时间戳、操作者、源轨迹、原/新目标轨迹和备注。
- 状态文件中的 `human_decisions` 独立于增量缓存，清空缓存或全量重算不会删除人工决策。

## 配置

默认配置位于 `tracklab/config.py`。也可通过 JSON 覆盖：

```bash
python3 run.py analyze --config-json my_config.json
python3 run.py analyze --appearance-weight 0.62 --motion-weight 0.38
```

常用参数：

| 参数 | 默认值 | 作用 |
| --- | ---: | --- |
| `appearance_weight` | 0.56 | 镜头内外观距离权重 |
| `motion_weight` | 0.44 | 镜头内运动预测残差权重 |
| `max_match_cost` | 0.50 | 单次关联最大代价 |
| `max_missing_frames` | 4 | 超过该空帧数终止轨迹 |
| `reconnect_window_frames` | 20 | 终止轨迹可重连窗口 |
| `reconnect_position_max` | 0.05 | 重连位置残差上限（归一化场景尺寸） |
| `cross_max_time_gap` | 8.0 | 跨镜最大时间间隔 |
| `cross_review_threshold` | 0.82 | 跨镜低置信复核阈值 |
| `ambiguity_margin` | 0.075 | 外观候选余量低于该值视为歧义 |

## 本地 API

工作台使用 Python 标准库 HTTP 服务，不依赖 Web 框架：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/bootstrap` | 完整分析结果、候选、轨迹、关联、错误和决策日志 |
| `POST` | `/api/review` | 提交 `confirm` / `reject` / `rebind` 决策 |
| `POST` | `/api/recompute` | 执行增量重算；可传 `{"full": true}` |
| `GET` | `/api/export` | 下载当前分析 JSON |
| `GET` | `/api/health` | 服务状态 |

复核请求示例：

```bash
curl -X POST http://127.0.0.1:8765/api/review \
  -H 'Content-Type: application/json' \
  -d '{
    "action": "confirm",
    "source_track_id": "T-S01-0001",
    "target_track_id": "T-S02-0002",
    "note": "人工确认"
  }'
```

## 项目结构

```text
run.py                      命令行入口
tracklab/synthetic.py       固定种子样本与增量演示变更
tracklab/dataset.py         读取、校验和候选初始相似度
tracklab/tracking.py        镜头内轨迹生命周期与二分匹配
tracklab/cross.py           跨镜匹配、边界候选与置信度
tracklab/analyzer.py        增量缓存、决策重放和结果组装
tracklab/evaluation.py      基于合成真值的验收核验
tracklab/server.py          本地 HTTP API
tracklab/static/            交互式 Web 工作台
tests/test_tracklab.py      自动验收与回归测试
artifacts/analysis.json     当前分析结果
artifacts/acceptance.json   自动验收报告
```

## 验收结果

`python3 run.py demo --regenerate` 会写入 `artifacts/acceptance.json`。默认样本的目标指标：

- 镜头内候选关联准确率：100%；
- 跨镜关联 precision / recall：100% / 100%；
- 低置信度关联：全部标记待复核；
- 边界相似度关联：均提供至少两条候选及相似度和时间差；
- 长遮挡重连轨迹：保留终止/重连证据并标记复核；
- 人工改绑：增量重算、边界变化和清缓存全量重算后均保留。

`acceptance.json` 的 `manual_review_rebind` 字段会记录一次隔离环境中的真实改绑、
增量重算、边界变更和全量清缓存检查结果。

这些指标只用于验证内置合成样本，不代表任意真实影视素材上的绝对精度。
