# Endpoint Visibility Kernel

本机运行的端点视图收敛内核。用于把 Kubernetes 端点变更通知整理成全局有序序列，按代理订阅关系维护独立视图，在视图落后时用快照重建，并输出延迟、差异和可恢复的持久化状态。

实现仅依赖 Python 3 标准库，不需要安装第三方包、数据库或外部服务。

## 快速开始

```bash
# 1. 生成固定种子数据、订阅表、快照元数据、真值和非法缺口批次
python3 -m endpoint_kernel generate \
  --out demo_data \
  --seed 42 \
  --events 240 \
  --endpoints 12 \
  --agents 4 \
  --lag-threshold 2 \
  --delay-limit 15

# 2. 事务化应用完整主流程，写出报告
python3 -m endpoint_kernel run \
  --input demo_data/bundle.json \
  --state-dir demo_data/state \
  --report demo_data/report.json

# 3. 重启后仅检查已提交状态
python3 -m endpoint_kernel inspect \
  --input demo_data/bundle.json \
  --state-dir demo_data/state \
  --report demo_data/restarted-report.json

# 4. 注入非法缺口批次，应以 E_GAP 拒绝且不改变视图
python3 -m endpoint_kernel run \
  --input demo_data/bundle.json \
  --state-dir demo_data/state \
  --batch demo_data/invalid_gap_batch.json

# 一键演示（含上述步骤及退出码校验）
bash scripts/demo.sh

# 完整测试，含真实 SIGKILL 中断提交后的恢复测试
python3 -m unittest discover -s tests -v
```

也可以使用分开的文件：

```bash
python3 -m endpoint_kernel run \
  --events demo_data/events.jsonl \
  --subscriptions demo_data/subscriptions.json \
  --snapshots demo_data/snapshots.json \
  --agents demo_data/agents.json \
  --truth demo_data/truth.json \
  --state-dir demo_data/separate-state \
  --report demo_data/separate-report.json
```

## 生成物

`generate` 在输出目录写入：

- `bundle.json`：所有输入与非法缺口批次的完整包。
- `events.jsonl`：按到达顺序排列的通知实例，包含乱序和重复。
- `subscriptions.json`：代理注册表、订阅区间、离线窗口和初始端点状态。
- `snapshots.json`：每个代理的周期性快照元数据。
- `truth.json`：仅供对照的真值；内核从不使用它驱动状态。
- `invalid_gap_batch.json`：稳定的非法缺口注入批次。
- `manifest.json`：各生成文件的 SHA-256 与大小，便于复核复现性。

同一种子和同一配置下，事件版本序列、到达序号、订阅区间、快照和真值逐字节一致。`full` 场景的主流程覆盖乱序、重复、中途订阅和离线，另有可注入的缺口批次；`gap` 场景直接把缺口放进事件流。

生成器默认配置为 1200 个连续版本、24 个端点、6 个代理；`--events` 可继续调高到数万级，版本计数、倒序统计和真值重放均使用线性或线性对数算法。

## 核心语义

### 事件排序、去重和空洞

通知按 `(version, arrival_seq, input_index)` 定序。相同版本只保留最早到达的一条；后续通知输出 `DUPLICATE_VERSION` 告警，不失败。已经提交过的版本再次到达也仅告警，不重新生效。

全局版本必须从 `1` 开始连续。缺失版本输出 `marker: "HOLE"` 的 `E_GAP` 明细，并以业务失败码拒绝整批输入。拒绝发生前不创建事务副本，因此不会修改任何视图、延迟统计或提交序号。

```json
{
  "code": "E_GAP",
  "marker": "HOLE",
  "after_version": 100,
  "before_version": 102,
  "missing_count": 1,
  "missing_versions": [101]
}
```

### 订阅与视图版本

每个代理维护：

- `version`：最后应用到该代理的全局事件版本，单调递增。
- `endpoints`：按地址排序的就绪状态。
- `active_subscriptions`：当前订阅端点集合。

订阅采用半开区间 `[from_version, to_version)`。订阅中途激活时，会从当前全局状态导入该端点；取消订阅时移除该端点。未订阅端点的端点事件不会改变代理视图内容，也不会改变其视图版本。同一代理始终按全局有序序列应用变更。

### 快照重建

当 `global_version - agent.version > lag_threshold` 时，内核选择该代理不大于当前全局版本的最新快照，以快照版本和端点状态为基线，重放快照版本之后的订阅变更与端点事件。同步记录包含：

- `reason`：通常为 `LAG_EXCEEDED`，人工触发为 `MANUAL`。
- `before_version` 与 `after_version`。
- `snapshot_version` 与 `lag_at_trigger`。
- `metadata_consistent`：快照元数据是否与直接重放一致。
- `fallback_used`：元数据不一致时是否改用全量重放基线。
- `consistent_with_direct_replay`：最终视图是否与独立全量重放逐端点一致。

元数据异常不会破坏正确性：内核会回退到直接重放结果，但保留不一致标记供复核。同步后的视图内容和快照基线随整份状态原子持久化。

### 可见性延迟

`event.version` 是状态生效的逻辑时钟；`arrival_seq` 是通知到达的逻辑时钟。在线代理的可见性时钟取 `arrival_seq`，离线窗口内的通知取窗口结束后的首个在线时钟。延迟为：

```text
visibility_clock - event.version
```

只统计代理当时已订阅端点的变更。报告按代理给出样本数、最小值、最大值、均值、P50、P95、直方图、超限数量和 `over_limit_agents`。延迟上限由 `delay_limit` 配置。

### 差异与告警

差异报告只比较代理当前订阅的端点：

- `missing_endpoint`：订阅端点存在全局状态，但视图中缺失，严重度 `HIGH`。
- `readiness_mismatch`：视图中的就绪状态过期，严重度 `CRITICAL`。
- `extra_endpoint`：视图含有已取消订阅的端点，严重度 `MEDIUM`。

每条差异都带 `agent_id`、`view_version`、端点、期望值和实际值。`alerts` 按严重度聚合，便于告警接入。

## 持久化和崩溃一致性

提交时的状态镜像包含所有代理视图、快照基线、全局事件历史、已提交版本、延迟直方图和同步记录。一次提交执行：

1. 在状态目录中创建临时文件。
2. 写入完整 JSON，执行 `flush` 和 `fsync`。
3. 使用原子 `os.replace` 替换 `committed_state.json`。
4. `fsync` 状态目录。

任意事件批次先在内存副本上应用；只有整份镜像成功落盘后才切换进程内活动状态。进程在写入临时文件期间被 `SIGKILL`，旧 `committed_state.json` 保持不变，重启时恢复到上一次成功提交的 `commit_seq` 和全局版本。不会出现只应用半个批次或一半代理视图的状态。

可用以下环境变量注入真实进程终止，供故障演练：

```bash
ENDPOINT_KERNEL_FAULT_STAGE=after_temp_write \
  python3 -m endpoint_kernel run --input demo_data/bundle.json \
  --state-dir demo_data/crash-state
```

支持阶段：`after_temp_write`、`after_replace`。

## 业务错误码

- `E_GAP`：事件版本缺口；整批输入原子拒绝，并附 HOLE 明细。
- `E_UNKNOWN_AGENT`：代理标识不在注册表；整批输入原子拒绝。
- `DUPLICATE_VERSION`：重复通知告警；批次继续处理其他新版本。
- `E_NO_SNAPSHOT`：人工同步时该代理没有可用快照元数据。
- `E_STORAGE`：持久化失败；进程内活动状态保持上一次成功提交。
- `E_INVALID_INPUT`：输入结构或字段非法。

## Python API

```python
from endpoint_kernel import EndpointKernel, FileStore, load_bundle

bundle = load_bundle("demo_data/bundle.json")
kernel = EndpointKernel(
    bundle,
    FileStore("demo_data/state"),
    lag_threshold=2,
    delay_limit=15,
)
result = kernel.ingest_bundle()
assert result["ok"]

report = kernel.report()
views = report["views"]
delays = report["visibility"]
differences = report["difference_report"]
snapshots = report["snapshots"]
```

关键公开函数：

- `canonicalize_events(...)`：排序、去重与空洞分析。
- `generate_dataset(...)` / `write_dataset(...)`：确定性生成与文件落盘。
- `EndpointKernel.apply_batch(...)`：事务化增量应用。
- `EndpointKernel.sync_agent(...)`：人工全量快照同步。
- `EndpointKernel.report()`：视图、延迟、差异、快照和真值对照。
- `replay_agent_view(...)`：独立全量重放参考。

## 测试矩阵

`python3 -m unittest discover -s tests -v` 覆盖：

- 人工乱序、重复版本、载荷冲突、缺口和已提交版本衔接。
- 订阅过滤、中途订阅、取消订阅、未订阅事件不推进视图版本。
- 离线窗口与订阅过滤后的延迟分布、超限代理。
- 阈值触发的快照重建、直接重放一致性、错误快照回退。
- 差异类型、代理标识、视图版本和严重度告警。
- 固定种子逐字节复现、五类生成场景和真值对照。
- 重启恢复、重复输入幂等、真实 `SIGKILL` 提交中断恢复。
- CLI 生成、运行、重启、缺口注入及退出码。

## 项目结构

```text
endpoint_kernel/
  canonical.py   # 排序、去重、HOLE 检测
  input.py       # JSON/JSONL 与别名归一化
  generator.py   # 固定种子生成器与真值
  engine.py      # 事务视图、快照、延迟、差异
  storage.py     # fsync + os.replace 原子持久化
  cli.py         # generate/run/sync/inspect/canonicalize
tests/
  crash_worker.py
  test_*.py
scripts/demo.sh
```
