# 集装箱码头闸口换班放行 · 嵌套保存点裁决内核（`gatekernel`）

换班窗口集中放行外拖车预约时，调度事务按“整批外层保存点 → 各班组内层保存点”嵌套组织。某班组证件校验失败，内核把**该班组**已写入的预约行与占用的闸口资源锁精确撤销，保留其他班组与外层事务的数据/锁；随后依据剩余数据、仍持有的锁和未执行区间裁决“继续提交”或“整体回滚”，并输出保存点栈、行版本、锁清单、三类会话视图差集与裁决依据，供运维逐项核对。

本项目**只依赖 Python 3 标准库（`sqlite3` / `json` / `unittest` / `argparse` / `subprocess`）**，无需安装第三方包；在 WSL Ubuntu（实测 Python 3.14 + SQLite 3.46，兼容 Python 3.10+）下可反复本机运行，结果确定性可复现。

## 30 秒快速开始

```bash
bash setup_env.sh          # 检查 Python/sqlite3 并编译全部模块
bash run_demo.sh           # 跑完全部样例 + 独立参考核对 + 双跑一致性 + 21 项单元测试

# 只跑主样例（三班组、两次回滚、裁决提交）
python3 run.py run --case samples/gate_shift_case.json --outdir output/demo

# 单元测试
python3 -m unittest discover -s tests -v
```

`run_demo.sh` 结束时应打印 `ALL DEMO CHECKS PASSED`；主样例 `verification.json` 为 `PASS 22/22`，冲突样例 `PASS 14/14`，漂移变体 `PASS 22/22`，21 个测试全部 `OK`。

## 目录结构

```text
run.py                     # 统一命令行入口（run/parse/drift/verify/compare/inspect）
setup_env.sh               # WSL Python3 环境自检
run_demo.sh                # 一键复跑全部场景与测试
gatekernel/
  errors.py                # 业务码（E_SAVEPOINT / E_SCRIPT / E_LOCK_CONFLICT ...）
  case.py                  # case 清单加载（引用脚本/表定义/注入/并发配置）
  script.py                # 脚本解析、保存点栈规划、E_SAVEPOINT 校验、脚本漂移对比
  canonical.py             # 确定性 JSON、指纹、SQLite 表/视图快照
  locks.py                 # 内存闸口资源锁：保存点归属、冲突、子树释放、FIFO 排队
  views.py                 # 闸口/堆场/拖车三视图快照与回滚前后差集
  engine.py                # 裁决内核：执行、前镜像日志、逆序撤销、基线核对、裁决、记录
  verify.py                # 两次重复运行确定性检查 + 调用独立参考并逐项比对
  report.py                # 中文 Markdown 运行报告与产物落盘
  cli.py / __main__.py     # CLI（也可 python3 -m gatekernel ...）
tools/
  reference_exec.py        # 独立参考执行器（不 import gatekernel；用 SQLite 原生 SAVEPOINT）
samples/
  schema.sql               # 表定义 + v_gate_view / v_yard_view / v_truck_view
  seed.sql                 # 拖车档案与三班组历史预约种子
  gate_release_script.json # 主事务脚本（39 条语句，5 个保存点，2 个失败注入标注）
  failure_injections.json # 主样例失败注入配置（FAIL-B-CERT / FAIL-C-CERT）
  concurrent_locks.json    # 其他会话并发锁请求/释放
  gate_shift_case.json     # 主样例清单（组装上述输入）
  gate_conflict_script.json / failure_injections_conflict.json /
  concurrent_locks_conflict.json / gate_conflict_case.json   # 锁冲突→整体回滚场景
  gate_bad_rollback_script.json / gate_bad_rollback_case.json  # 回滚目标不存在 → E_SAVEPOINT
  gate_bad_nesting_script.json  / gate_bad_nesting_case.json   # 活动保存点重名/非法嵌套
  gate_shift_modified_case.json
  modified/gate_release_script_shifted.json                  # 保存点归属被修改的漂移脚本
tests/test_kernel.py       # 21 个验收测试（覆盖 8 项业务要求）
output/                    # 可写输出目录：轨迹/视图/锁/版本/报告/数据库（运行后生成）
```

## 输入文件约定（运行入口的输入）

每个场景由一个 case 清单 JSON 组装三类必需样例文件（也支持内嵌）：

| 清单字段 | 指向 | 说明 |
| --- | --- | --- |
| `schema_file` | `samples/schema.sql` | 表定义与三个会话视图（sqlite3 直接执行） |
| `seed_file` | `samples/seed.sql` | 种子数据（可空） |
| `script_file` | 事务脚本 JSON | 有序 `steps`，每条有稳定 `id`，偏移 `offset` 按 1 开始的序号自动分配 |
| `injections_file` | 失败注入配置 JSON | `failure_injections[]`，按 `step_id` + `timing(before/after)` 命中 |
| `concurrent_file` | 并发锁配置 JSON | `concurrent_actions[]`，按 `after_step` 在步骤边界驱动外部会话 |
| `drift_baseline_file` | 基准脚本 | 运行变体时自动计算归属漂移并在轨迹中标区间 |

事务脚本支持的操作：

| `op` | 关键字段 | 语义 |
| --- | --- | --- |
| `savepoint` | `name`、`kind=outer/team/checkpoint`、`team`、可选 `parent` | 压入保存点栈；记录父保存点、班组、区间与创建时全表基线镜像 |
| `release` | `name` | 释放保存点（连同其上方后代）；**不释放事务级锁** |
| `rollback_to` | `name` | 脚本内显式回滚语句；目标不在活动栈即 `E_SAVEPOINT` 拒收且栈不变 |
| `insert` | `table`、`values` | 执行 INSERT；内核自动补 `last_sp=当前栈顶保存点`、缺省 `row_version=1`，并记录后镜像 |
| `update` | `table`、`where`、`set`、`increment` | 执行 UPDATE；逐行记录前镜像、版本链；自动维护 `last_sp` |
| `cert_check` | `check_id`、`appointment_id`、`cert_doc_no`、`failure_point` | 证件校验（样例中均由 `before` 注入点接管） |
| `acquire_lock` | `lock_id`、`resource`、`mode=X/S` | 内存闸口资源加锁，归属当前保存点 |
| `release_lock` | `lock_id` | 显式释放事务锁 |
| `commit` / `rollback` | — | 事务终态 |

失败注入项字段：`id`、`step_id`、`timing`、`error_code`、`reason_code`、`message`、`target_savepoint`、`recover`、`recovery`。

## 命令一览

```bash
# 运行场景：产出全套 JSON + Markdown 报告 + SQLite 库，并自动做双跑确定性与独立参考核对
python3 run.py run --case samples/gate_shift_case.json --outdir output/demo [--no-determinism] [--no-verify]

# 仅解析脚本，输出保存点栈结构（树/父/班组/区间/失败标注）
python3 run.py parse --script samples/gate_release_script.json --outdir output/parse

# 脚本修改漂移：对比保存点归属，输出受影响语句区间标记
python3 run.py drift --base samples/gate_release_script.json \
  --modified samples/modified/gate_release_script_shifted.json --outdir output/drift

# 对已有 run_record 重跑独立参考核对
python3 run.py verify --case samples/gate_shift_case.json --outdir output/demo

# 比较两次运行（目录或 run_record.json）的结果指纹
python3 run.py compare --a output/demo --b output/demo_repeat

# 摘要查看某次运行
python3 run.py inspect --record output/demo/run_record.json

# 独立参考执行器（也被 verify 以子进程方式调用）
python3 tools/reference_exec.py --case samples/gate_shift_case.json \
  --out output/reference_main/reference_result.json
```

非法 case（如 `samples/gate_bad_rollback_case.json`）`run` 以退出码 `2` 结束并写出 `rejection.json` / `rejection.md`，业务码固定为 `E_SAVEPOINT`。

## 输出产物（`output/<场景>/`）

| 文件 | 内容 |
| --- | --- |
| `run_record.json` | 完整运行记录（栈、步骤轨迹、失败、回滚、裁决、锁、视图、行版本、指纹） |
| `savepoint_stack.json` | 保存点栈结构：实例/名称/类型/班组/父保存点/后代/语句区间/状态/嵌套树/失败标注 |
| `execution_trace.json` | 语句级轨迹：每步偏移、状态、执行时保存点、锁事件、错误、漂移标记、重大事件、失败记录 |
| `session_views.json` | 回滚前后 `v_gate_view`/`v_yard_view`/`v_truck_view` 全量快照与差集（消失/恢复/不变）及最终三视图 |
| `lock_ledger.json` | 全部锁记录（锁标识/资源键/模式/持有保存点/班组/处置）、外部会话持有与排队、完整锁事件 |
| `row_versions.json` | 最终全表行集合（含 `row_version`、`last_sp`）与逐变更版本日志 |
| `adjudication.json` | 每步回滚后的裁决结论、策略与逐条决定性证据；最终 outcome |
| `determinism.json` | 两次独立运行的行版本集合、锁释放清单、裁决与指纹对照（`identical`） |
| `verification.json` | 与独立参考执行逐项核对的检查清单（PASS/FAIL 与期望值/实际值） |
| `script_drift.json` | 漂移场景的受影响区间与轨迹标记 |
| `run_report.md` | 面向运维的中文可读报告（上述全部关键结论与表格） |
| `gate_kernel.db` / `reference.db` | 内核提交态 / 参考执行的 SQLite 数据库，可用 `sqlite3` 自行查看 |
| `rejection.json` / `rejection.md` | E_SAVEPOINT 拒收详情（仅非法场景） |

## 样例场景与预期结论

**主样例 `gate-shift-demo-001`（COMMIT，22/22 核对通过）**

- 栈：`sp_batch`（outer，偏移 1–38）下挂 `sp_team_a`（TEAM_A，4–14，已核对并释放）、`sp_team_b`（TEAM_B，15–26，内含后代校验子保存点 `sp_b_doccheck`，18–26）、`sp_team_c`（TEAM_C，27–36）。
- 第一次注入 `FAIL-B-CERT` @ 偏移 25（`ST-25`，目标 `sp_team_b`）：逆序撤销偏移 20–24 共 5 条变更——删除 `AP-B-3001/AP-B-3002/GC-B-3001`；对二次修改的种子行 `AP-SEED-2002` 按 `v4→v3→v2` 逆序还原到 `sp_team_b` 初始镜像（`BOOKED`、`row_version=2`、`last_sp=seed`），基线核对 4/4 一致。
- 锁：释放 `LK-B-LANE-03`、`LK-B-YARD-B01`（归属 `sp_team_b`）与 `LK-B-CERTDOC`（归属后代 `sp_b_doccheck`）；保留外层 `LK-BATCH-QUEUE` 与 A 班三把锁；排队的外部请求 `CC-01`（`OBS-LANE-B` 抢 `LANE-03` X）随释放 FIFO 获准。
- 第二次注入 `FAIL-C-CERT` @ 偏移 35（`ST-35`，目标 `sp_team_c`）：撤销偏移 30–34 共 5 条，还原 `AP-SEED-2003` `v2→v1`；释放 C 班两把锁并放行 `CC-03`；本次范围不含第一次已处理的偏移 20–24（报告 `already_undone_offsets=[20..24]`）。
- 两次裁决均为 `CONTINUE_COMMIT`（外层在、基线一致、无未解除冲突）；继续执行收尾更新与提交。最终保留 A 班 `AP-A-1001/AP-A-1002`、`AP-SEED-2001`（`v5`/`sp_team_a`/`READY_RELEASE`）与外层批次 `BATCH-20261205-SHIFT2`（`v2`，`RELEASED_PARTIAL`）；B/C 班新增行全部消失、种子行恢复旧版本。
- 双跑指纹完全一致（`906c630d5c5a2244…`），跨进程 `output/demo` 与 `output/demo_repeat` 的 `compare` 亦一致。

**冲突样例 `gate-conflict-demo-002`（ROLLBACK_ALL，14/14 核对通过）**

- B 班证件失败回滚 `sp_team_b`，释放 `GATE_LANE:LANE-02` 并放行排队的 `CX-02`；
- 但外部会话 `OBS-LANE-CTRL` 自 `CT-03` 起对**外层保留锁** `LK-OUTER-LANE-01`（`GATE_LANE:LANE-01` X，归属 `sp_batch`）请求 X，X/X 不兼容且在班组回滚后仍未解除；
- 裁决 `UNRESOLVED_LOCK_CONFLICT` → 整体回滚：补偿外层批次插入 `CT-03`、释放全部锁、SQLite 事务 ROLLBACK，最终库只剩 3 行种子预约、批次表为空，`CT-10..CT-13` 标记 `SKIPPED`。裁决证据逐条列出冲突请求与持有锁。

**拒收样例（E_SAVEPOINT，退出码 2）**

- `gate_bad_rollback_case.json`：`rollback_to sp_ghost` 指向不存在保存点 → `E_SAVEPOINT / ROLLBACK_TARGET_NOT_FOUND`；
- `gate_bad_nesting_case.json`：活动栈内重复声明 `sp_team_a` → `E_SAVEPOINT / SAVEPOINT_DUPLICATE`；
- 拒收为原子行为：不执行任何语句，运行时栈/锁/数据不变（错误详情含 `stack_unchanged=true` 与当时活动栈）。单元测试另覆盖未知 `release`、错误显式 `parent`、运行时对缺失目标回滚。

**漂移变体 `gate-shift-modified-drift-005`（COMMIT，22/22）**

- `samples/modified/gate_release_script_shifted.json` 把 `sp_team_b` 所属班组由 `TEAM_B` 改为 `TEAM_B_SHIFT` 并改挂其新增行 `team_id`；
- `drift` 命令与运行记录中的 `script_drift` 标出 3 个受影响区间：`DRIFT-I01`（ST-01 外层归属显式化）、`DRIFT-I02`（偏移 15–17，保存点班组归属变化）、`DRIFT-I03`（偏移 20–22，行 `team_id` 变化）；步骤轨迹中对应步骤带 `drift_mark`，供调度员判断换班配置是否重放。

## 八项业务要求与实现对照

| # | 要求 | 实现位置 | 主要核对产物 / 测试 |
| --- | --- | --- | --- |
| 1 | 解析脚本/表定义，输出嵌套保存点栈（父、班组、区间）；非法嵌套/悬空回滚以 `E_SAVEPOINT` 拒收且栈不变 | `gatekernel/script.py` `build_plan`；`gatekernel/case.py`；`engine.GateKernel` 构造期解析 | `savepoint_stack.json`；`test_main_stack_structure`、`test_bad_*`、`test_runtime_bad_rollback_*` |
| 2 | 顺序执行插入/更新，维护行版本与最近保存点；注入点停止推进并记录偏移/目标/原因 | `engine._execute_insert/_execute_update/_append_journal`；`errors.InjectedFailure` | `execution_trace.json`、`row_versions.json`；`test_failure_records_*` |
| 3 | 逆序撤销：插入删除、更新还原旧值并回退版本；二次修改先经中间镜像回到保存点初始版本并核对 | `engine.rollback_to/_reverse_journal_record/_verify_baseline`（前镜像日志 + 保存点基线） | 回滚事件 `undo.reversed_statements`、`double_modified_rows`、`baseline_checks`；`test_double_modified_row_restored_to_baseline` |
| 4 | 内存闸口锁记录保存点归属；回滚只释放目标及其后代锁，祖先/外层保留；输出释放/保留清单 | `gatekernel/locks.py`（子树名来自计划树）；`script.descendant_names` | `lock_ledger.json`、回滚 `locks.released/retained`；`test_lock_release_and_retain_lists` |
| 5 | 重建闸口/堆场/拖车三视图可见集，标注消失与恢复旧值并与回滚前差集对照 | `gatekernel/views.py`（查询 `schema.sql` 中三个 VIEW） | `session_views.json`、`run_report.md §6`；`test_session_view_diffs` |
| 6 | 连续两次回滚到不同保存点；第二次以第一次后状态为起点，不重复撤销；输出每步剩余区间与锁集合 | `engine.rollback_to`（`reversed` 过滤、`scope.already_undone_offsets`、`_remaining_intervals`） | 两个回滚事件 `scope`/`remaining_intervals`；`test_two_rollback_scopes_*`、核对项 `rollback_N_scope_no_repeat_undo` |
| 7 | 部分回滚后按剩余数据/持锁/未执行区间裁决继续提交或整体回滚，给出决定性依据（含不兼容外部锁） | `engine._adjudicate/_finish_full_rollback`；`locks.unresolved_conflicts` | `adjudication.json`、`run_report.md §7`；`test_adjudications_continue`、`test_lock_conflict_forces_full_rollback` |
| 8 | 同脚本同配置重复运行结果完全一致；脚本归属变化标出受影响区间 | `verify.run_determinism`（双新库 + 指纹）、`canonical.fingerprint`；`script.compare_scripts` + 轨迹 `drift_mark` | `determinism.json`、`verification.json`、`script_drift.json`；`test_double_run_*`、`test_cli_end_to_end`、`TestDrift` |

## 独立参考核对与确定性设计

- **独立参考**：`tools/reference_exec.py` 是不导入 `gatekernel` 的独立程序，使用 SQLite **原生 `SAVEPOINT / ROLLBACK TO / RELEASE`** 完成数据回滚，自带一套精简锁记账、视图差集与裁决规则；`gatekernel/verify.py` 以子进程运行它并逐项比对：最终行版本集合、每次回滚前后全表快照、回滚目标、锁释放/保留集合、三视图紧凑差集、裁决结论、回滚范围不重叠，以及双跑指纹。
- **确定性**：所有 ID/序号均由脚本顺序与计数器生成，输出不含时间戳、随机数或机器路径；JSON 经 `canonical_json` 排序键规范化后取 SHA-256 指纹。主样例在同一进程双跑、CLI 跨目录两次运行下指纹一致。
- **内核与参考的差异即验证点**：内核用“前镜像逆序补偿 + 保存点基线核对”显式实现撤销并产出逐步版本链；参考用数据库原生保存点。两条独立路径得到相同的最终数据与每次回滚后快照，证明撤销语义（含二次修改）正确。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

21 个用例覆盖：保存点栈结构与区间、三类 `E_SAVEPOINT` 拒收、运行时拒收栈不变、主场景最终行版本、双回滚范围隔离、二次修改版本链与基线核对、锁子树释放/保留/排队放行、三视图差集、两次裁决、冲突整体回滚证据、双跑确定性、独立参考（主/冲突）、CLI 端到端与拒收退出码、漂移区间标记。

## 扩展为真实调度台对接

- 脚本 DSL 可由调度台事务日志/换班配置导出；新增 `op` 在 `engine._dispatch` 与 `tools/reference_exec.py` 同步实现即可纳入核对。
- 锁层当前为确定性内存模拟；`LockManager` 的资源键与兼容规则（同资源 X 与任何锁冲突、S/S 兼容、不同资源独立）可直接替换为真实闸口锁表/分布式锁客户端，回滚子树释放语义保持不变。
- `output/` 下 JSON 为稳定契约（`format: gate-kernel/*-v1`），可被运维大屏或验收脚本直接消费。
