# GSB 地面保障时钟归一与跨班组因果判定内核

纯 Python 3 标准库实现（`json` / `argparse` / `hashlib` / `random` 等），无第三方依赖。
固定种子样本生成器内置在包内（`gsb/generator.py`，种子 `20261202`），运行后产出
三类来源文件、目录声明与**内嵌时钟偏差/因果真值**（`data/truth.json`）。

## 一键运行

```bash
bash run_pipeline.sh
```

该脚本依次执行：生成样本 → 整批重跑（`data/batch_001` + `data/batch_002`）→
分两步增量摄入（先 `batch_001` 再追加 `batch_002`，复用 `artifacts/pipeline/state_inc`）
→ `gsb compare` 逐项比对 → `python3 tests/verify.py` 真值验收。

也可分步执行：

```bash
python3 -m gsb.cli generate --root .
python3 -m gsb.cli run --data data --state artifacts/state_full --out artifacts/out_full
python3 -m gsb.cli run --batch data/batch_001 --state artifacts/state_inc --out artifacts/out_inc
python3 -m gsb.cli run --batch data/batch_002 --state artifacts/state_inc --out artifacts/out_inc
python3 -m gsb.cli compare artifacts/out_full artifacts/out_inc
python3 -m gsb.cli verify --root .
```

`python3 tests/verify.py` 会自行在 `artifacts/verify_runs/` 下重跑全量/增量/幂等重跑并执行 37 项断言，
写出 `artifacts/verify_runs/verify_report.json`，全部通过时退出码 0。

## 目录结构

- `gsb/catalog.py` — 事件码目录、事件/对象别名表、生命周期与跨班组 SOP 约束、来源登记、稳健估计参数。
- `gsb/generator.py` — 固定种子生成器：班次锚点、10 个航班场景、重复/拆分登记、异常注入、真值预言机。
- `gsb/parse.py` — 三类 JSONL 来源解析；坏行/未知码/缺主体/别名失败均保留占位并登记类别与 `文件:行号`。
- `gsb/anchors.py` — 同班同锚点配对、中位数 + MAD 离群剔除、每来源偏差/参与锚点数/剔除清单；锚点 < 3 标记 `UNCALIBRATED`。
- `gsb/normalize.py` — `normalized_ms = raw_ms - offset_ms` 整数毫秒归一、前后对照、同源顺序不变量、按来源分文件。
- `gsb/graph.py` — 按 `(航班, 规范对象, 相位)` 归并里程碑（重复取代表、拆分按相位聚合），建生命周期/SOP/航班级声明边，Tarjan 环检测，环外诱导子图传递闭包。
- `gsb/judge.py` — `TIME_INVERSION` / `PARTIAL_ORDER_CONFLICT` / `EVIDENCE_GAP` 判定与证据链组装。
- `gsb/resolve.py` — 单来源偏差重估搜索（候选限定在锚点证据区间内，调整后全图重判且不引入新冲突）；不可消解项生成候选解释与所需额外证据。
- `gsb/pipeline.py` — 归一→建图→判定的共用分析流水线。
- `gsb/engine.py` — 整批/增量编排、`state.json` 持久化、按锚点指纹复用已标定偏差、全部产物落盘。
- `gsb/compare.py` — 输出目录逐文件/逐字段比对（含首个差异定位）。
- `gsb/verify.py` / `tests/verify.py` — 内嵌真值验收（37 项）。

## 输入数据（`data/`）

每个批次目录含三类 JSONL：

- `task_records.jsonl`：保障任务记录（加油/配餐/牵引/保洁班组终端、调度基准），字段含
  `record_id, source_id, shift_id, flight_no, stand_id, work_object, event_code, event_time_ms, anchor_id, declarations`。
- `vehicle_tracks.jsonl`：车辆轨迹片段（加油车/配餐车/牵引车车载终端），额外含
  `vehicle_id, vehicle_role, points[{t_ms,x,y}]` 与 `VEHICLE_ENTER/VEHICLE_EXIT/SHIFT_SYNC` 事件。
- `stand_events.jsonl`：机位状态事件（传感器终端），含 `STAND_ON_BLOCK/STAND_OFF_BLOCK/SHIFT_SYNC`。

`catalog.json` 声明规范事件码、别名命名空间（含中文别名）、对象别名、7 条跨班组 SOP 约束
（如 `CATER.REMOVE -> TOW.START`）与 5 条对象内生命周期约束；批次记录中的
`CONSTRAINT_DECL` 可携带航班级临时约束（F9 用于注入成环声明）。

## 输出产物（每个 `--out` 目录）

- `bias_records.json` — 每来源偏差估计值、状态、参与/总锚点数、被剔除离群锚点、证据区间、重估记录。
- `normalized_events.jsonl` 与 `normalized_by_source/<source>.jsonl` — 归一前后时刻对照（含 `raw/offset/normalized` 与状态）。
- `normalization_table.json` — 精简前后对照表。
- `anomalies.json` — 全部解析异常（类别、`source_file`、`line`、记录 id、原文摘录）与分类计数。
- `graph.json` — 逻辑节点、归并里程碑（含全部成员证据）、约束边、环/SCC。
- `causal_order.json` — 推断因果先后对（无环=全传递闭包 314 对；有环=仅环外 17 对），含路径与约束证据。
- `conflicts.json` — 完整冲突清单（初始判定 + 最终处置 `MANUAL_REVIEW/RESOLVED_BY_REESTIMATE` + 证据链）。
- `manual_review.json` — 待人工确认项，每条含候选解释与各候选所需额外证据。
- `resolved_conflicts.json` — 经单来源重估消解的冲突与偏差调整记录。
- `reestimate_report.json` — 每条冲突是否可由单来源重估消解、尝试过的来源/候选数/结论。
- `source_order_checks.json`、`run_summary.json`、`../state/state.json`（增量状态）。

## 样本场景与验收对照

| 航班 | 场景 | 内核结论 |
| --- | --- | --- |
| CA1001 | 全班组正常序列；跨来源重复登记、中文别名、未知码/别名失败/坏行注入；原始跨源时刻倒挂被偏差归一修复 | 因果对与真值一致，无冲突 |
| CA1002 | 两台加油车拆分登记经对象别名归并为同一 `FUEL.END`；缺主体记录占位 | 归并正确，无冲突 |
| CA1003 | 加油完成时刻被误录为早于开始（同源） | `TIME_INVERSION(LIFECYCLE)`，同源恒定偏移不可消解 → 人工 |
| CA1004 | 配餐撤车来自仅 2 个锚点的 `TERM_CATER_W`（< 下限 3） | 来源 `UNCALIBRATED`，两条边 `EVIDENCE_GAP` → 人工（需补锚点） |
| CA1005/CA1006/CA9004 | 轨迹片段为主证据 / 中文别名 / 车载终端登记的正常航班 | 因果对与真值一致 |
| CA9001 | 新终端 `TERM_TOW_G` 3 个带散布锚点，边界真实裕量 30ms；稳健中位数 -7950 导致 20ms 倒挂 | 重估在锚点区间内选 -7970（边变为并列）后重判一致 → `RESOLVED_BY_REESTIMATE` |
| CA9002 | 配餐撤车与牵引开始归一后仍倒挂 40s，两来源锚点区间均为单点 | 单来源调整无法消解 → 人工（录入错误/时钟跳变/真实违规候选） |
| CA9003 | 航班级声明 `FUEL.END↔CATER.REMOVE` 成环，环上时刻并列 | `PARTIAL_ORDER_CONFLICT` → 人工；因果列表剔除环内对、保留 CLEAN 分支环外链 |

真值核对结果（`tests/verify.py`，37 项全过）：8 个锚点充分来源偏差与内嵌真值**整数毫秒完全一致**；
3 个确定性尖峰锚点被 MAD 剔除；116 条事件归一时刻落在注入噪声容差内；314 对因果关系与
`truth.expected_causal_pairs` 集合**逐项相等**；5 个标签冲突场景的类别与处置全部匹配；
整批与增量 23 个输出文件逐字节规范比对一致，重复增量运行幂等。

## 一致性与确定性设计

- 全部输出经 `sort_keys=True` 的规范 JSON / 确定性行序写出，不含墙钟时间或随机量；生成器重复运行逐字节一致。
- 增量状态按 `record_id` 去重（含 `batch_002` 对 `T-CA1001-SOB` 的重投），按来源锚点指纹缓存偏差；
  整批与增量共用同一 `analyze`/`resolve` 纯函数，故 `causal_order.json` 与 `conflicts.json` 逐项一致。
- 冲突重估只接受“锚点证据区间内、调整后不产生新冲突”的单来源偏移；环与未标定来源不参与偏差搜索，
  确保可消解项被修复、不可消解项才升级人工。
