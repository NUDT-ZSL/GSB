# 昆虫观测多标注一致性审计

本工具面向公众科学观测入库前的离线复核：对同一批野外昆虫照片的多位志愿者框与类别标注做严格校验、类别约束最优匹配、一致性统计、系统性分歧/随机笔误归因、疑难照片排序，并把全部证据写入 SQLite。项目只依赖 Python 3 与 NumPy，不访问网络。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

# 生成固定种子样本、审计、真值验收，并用同一配置立即重跑核对
python -m insect_audit demo --workdir artifacts/demo --seed 20261208 --photos 24
```

演示会生成：

- `artifacts/demo/dataset/`：照片元数据、类别目录、多标注文件、历史记录和 `truth.json`
- `artifacts/demo/report.json`：完整 JSON 报告
- `artifacts/demo/tables/`：一致率、匹配、孤立框、归因簇、疑难照片、人员摘要等 CSV
- `artifacts/demo/audit.db`：SQLite 证据库

单独执行也支持：

```bash
python -m insect_audit generate --out my_dataset --seed 42 --photos 30
python -m insect_audit run --input my_dataset --db artifacts/audit.db \
  --out artifacts/report.json --denominator baseline
python -m insect_audit verify --input my_dataset --truth auto
python -m insect_audit query --db artifacts/audit.db --batch synthetic-insects-42
python -m insect_audit query --db artifacts/audit.db \
  --batch synthetic-insects-42 --photo P003
```

`run` 默认自动查找输入目录中的 `truth.json`。如果真值检查失败，命令返回非零退出码；不校验时传入 `--truth none`。

## 输入格式

输入目录可包含 `class_catalog.json`、`photos.json`、`annotations.json`、`history.json`，也可把这些内容合并到 `dataset.json`。坐标均为照片像素坐标。

`class_catalog.json`：

```json
{
  "batch_id": "batch-2026-06",
  "classes": [
    {"class_id": "taxon-01", "name": "Coleoptera"},
    {"class_id": "taxon-02", "name": "Diptera"}
  ]
}
```

`photos.json`：

```json
{
  "batch_id": "batch-2026-06",
  "photos": [{
    "photo_id": "P001",
    "width": 1200,
    "height": 800,
    "image_path": "images/P001.jpg",
    "captured_at": "2026-06-01T08:00:00+08:00",
    "appearance_probabilities": {
      "Coleoptera": 0.72,
      "Diptera": 0.18,
      "Hemiptera": 0.10
    }
  }]
}
```

外观不确定度优先由 `appearance_probabilities`（上游图像分类器的类别概率）计算归一化熵；也接受直接的 `appearance_uncertainty`（0–1）。两者都没有时按 0 处理，不会凭空猜测图像内容。

`annotations.json`：

```json
{
  "batch_id": "batch-2026-06",
  "annotators": ["vol_a", "vol_b", "vol_c"],
  "records": [{
    "record_id": "R001",
    "photo_id": "P001",
    "annotator_id": "vol_a",
    "boxes": [{
      "box_id": "B001",
      "x1": 100, "y1": 80, "x2": 260, "y2": 240,
      "label": "Coleoptera"
    }]
  }]
}
```

空 `boxes: []` 是有效的“零检测”记录，会计入照片参与者和匹配，从而暴露整框漏标。也支持扁平记录或 `bbox: [x1,y1,x2,y2]`。

`history.json`：

```json
{
  "records": [{
    "annotator_id": "vol_a",
    "reviewed_boxes": 84,
    "matched_boxes": 77,
    "accepted_as_baseline": 15,
    "isolated_boxes": 2
  }]
}
```

### 解析拒绝码

每个非法框单独拒绝，不进入匹配；拒绝项写入 `parse_anomalies` 和 SQLite：

- `E_PHOTO_META`、`E_PHOTO_DUPLICATE`、`E_PHOTO_MISSING`
- `E_ANNOTATOR_MISSING`、`E_BATCH_MISMATCH`
- `E_RECORD_TYPE`、`E_BOX_ID`、`E_BOX_TYPE`
- `E_BOX_COORD`、`E_BOX_OUT_OF_BOUNDS`、`E_BOX_AREA`
- `E_LABEL_UNKNOWN`、`E_HISTORY_RECORD`

报告同时给出成功装载的照片数、标注者数、有效框数和每条拒绝原因。

## 匹配与一致率

1. 每张照片按历史一致率、历史基准采纳次数、历史样本量选择确定性基线；可用 `--baseline-policy` 改为框数量优先或字典序。
2. 基线与其他每位标注者独立做一对一匹配。
3. 只在相同类别内计算 IoU 匹配收益，跨类别框绝不进入同一匹配子矩阵；每个类别内使用匈牙利算法求总 IoU 最大的精确一对一分配。
4. 低于 `--match-iou`（默认 0.10）的候选不视为匹配成功。
5. 输出每对匹配框的 ID、双方类别、IoU，以及双方全部孤立框。

一致率分母由 `--denominator` 明确选择，并写入每个指标行：

- `baseline`：分子为匹配对数，分母为所有比较对中基线框数之和。
- `union`：分子为匹配对数，分母为每个比较对的 `基线框数 + 对方框数 - 匹配对数`。

照片级指标对比较对求和；逐类群指标使用同一分母口径。输出匹配 IoU 的 `p10/p25/p50/p75/p90` 分位数、类别混淆明细，以及按 `(基线类别, 对方类别)` 聚合的混淆对计数。类别混淆对由跨类别且 IoU 达阈值的几何重叠产生，即使该框在同类别匹配中另有对应框也会计入。

## 分歧归因

所有未匹配框先规范化：

- 框宽/高相对图像的比例
- 中心相对图像位置
- 长宽比
- 类别共现/混淆支持度

同一照片内跨两侧、几何对应的未匹配框会形成“分歧签名”。只有签名一致且综合相似度足够高的框才允许进入同一 DBSCAN 簇，避免偶然位置接近的漏标被并入系统簇。

- 覆盖至少 `--cluster-min-photos`（默认 2）张照片的簇：`systematic_caliber_disagreement`，建议专家核对类群边界。
- 未形成跨照片重复模式的簇或单例：`random_typo`，建议补标核验。

每个簇输出成员框坐标、所属标注者、涉及照片、类别集合、配对上下文和归因结论。

## 疑难照片排序

照片标注分歧度由两部分组成：

```text
annotation_disagreement
  = 0.55 * (1 - consistency_rate) + 0.45 * category_entropy

joint_uncertainty_score
  = 0.65 * annotation_disagreement + 0.35 * appearance_uncertainty
```

`category_entropy` 先按空间对应关系分组，再在各组内计算类别熵，因此一张照片中同时出现多种不同昆虫不会被误当作标注冲突。排序并列时按照片编号稳定打破。

建议动作：

- `expert_arbitration`：存在系统性口径簇，或标注分歧与外观不确定度同时越过阈值，或存在多个类别混淆方向且分歧较高。
- `supplemental_labeling`：只有孤立未匹配框、单标注者、漏标或一般一致性缺口。
- `accept`：未触发明显分歧。

每张照片都给出 `trigger_sources`，逐项说明系统簇 ID、混淆类别对、低一致率、类别熵、外观不确定度或单标注者来源。

## 标注者可靠性

摘要合并历史与当前批次：

- 作为基线被选择的照片数、历史基准采纳数、采纳总数
- 基线框被采纳数和当前/历史/合并一致率
- 当前与历史孤立未匹配框贡献
- 关联的系统性口径簇 ID
- 是否 `insufficient_data`（合并评估样本少于 `--training-min-samples`，默认 20）
- 培训提示：低一致率、孤立误标比例异常，或与本人较低一致率相符的系统性口径簇

样本不足者的结论固定标为“暂不足以给出培训结论”，不会被低样本率直接定性。

## SQLite 与可复现性

SQLite 表包括：

- `analysis_runs`：运行摘要、规范快照与结果摘要
- `parse_anomalies`、`box_matches`、`unmatched_boxes`
- `consistency_metrics`、`category_confusions`、`category_confusion_summary`
- `clusters`、`cluster_members`
- `photo_rankings`、`annotator_summary`
- `rerun_checks`

`run_key` 由规范化输入摘要、算法配置和快照版本共同决定。同一配置重跑时，工具不会覆盖第一次写入；它会递归比较每个 JSON 字段，把一致性与差异路径写入 `rerun_checks`。控制台、报告和数据库均会显示是否逐字段完全一致。

常用查询：

```bash
python -m insect_audit query --db artifacts/audit.db
python -m insect_audit query --db artifacts/audit.db --batch synthetic-insects-20261208
python -m insect_audit query --db artifacts/audit.db \
  --batch synthetic-insects-20261208 --photo P003
```

## 合成真值

`generate` 使用固定随机种子生成 `truth.json`，其中包含：

- 每张照片的正确框与正确类别
- 每个标注框到真值框的映射、标签是否正确、注入类型
- 跨多张照片的口径分歧（默认 3 处，同一位置和 `Coleoptera -> Hemiptera` 模式）
- 孤立随机笔误
- 整框漏标的零检测记录
- 单标注者照片
- 非法坐标、未知类别、未知照片和未知标注者
- 期望专家仲裁/补标照片及难度排序关系

`verify` 会逐项核对：解析拒绝、匹配真值与数量、两种分母口径的一致率、系统簇归因、笔误单例、单标注者分支、建议动作和疑难排序。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖类别约束一对一最优匹配、合成真值全链路、解析异常、系统/随机归因、单标注者分支、两种分母口径、人员样本不足提示、SQLite 按照片回查，以及同配置重跑逐字段一致。
