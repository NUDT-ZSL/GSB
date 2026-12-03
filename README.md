# 海洋浮游生物候选筛选算子

本目录提供一套可反复运行的确定性候选筛选流程：固定种子合成多视野、多类别候选框，按类别计算 IoU，先预过滤低分候选，再按置信度排序执行贪心抑制，最后把保留框、预过滤账目、抑制来源和逐类别计数偏差写入 SQLite。

## 环境

```bash
python3 -m pip install -r requirements.txt
```

要求 Python 3.10+ 和 NumPy。SQLite 使用 Python 标准库 `sqlite3`。

## 入口

所有入口均接收 `--seed`、`--iou-threshold`、`--confidence-min`。阈值和置信度下限没有隐式默认值，缺失时返回 `E_CONFIG`。

```bash
# 1. 生成固定样本、候选张量和独立真值保留集合
python3 generate_candidates.py \
  --seed 20261204 --iou-threshold 0.5 --confidence-min 0.3 \
  --views 32 --noise-per-view 3 \
  --output data/candidates.npz

# 2. 向量化算子
python3 run_vectorized.py \
  --seed 20261204 --iou-threshold 0.5 --confidence-min 0.3 \
  --input data/candidates.npz \
  --db data/plankton_nms.sqlite3

# 3. 逐框串行参考实现
python3 run_serial.py \
  --seed 20261204 --iou-threshold 0.5 --confidence-min 0.3 \
  --input data/candidates.npz \
  --db data/plankton_nms.sqlite3

# 4. 两实现逐候选对照、计时、报告和重跑一致性核验
python3 run_comparison.py \
  --seed 20261204 --iou-threshold 0.5 --confidence-min 0.3 \
  --input data/candidates.npz \
  --report reports/consistency.json \
  --csv reports/consistency.csv \
  --db data/plankton_nms.sqlite3

# 5. 按候选编号或类别回查
python3 query_ledger.py --db data/plankton_nms.sqlite3 --candidate-id 123
python3 query_ledger.py --db data/plankton_nms.sqlite3 --category 0
python3 query_ledger.py --db data/plankton_nms.sqlite3 --list-runs
```

省略 `--input` 时，算子入口会用相同参数重新合成固定样本。`run_vectorized.py` 默认同时输出每个类别的稠密 IoU 矩阵 NPZ；可用 `--no-iou-output` 关闭。`run_vectorized.py`、`run_serial.py` 和 `run_comparison.py` 默认写入 `data/plankton_nms.sqlite3`；可用 `--no-db` 关闭。

## 算子契约

- 候选框采用 `[x, y, width, height]`，浮点候选张量保存在 NPZ 中。
- 候选 NPZ 字段为 `candidate_ids`、`boxes`、`scores`、`category_ids`、`view_ids`、`group_ids`，并带 `metadata_json` 真值与参数元数据；生成器同时写出可读的 `.metadata.json` 旁文件。
- 每个类别独立计算 `N x N` IoU 矩阵。宽度或高度非正的框视为无效：矩阵值为 `NaN`，对应 `valid=False`，不会触发除零异常。
- IoU 矩阵 NPZ 使用 `category_<id>_candidate_ids`、`category_<id>_iou`、`category_<id>_valid` 三类字段。
- 预过滤规则为严格 `score < confidence_min`。预过滤候选先于 NMS 删除，因此不会成为抑制来源，也不会出现在抑制账目中。
- 贪心顺序为 `score` 降序；分数完全相等时按原始 `candidate_id` 升序。
- 抑制条件为 `IoU >= iou_threshold`。每个被抑制候选记录第一个触发抑制的、优先级更高且已保留的同类别来源框及 IoU 数值。
- 对零阈值，所有同类别候选均在抑制范围内；合成器真值相应收敛为每类一个最高优先级框。
- 合成真值由种植对象的分组结构独立推导，不调用 NMS。同一参数和种子下候选数组逐元素一致；合成数据覆盖同类别高重叠、跨类别重叠、低分噪声和长尾类别。

## JSON 结果

`run_vectorized.py` 和 `run_serial.py` 的 stdout JSON 包含：

- `prefiltered_ids`、`prefiltered_count`、`remaining_count`
- `retained_ids`、`suppression_ledger`（候选编号、来源编号、类别、IoU）
- `truth_count_by_category` 与 `count_deviations`
- `elapsed_seconds`
- 向量化入口还包含 `iou_matrix_shapes` 和 `iou_invalid_pair_counts`

每类偏差记录 `retained_count`、`truth_count`、有符号 `deviation`、`deviation_source` 和首个偏离候选编号。偏差来源为 `prefilter_misdelete` 或 `iou_boundary_decision`；无偏差时为 `none`。

## 对照报告与重跑

`run_comparison.py` 生成 JSON 和 CSV 逐候选表。每行包含锚点候选编号、两实现结论、来源编号、两实现 IoU 及绝对差值、结论/IoU/整体一致性标记。报告还记录实测耗时和实际加速比 `serial_seconds / vectorized_seconds`，不预设性能目标。

同一 `--report` 路径再次运行时，入口会先读取上一次报告，再按候选编号比较两次运行的结论、来源、IoU、保留集合、预过滤集合和抑制账目，结果写入 `rerun_check`。计时差异不参与重跑一致性判断。

## SQLite 账目

数据库表包括：

- `runs`：运行参数、实现类型和汇总计数
- `candidates`：所有候选框及分数
- `retained_boxes`：保留框
- `suppression_ledger`：`candidate_id -> source_id` 与触发 IoU
- `prefilter_ledger`：低分候选、分数和置信度下限
- `truth_retained`：合成真值保留编号
- `count_deviations`：逐类别保留数、真值数、偏差和来源

一次运行全部写入一个 SQLite 事务，异常时整体回滚。`query_ledger.py` 可按候选编号返回 `retained`、`suppressed` 或 `prefiltered` 结论；被抑制时同时返回来源框坐标和 IoU。可用 `--run-id` 指定历史运行，省略时查询最新一次。

## 配置错误

缺失 `iou_threshold`、非法 `confidence_min`、阈值越界或输入样本配置不一致时返回可读 JSON 和退出码 2，例如：

```json
{
  "code": "E_CONFIG",
  "config_key": "iou_threshold",
  "message": "Required configuration item \"iou_threshold\" is missing."
}
```

配置校验发生在任何 NPZ、报告或 SQLite 写入之前。

## 测试

```bash
python3 -m pytest -q tests/test_acceptance.py
```

测试覆盖确定性生成、零面积无效标记、IoU 向量/标量对照、预过滤边界、同分裁决、真值零偏差、两实现逐候选一致、重跑报告一致、SQLite 回查以及 `E_CONFIG` 不落盘。
