# 本地自适应切片查询引擎

从零实现的本地查询引擎：同一条逻辑作业 SQL 同时编译出“空间范围裁剪优先
（`spatial_first`）”和“版本键聚簇优先（`version_first`）”两个物理候选计划，
分批执行时采集真实扫描行数与空间过滤选择率，按阈值判定是否切换计划，并把切换前
已产出的中间结果块去重复用后接入新计划继续执行。

## 环境准备

`sqlite3` 使用 Python 标准库；仅需安装 NumPy：

```bash
python3 -m pip install -r requirements.txt
```

## 目录结构

- `adaptive_engine/config.py`：固定种子、网格、批大小、切换阈值与代价权重。
- `adaptive_engine/generate.py`：确定性生成 `tiles`、`version_cache` 与作业 SQL，
  并给出每作业静态选择率假定（低估 `under` / 准确 `ok` / 高估 `over`）。
- `adaptive_engine/parser.py`：解析空间范围与版本谓词。
- `adaptive_engine/planner.py`：编译两个物理候选，输出扫描上下界、预计扫描行数、
  预计中间结果规模与代价，并按代价升序排列。
- `adaptive_engine/executor.py`：分批执行、选择率采集、阈值判定、计划切换、
  按 `(version_id, tile_id)` 去重复用，以及中间结果 SQLite 持久化与恢复。
- `adaptive_engine/report.py`：逐行一致性、复用记录、代价对比与原因归类。
- `adaptive_engine/pipeline.py`：基准/自适应编排、阈值增量复用与全量重跑比对。
- `run_demo.py`：本地命令入口。
- `tests/test_engine.py`：验收测试。

## 运行

```bash
# 全流程：生成数据 -> 静态基准 -> 自适应执行 -> 全部报告
python3 run_demo.py

# 指定切换阈值
python3 run_demo.py --threshold 0.2

# 修改阈值后做增量复用，并与相同新阈值下全量重跑逐作业比对
python3 run_demo.py --rerun-threshold 0.6

# 只看单个作业的批次级明细
python3 run_demo.py --job job_01

# 验收测试
python3 -m unittest tests.test_engine -v
```

产物：

- `map_tiles.db`：`tiles`、`version_cache` 与持久化表 `intermediate_blocks`。
- `jobs/sql/*.sql`、`jobs/jobs.json`：作业 SQL 与静态选择率假定。
- `reports/report.txt`、`reports/full_report.json`：逐作业轨迹、复用、一致性、代价。
- `reports/threshold_rerun.json`：阈值增量复用与全量重跑比对。

## 关键设计

- 两个计划按相同的 `tile_id` 批次推进，切换发生在批次边界；新计划从下一批继续，
  不重新扫描已通过的切片区间。
- 选择率观测口径随当前计划独立累计，避免两个驱动表的候选行混加。
- 切换需同时满足：相对偏离超过阈值、且候选计划基于已观测选择率的剩余动态代价更低。
- 低估作业静态首选版本聚簇计划；运行时实际空间选择率显著升高后，空间计划在扫描
  行数与加权代价上更优，触发切换并降低总扫描代价。未取得下降的作业给出原因归类。
- 持久化恢复逐块比对恢复行数与直接计算行数，保证复用结果可重建且完全一致。

## 验收结论

以禁用切换的静态计划（并额外用完整 join SQL）为基准逐行核对，自适应输出在切片标识、
版本号、空间字段与记录顺序上完全一致；选择率被低估样本确认触发“版本聚簇 -> 空间
裁剪”切换，且总扫描行数与总扫描代价下降。
