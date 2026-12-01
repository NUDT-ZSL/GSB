# 实验样本交接单并发事务模拟工具（handover_sim）

面向实验室交接台场景的本地工具：读取交接单（样本条码 `barcode`、容器位置
`container`、交接记录 `record` 三张关联表），按声明的加锁顺序生成可重放的
并发事务执行计划，模拟行锁获取/阻塞/拒绝，构建等待图并定位死锁环，按优先级
给出强制回滚方案，对比 RU/RC/RR/SERIALIZABLE 下快照读与当前读的可见性差异，
最后给出规范交接顺序与隔离级别建议。

仅使用 Python 3 标准库（核心为 `json` / `sqlite3` / `threading` / `unittest`，
另用 `argparse`、`heapq`、`pathlib` 等），**无需安装第三方依赖、无需启动外部
数据库**。在 WSL Ubuntu 工作目录下直接运行。

## 快速开始

```bash
# 1) 全部验收测试（28 个用例，含主引擎 vs 独立调度模拟器逐项比对）
python3 -m unittest discover -s tests -v

# 2) 人工反向加锁样本：主引擎与独立重算器比对
python3 -m handover_sim.cli check samples/manifests/ho_reversal_deadlock.json

# 3) 单张交接单模拟，输出完整 JSON 报告并写入 SQLite
python3 -m handover_sim.cli simulate samples/manifests/ho_reversal_deadlock.json \
  --output reports/HO-REV-01.report.json --db reports/handover_runs.db \
  --check-independent

# 4) 整个批次：threading 多线程并发处理 + SQLite + 每份报告 JSON
python3 -m handover_sim.cli batch samples/handover_batch_20261202.json \
  --output-dir reports --db reports/handover_runs.db --workers 3

# 或一键执行以上全部
bash run_checks.sh
```

## 目录结构

```
handover_sim/
  model.py                  # 交接单/配置加载、声明校验与拒绝记录
  lockmgr.py                # 行锁管理器（S/X 兼容矩阵、持锁集、FIFO 等待队列）
  waitgraph.py              # 等待图邻接、简单环枚举、优先级受害者选择
  scheduler.py              # 确定性逻辑时钟事件调度器（主引擎）
  visibility.py             # 版本存储 + 快照读/当前读 + 跳过原因 + 差异清单
  planner.py                # 编排：报告汇总、推荐顺序、规范序重放验证
  storage.py                # sqlite3 持久化 + threading 并发批处理
  independent_recompute.py  # 独立调度模拟器（事件列表线性扫描 + 独立可见性重算）
  cli.py                    # simulate / check / batch 命令
samples/
  isolation_config.json              # 隔离级别语义、表顺序、受害者策略
  handover_batch_20261202.json      # 批次索引（manifest_files）
  manifests/
    ho_reversal_deadlock.json       # 验收核心：T1/T2 反向加锁死锁 + 9 个读
    ho_normal_flow.json              # 常规顺序：单次 10ms 锁等待，无环
    ho_bad_declarations.json         # 自相矛盾顺序 + 不存在行（4 条拒绝）
tests/                               # unittest 验收套件（28 用例）
reports/                             # 运行产物：JSON 报告 + handover_runs.db
run_checks.sh                        # 一键测试/比对/批处理
```

## 交接单 JSON 约定

- 顶层 `manifest_id`、`tables`（必须含 `barcode`/`container`/`record` 三张表，
  每张表 `rows[].row_id` 为行标识，可带 `initial_version` 与初始已提交时刻）。
- `deadlock_detect_at_ms`：死锁扫描的显式逻辑时刻（整数毫秒）；缺省为
  最晚锁请求时刻 + 配置 `deadlock_detect_delay_ms`。
- `transactions[]` 每个事务包含：
  - `txn_id`、`terminal`、`priority`（数值越小优先级越低，死锁时优先回滚）、
    `start_at_ms`（RR 快照边界）、`isolation`（事务默认隔离级别）；
  - `completion: {"status": "committed"|"aborted", "at_ms": 整数}`；
  - `lock_order[]`：**按数组顺序逐行加锁**，条目为
    `{"at_ms", "table", "row", "mode": "S"|"X"}`，序列逻辑时刻必须非递减；
  - `writes[]`：`{"at_ms", "table", "row", "version", "payload"}`，
    版本在事务提交时刻转为 committed，回滚则标记 aborted；
  - `reads[]`：`{"id", "at_ms", "table", "row", "isolation", "intended"}`。
- 批次文件支持内联 `manifests` 或 `manifest_files`（相对批次文件目录解析）；
  CLI 也接受单个交接单文件或目录。

## 模拟语义（主引擎与独立重算器共同遵守的规范）

1. **逻辑时钟**：所有时间均为整数毫秒逻辑时刻，来自交接单声明的事件时间戳。
   事件循环按 `(time_ms, rank, 调度序号)` 确定性排序，同一时刻顺序为
   锁请求(rank 0) → 死锁扫描(rank 1) → 完成(rank 2)。
2. **加锁链**：事务必须前一把锁授予后才发出下一把；若放行发生在更晚时刻，
   下一步实际发出时刻为 `max(声明 at_ms, 当前时刻)`。
3. **锁判定**：S 与 S 兼容；X 与任何锁冲突；同事务同行为可重入，S→X 为升级。
   冲突请求进入 FIFO 队列并产出 `BLOCKED`（含 `opponent_txn`）；
   死锁受害者的排队请求产出 `REJECTED`（含冲突对手）；授予产出 `GRANTED`。
4. **等待图与时长**：阻塞时为每个冲突持锁者建立等待边
   `waiter -> blocker @ 资源`，记录 `since_ms`；边关闭时
   `wait_ms = until_ms - since_ms`。时间戳相同则等待为 `0`，不臆造等待。
5. **死锁与回滚**：扫描时枚举全部简单有向环（环上事务、边资源）；
   每个环按 `priority` 数值最小、同优先级 `txn_id` 字典序最小选一个受害者，
   在扫描时刻执行回滚：拒绝其排队锁请求、移除其等待队列项、释放全部持锁、
   撤销其写入，并按 FIFO 放行被阻塞等待者。回滚集合严格等于所选受害者，
   必然是环上事务子集；环外事务不受影响。
6. **可见性**：每个读操作同时计算快照读与当前读。
   - RU：快照边界=读时刻且允许脏读（可见读前已写入的版本，含未提交）；
   - RC：快照边界=每条读的 `at_ms`（语句级快照）；
   - RR/SERIALIZABLE：快照边界=事务 `start_at_ms`（事务级快照）；
   - 当前读：读时刻前已提交的最新版本 + 本事务自己的写（读己之写）。
   扫描新版本→旧版本，首个通过判定的为可见版本；被拒版本记录原因：
   `WRITTEN_AFTER_READ` / `WRITER_ABORTED` / `UNCOMMITTED_AT_READ` /
   `COMMIT_AFTER_SNAPSHOT`。差异类型：`NO_DIFF`、`SNAPSHOT_OLDER_COMMITTED`、
   `SNAPSHOT_DIRTY_UNCOMMITTED`、`SNAPSHOT_EMPTY`、`CURRENT_EMPTY`。
7. **推荐与验证**：规范顺序为 `table_order`（barcode→container→record）
   再按 `row_id` 字典序升序。工具对每张单生成逐事务推荐顺序、环上反转修复
   明细，并把规范序副本重新送入调度器，确认 `cycle_free_verified=true`。

## 样本预期结论（可对照 `reports/*.report.json`）

| 交接单 | 关键结果 |
| --- | --- |
| `HO-REV-01` | t=0 T1 持 `barcode:BC-A1001`、T2 持 `container:CT-B2002`；t=10 互相阻塞，边 `T1→T2@CT-B2002` 与 `T2→T1@BC-A1001` 各等待 10ms；t=20 检出环 C1={T1,T2}，资源为两行；按优先级回滚 T1(priority=3)，T2 获锁并于 t=30 提交。9 个读中 4 项快照/当前读差异：RU 脏读 HR v3、RR1 见 HR v1 而当前读 v2、RR3 见 v2 而当前读 v3、CT-RR 见容器 v1 而当前读 v2；T1 回滚的条码 v2 对 RC 读者显示 `WRITER_ABORTED`。规范序重放无环，T2 改为先锁 barcode 后，两事务均提交。 |
| `HO-OK-02` | `T12→T11@container:CT-C3003` 等待 10ms（10→20）后放行，无死锁；RR 读者 N3 在 t=45 快照仍见 HR v1、当前读见 v2。 |
| `HO-BAD-03` | 4 条拒绝：T22 `ORDER_TIMESTAMP_REVERSAL` + `COMPLETION_BEFORE_OP`；T23 `UNKNOWN_ROW(BC-GHOST)` + `UNKNOWN_TABLE(widget)`。T22/T23 排除模拟，T21/T24 正常回放：T21 等待声明中止的 T24 释放 `record:HR-G3` 共 7ms（5→12），T21 于 t=15 提交。 |

## 验收对照

- 需求 1（计划可重放）：`report.execution_plan.transaction_plans` 与
  `trace_events` 给出每事务声明步骤、实际判定时刻与完成结局。
- 需求 2（锁模拟三判定+对手）：`report.lock_verdicts`。
- 需求 3（等待方向与整数毫秒）：`report.wait_graph.edges`；
  `tests/test_deadlock_reversal.py` 中的零时刻不臆造等待用例。
- 需求 4（环/资源/优先级回滚/环外不误入）：`report.deadlock` 与
  `test_priority_based_rollback_set_is_exactly_cycle_members`。
- 需求 5（隔离级别快照/当前读+跳过原因+差异清单）：`report.read_observations`、
  `report.visibility_differences` 与 `tests/test_visibility.py`。
- 需求 6（按隔离级别的顺序与风险建议+规范序消环验证）：
  `report.recommendations` 与 `tests/test_recommendation.py`。
- 需求 7（人工反转样本+独立重算一致）：
  `handover_sim/independent_recompute.py` 与
  `tests/test_acceptance_crosscheck.py`；CLI `check` 退出码 0 即一致。
- 需求 8（拒绝记录可定位且不中止其余事务）：`report.validation.rejections`
  与 `tests/test_validation.py`。
- 持久化与并发：`reports/handover_runs.db` 含 `runs`、`lock_events`、
  `wait_edges`、`deadlock_cycles`、`read_observations`、`declaration_rejections`
  六张表；`tests/test_storage_threading_cli.py` 覆盖线程批处理、SQLite 与 CLI。

## 扩展新交接单

复制 `samples/manifests/*.json` 按上述 schema 填写即可；命令行直接传入文件或
目录。若要调整隔离级别语义或规范表序，编辑 `samples/isolation_config.json`
（`--config` 可指定其他配置）。新增样本后可在 `tests/` 中按现有模式补充断言，
并运行 `bash run_checks.sh` 全量回归。
