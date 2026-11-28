# 校园实验台长事务协调内核

本项目在本地实现一个可复核的长事务协调内核，覆盖实验台预约受理、设备分配、
门禁授权与计费预占。项目只使用 Python 标准库，不依赖数据库、消息队列或第三方包。

核心能力：

- 三步流程归一化、依赖无环校验、补偿声明完整性校验；
- 按逻辑时刻推进的步骤状态机、事件位次裁决、超时取消；
- 持久化检查点、共享资源引用计数、逆序且幂等的补偿账目；
- 流程超时阈值/步骤顺序局部编辑后的增量续算；
- 崩溃重载、检查点版本识别、补偿断点续跑；
- 可处理取消与无退出记录强制终止的差异处理；
- 按院系/资源类型汇总、全量基准比对、独立幂等补偿参考比对。

## 环境

```bash
python3 --version   # Python 3.10+，WSL Ubuntu 自带环境即可
```

不需要 `pip install`。所有实现均使用标准库。

## 快速开始

在项目根目录执行：

```bash
# 1. 重新生成确定性样本（可选，样本已提交）
python3 scripts/generate_samples.py

# 2. 一键完成正常执行、模拟崩溃、恢复续算、独立基准与报告
python3 -m lab_saga demo

# 3. 单元测试
python3 -m unittest discover -s tests -v
```

`demo` 成功时退出码为 `0`，控制台输出 `"verdict": "PASS"`，并生成：

| 产物 | 说明 |
| --- | --- |
| `artifacts/verification_report.md` | 中文验收报告 |
| `artifacts/verification.json` | 机器可读核对结果 |
| `artifacts/run_result.json` | 正常全流程逐事务结果 |
| `artifacts/resumed_result.json` | 崩溃恢复后的逐事务结果 |
| `artifacts/pre_resume_state.json` | 恢复前的持久化状态快照 |
| `artifacts/full_benchmark.json` | 独立全量顺序执行基准 |
| `artifacts/idempotent_reference.json` | 独立幂等补偿参考结果 |
| `artifacts/summary.json` | 一键验收摘要 |

## 固定路径

| 路径 | 用途 |
| --- | --- |
| `data/requests.json` | 12 笔确定性预约请求 |
| `data/workflows/campus_lab_booking.json` | 正式三步流程定义 |
| `data/workflows/invalid_missing_compensation.json` | 缺失补偿的拒绝样本 |
| `data/workflows/invalid_cycle.json` | 依赖成环的拒绝样本 |
| `data/events.json` | 36 个步骤结果/取消/强制终止/重复/乱序事件 |
| `data/edits.json` | 2 次局部流程编辑 |
| `data/scenario.json` | 场景元数据与预期终态数量 |
| `var/main/state.json` | 正常执行的事务、资源、事件与恢复状态 |
| `var/main/checkpoints/` | 按事务保存的不可变检查点 |
| `var/main/journal.jsonl` | fsync 的状态机/补偿审计日志 |
| `var/crash/` | 模拟中断后恢复使用的同一布局 |
| `scripts/generate_samples.py` | 确定性样本生成器 |
| `scripts/run_full_baseline.py` | 独立全量顺序执行基准 |
| `scripts/run_idempotent_reference.py` | 独立幂等补偿参考实现 |

## 样本场景

流程有三个步骤：

1. `accept_reservation`：预约受理，占用 `BENCH` 与 `BILLING`；
2. `allocate_device`：设备分配，占用 `DEVICE`；
3. `authorize_access`：门禁授权，占用 `DOOR`。

样本中的 `GPU-POOL-01`、`OPTICS-POOL-01`、共享门禁与计费账户会被多个事务同时持有。
补偿只删除当前事务自己的持有量，不会把其他事务正在使用的资源一并释放。

12 笔事务的预期终态：

| 终态 | 数量 | 典型样本 |
| --- | --- | --- |
| `SUCCEEDED` | 6 | 全步骤成功 |
| `COMPENSATED` | 5 | 步骤失败、超时取消、人工取消 |
| `NEEDS_REVIEW` | 1 | 无退出记录的强制终止，保留资源待人工核对 |

事件中额外包含：

- 重复事件位次；
- 重复 `event_id`；
- 跨位次乱序事件；
- 可补偿的人工取消与超时取消；
- `exit_record=false` 的强制终止；
- 一次超时阈值放宽编辑；
- 一次步骤顺序/依赖局部重排编辑。

## 工作流模型与错误码

加载时会把步骤的 `inputs`、`outputs`、`timeout_seconds/timeout_ms`、
`resource_effects` 与 `compensation` 归一为统一模型。校验失败时不会创建存储目录。

关键错误码：

| 错误码 | 含义 |
| --- | --- |
| `WF_MISSING_COMPENSATION` | 步骤未声明补偿动作 |
| `WF_INCOMPLETE_COMPENSATION` | 补偿未覆盖步骤的全部资源类型 |
| `WF_CYCLE` | 步骤依赖成环 |
| `WF_UNKNOWN_DEPENDENCY` | 依赖不存在的步骤 |
| `WF_DUPLICATE_STEP_ID` | 步骤 ID 重复 |
| `WF_DUPLICATE_ORDER` | 步骤位次重复 |
| `WF_INVALID_TIMEOUT` | 步骤超时阈值非法 |
| `WF_INVALID_RESOURCE_EFFECT` | 资源占用效果声明非法 |

单独校验流程：

```bash
python3 -m lab_saga validate \
  --workflow data/workflows/campus_lab_booking.json

python3 -m lab_saga validate \
  --workflow data/workflows/invalid_cycle.json
```

后一条命令退出码为 `1`，并输出 `WF_CYCLE`。

## 事务状态机

事务终态：

- `SUCCEEDED`：全部步骤成功，保留成功步骤占用的资源；
- `COMPENSATED`：已完成步骤已按逆序补偿，账目一致且自身资源占用为零；
- `NEEDS_REVIEW`：强制终止且无退出记录，不允许假定补偿已完成。

步骤状态：

- `PENDING`、`RUNNING`、`SUCCEEDED`、`FAILED`、`CANCELLED`、
  `COMPENSATED`、`FORCED_TERMINATED`。

事件按 `(logical_time, 事件优先级, 稳定序号)` 推进。每个事务还有独立的
`position` 位次：

- 位次等于期望下一值：受理；
- 位次重复：`EVENT_POSITION_DUPLICATE`；
- `event_id` 已处理：`DUPLICATE_EVENT_ID`；
- 位次跳跃：`EVENT_OUT_OF_ORDER`；
- 事务已不在运行态：`TX_NOT_RUNNING`；
- 事件步骤与当前步骤不一致：`EVENT_STEP_MISMATCH`。

步骤成功事件会写入不可变检查点，包含事务位次、步骤位次、事务持有资源、
全局资源占用、设备/门禁快照、流程版本与稳定 `position_id`。

## 补偿语义

失败、超时或人工取消后：

1. 在当前步骤边界记录中止点；
2. 仅对 `completed_steps` 做逆序补偿；
3. 补偿前检查 `idempotency_key = tx:step:action` 是否已存在；
4. 已存在则跳过并记录，不再次释放资源；
5. 每个实际补偿写入独立账目与检查点；
6. 账目保存释放资源、回退前后资源范围，以及回退前后设备/门禁总占用。

因此重复补偿是幂等的，共享资源也不会被误释放。

## 局部编辑与增量续算

编辑操作支持：

- `update_timeout`：更新单步超时；
- `reorder`：调整步骤顺序并可同时调整依赖；
- `update_dependencies`：仅调整依赖。

内核沿依赖边计算受影响步骤及区间，只对区间内仍在运行的 transaction 从最近
检查点建立 `EDIT_RESUME` 检查点。已完成步骤不会重跑；区间外终态事务保持原状态。
样本中两次编辑都产生受影响区间 `[1, 2]`，同时核对区间外事务状态快照不变。

## 持久化与崩溃恢复

存储布局：

```text
var/<store>/
  state.json
  journal.jsonl
  checkpoints/
    TX-0001/
      CP-TX-0001-00001.json
      ...
```

`state.json` 使用临时文件 + `fsync` + 原子替换。检查点文件不可变，检查点文件名和
`position_id` 包含流程版本、事务位次与步骤标识。补偿账目既可从事务状态读取，
也可从检查点中的 `compensation_entry` 重建。

手工演示中断与续算：

```bash
python3 -m lab_saga run \
  --store var/manual \
  --reset \
  --crash-at-tx TX-0004 \
  --crash-after-compensations 1
# 退出码 75，表示在 TX-0004 首个补偿动作后模拟中断

python3 -m lab_saga resume \
  --store var/manual \
  --output artifacts/manual_resumed.json
```

恢复时：

- 读取最近检查点的 `position_id` 与流程版本；
- 若检查点版本落后于当前流程版本，在恢复报告中标记版本变化；
- 从 `COMPENSATING` 状态继续补偿；
- 已出现在账目中的步骤被跳过，不重复释放；
- 最终逐事务状态、步骤状态、补偿顺序和资源持有与未中断执行一致。

强制终止与进程中断不同：样本 `TX-0007` 没有退出记录，内核不会自动把它当作
已完成补偿，而是进入 `NEEDS_REVIEW`，保留可追溯的获取检查点与残留资源。

## 独立基准与参考

两个脚本都不导入协调内核，也不读取内核的中间状态：

```bash
python3 scripts/run_full_baseline.py \
  --output artifacts/full_benchmark.json

python3 scripts/run_idempotent_reference.py \
  --output artifacts/idempotent_reference.json
```

- 全量顺序基准从请求/事件/编辑原始输入从头执行，用于核对成功事务资源终态、
  终态数量和全局资源占用；
- 幂等补偿参考独立推导失败路径，将补偿完整执行两遍，第二遍必须全部跳过，
  用于核对每个失败事务的回退结果与补偿顺序。

`python3 -m lab_saga demo` 会自动运行这两个脚本并生成比对结论。

## 验收输出

验收报告包含：

- 逐事务步骤状态序列与当前资源占用；
- 每个补偿动作的顺序、检查点、回退前后设备/门禁占用；
- 编辑影响事务、步骤区间、区间外不变核对；
- 崩溃前后逐事务状态与未中断执行的一致性；
- 已补偿事务清单与设备/门禁一致性结论；
- 强制终止事务的残留资源及其获取检查点追踪；
- 按院系与资源类型的成功率、补偿率、悬挂事务数；
- 全量顺序基准和独立幂等参考的逐项核对。

预期核心结果：`6 SUCCEEDED / 5 COMPENSATED / 1 NEEDS_REVIEW`，
成功、补偿、恢复、编辑及两套独立参考核对全部通过。
