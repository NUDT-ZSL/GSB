# 山地救援资源删除内核

这是一个只用 Python 3 标准库实现的本地删除内核。它把消息、传输任务和终端
会话统一建模为带终结器的资源，按依赖逆序安全推进删除，并通过原子状态快照
支持失败后续算。

## 快速运行

```bash
python3 main.py --reset
python3 -m unittest discover -s tests -v
python3 benchmark.py
```

默认输入：

- `resources/`：JSON 资源清单目录，按文件相对路径字典序读取。
- `events.json`：删除、更新和引用变化事件流。
- `state/`：内核状态和全部输出。

默认输出：

- `state/kernel_state.json`：原子提交的完整检查点。
- `state/wal.jsonl`：两次完整检查点之间的单步追加日志；正常压缩后不存在。
- `state/objects.json`：仍在存储中的存活对象（已移除对象不在其中）。
- `state/tombstones.json`：已物理移除对象的历史快照。
- `state/progress.json`：终结器完成记录、回调次数、请求和处理进度。
- `state/events.jsonl`：按逻辑时刻和推进顺序追加的删除推进日志。
- `state/events.json`：同一日志的 JSON 数组形式。
- `state/errors.json`：清单校验、事件校验与删除冲突诊断。
- `state/report.json`：最终状态报告。
- `state/failure.json`：仅在注入失败后存在；续算完成后自动删除。
- `state/benchmark.json`：使用 `--compare-full` 时的局部/全量对照。

命令行参数：

```text
--resources PATH       清单目录
--events PATH          事件文件
--state PATH           状态与输出目录
--reset                清除旧检查点后重跑
--compare-full         额外跑一次全量扫描参考实现并比较
--full-scan            当前本次运行使用全量扫描模式
--fail-before OID:FIN  在指定终结器回调前注入失败
--fail-after N         本次运行成功执行 N 个回调后注入失败
--quiet                不打印 stdout 摘要
```

## 清单格式

每个 JSON 文件可以是一个对象、对象数组，或 `{"resources": [...]}`。示例：

```json
{
  "id": "msg-001",
  "type": "message",
  "finalizers": ["message-deliver", "message-audit"],
  "depends_on": ["task-uplink"],
  "expected_cleanup_seq": 2
}
```

字段别名：

- 标识：`id`、`object_id`、`uid`、`name`、`resource_id`。
- 类型：`type`、`kind`、`resource_type`、`object_type`。类型会归一化为
  `message`、`transfer_task`、`terminal_session`。
- 终结器：`finalizers`。元素可以是名称，也可以是
  `{"name": "...", "cleanup_seq": 0}`。
- 上游依赖：`depends_on`、`dependencies`、`references`、`upstream`。
- 期望清理序号：`expected_cleanup_seq`、`cleanup_seq`、`cleanup_order`。
  未提供时按最长上游依赖链深度计算，依赖越深越先推进。
- 兼容 Kubernetes 风格结构：文件可使用 `{"items": [...]}`，资源可使用
  `metadata.name`、`metadata.finalizers` 和 `spec.depends_on`。

清单校验失败时内核不推进事件，并在 `errors.json` 中按
`(清单文件名字典序, 文件内出现序号)` 稳定输出：

- `E_DEP_UNKNOWN`：依赖或事件引用未声明/已移除对象。
- `E_DUP_ID`：对象标识重复，保留第一次声明。
- `E_DEP_CYCLE`：清单或动态新增依赖形成环。

## 事件格式

`events.json` 可以是数组，或 `{"events": [...]}`。同一逻辑时刻的事件先做
删除冲突校验，再应用引用/版本变化，最后推进删除。

```json
[
  {
    "logical_time": 1,
    "action": "delete",
    "object_id": "session-hq",
    "request_id": "req-delete-1",
    "expected_version": 0
  },
  {
    "logical_time": 2,
    "action": "revoke_reference",
    "object_id": "task-uplink",
    "reference": "session-hq",
    "request_id": "req-update-1"
  },
  {
    "logical_time": 3,
    "action": "add_dependency",
    "object_id": "msg-new",
    "reference": "session-hq",
    "request_id": "req-add-1"
  },
  {
    "logical_time": 4,
    "action": "update",
    "object_id": "msg-new",
    "request_id": "req-update-2"
  }
]
```

支持的事件动作：

- 删除：`delete`、`delete_request`、`request_delete`、`remove_request`。
- 新增上游依赖：`add_dependency`、`add_reference`、`depend`。
- 撤销上游依赖：`revoke_reference`、`remove_dependency`、`unref`。
- 并发更新：`update`、`update_request`、`version_update`。

同一时刻对象 `X` 被删除，同时另一对象新增到 `X` 的反向依赖时，删除请求
不进入推进队列，输出 `E_DEL_CONFLICT` 和两个对象标识。新增依赖仍然生效，
从而保护被复用对象不会被提前清走。

## 删除与状态机

对象状态：

- `NORMAL`：正常存活。
- `PENDING_DELETION`：已写入逻辑删除时间戳，等待下一次推进。
- `BLOCKED`：仍有存活的下游引用者，或仍有未完成终结器等待依赖清理。
- `REMOVED`：已从存活存储 `objects.json` 删除，只保留墓碑和最终报告。

推进规则：

1. 删除请求只写 `deleted_at`，绝不立即物理删除。
2. 执行终结器前，检查所有直接下游引用者都已移除或已撤销该引用。
3. 每个对象每轮只执行一个终结器回调；成功后才从 `finalizers` 移除该项，
   同时提升对象版本号并原子持久化。
4. 最后一个终结器成功后对象仍是 `PENDING_DELETION`；下一次推进才物理移除。
5. 物理移除时同步移除对象级状态、更新常驻反向邻接索引，并通知直接上游。
6. 正常推进使用受影响集合和直接邻居唤醒，不扫描全图。报告中的
   `advance_metrics.full_graph_scans` 在增量模式应为 `0`。

对象版本用于乐观并发控制。同一逻辑时刻的更新先于删除推进生效，删除推进
携带的旧版本会触发一次 `VERSION_CONFLICT` 日志，随后使用新版本重试；同一
终结器的成功回调仍只执行和记录一次。

## 日志、报告与续算

每条推进日志包含：

```text
seq, logical_time, object_id, request_id, finalizer, result,
blocking_reason, remaining_finalizers, state, version, backoff_seq,
completed_finalizers, blocking_dependencies, dependency_chains
```

最终报告包含每个对象的最终状态、物理移除顺序、仍被阻塞对象的剩余终结器
与依赖链，以及 `removal_order_reverse_dependency_valid` 校验结果。

失败注入示例：

```bash
# 第一次运行在指定回调之前中断
python3 main.py --reset --fail-before task-uplink:task-ack

# 不清理 state，再次运行同一输入；会从 task-ack 继续
python3 main.py
```

每次回调成功后的资源、终结点列表、回调次数和日志先追加到 `wal.jsonl`，
批次结束时压缩进 `kernel_state.json`；进程在批次中途停止时可从两者恢复。
重放同一删除请求不会重复写接受记录，也不会重跑已经移除的终结器。测试
`test_failure_resume_matches_uninterrupted_trace` 会逐条比较中断续算与不
中断执行的完成轨迹、日志、移除顺序和每对象回调次数。

## 规模对照

`benchmark.py` 默认生成 270 个对象（90 个会话、90 个传输任务、90 条消息），
任务之间形成深链，每个对象 2 个终结器，共 540 次回调。它会分别运行增量
推进和全量重算参考实现，并输出：

```bash
python3 benchmark.py
python3 benchmark.py --groups 120
```

比较字段包括总回调数、每对象回调数、最终状态、物理移除顺序和完整回调轨迹。
`all_equal: true` 表示局部唤醒没有漏掉依赖逆序约束。
