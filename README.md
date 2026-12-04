# 扫描服务机架拓扑滚动更新裁决内核

这是一个仅依赖 Python 3 标准库（含 `sqlite3`）的本地裁决内核，用于在文献数字化中心的扫描服务多机架部署中，按 `maxUnavailable` 生成拓扑安全的逐批驱逐计划、登记容量账目、定位暂停域，并支持固定种子复现、事件局部重算和 SQLite 中断续算。

## 快速运行

```bash
# 一次运行完整验收链：样例、裁决、SQLite 账本、审计、续算和事件对比
python3 rollout.py demo --seed 20261205 --out-dir artifacts/demo

# 运行测试
python3 -m unittest discover -s tests -v
```

固定种子 `20261205` 的样例结果：

- 初始 4 个拓扑域、21 个可归属副本，分布于 `rack-A:2 / rack-B:13 / rack-C:2 / rack-D:4`。
- 安全提交批次 `1..10`，第 `11` 批必须暂停。
- 暂停归因：`rack-A` 当前副本 `2`、可用副本 `2`、下限 `2`，待驱逐旧版本副本为 `pod-rack-a-01`、`pod-rack-a-02`。
- `audit.json` 的 `ok=true`；`resume_check.json` 的 `equal=true`；`event_comparison.json` 的 `comparison.consistent=true`。

## 文件与入口

- `rollout.py`：主 CLI。
- `generate_sample.py`：固定种子样例生成入口。
- `scan_rollout/model.py`：输入归一化、不可归属副本标注、域分布快照和精确偏差。
- `scan_rollout/kernel.py`：批次候选选择、驱逐/新建、暂停归因、最终校验和事件重算。
- `scan_rollout/ledger.py`：SQLite 批次事务、续算状态、审计复算。
- `scan_rollout/engine.py`：运行编排、中断续算、局部/全量事件对比。
- `scan_rollout/sample.py`：SplitMix64 固定种子生成器。
- `tests/test_scan_rollout.py`：容量边界、暂停、偏差、事件、确定性和续算验收。

## CLI

```bash
# 生成样例；同一 seed 的输出逐字节一致
python3 rollout.py generate --seed 42 --out sample.json
python3 generate_sample.py --seed 42 --out sample.json --with-unassignable

# 运行或自动续算；--stop-after 模拟在已提交批次后中断
python3 rollout.py run --input sample.json --db ledger.sqlite --stop-after 2
python3 rollout.py run --input sample.json --db ledger.sqlite
python3 rollout.py resume --input sample.json --db ledger.sqlite

# 从初始账目回放到最近提交批次，独立复算每批分布和偏差
python3 rollout.py audit --db ledger.sqlite --batch 5 --json-out audit.json

# 在第 1 批已提交后注入样例事件，仅重算受影响服务并与全量重算比对
python3 rollout.py compare-events \
  --input sample.json --events events.json \
  --db ledger.sqlite --after-batch 1

# 使用种子直接运行
python3 rollout.py run --seed 20261205 --db ledger.sqlite --json-out result.json
```

`run` 输出完整 JSON 裁决；`--json-out` 同时写文件。CLI 退出码：正常裁决为 `0`，输入/文件错误为 `2`，审计发现账目错误或事件计划有分歧为 `1`。

## 输入模型

最小输入如下：

```json
{
  "seed": 42,
  "nodes": [
    {"node_id": "node-a-1", "rack": "rack-A", "online": true}
  ],
  "services": [
    {
      "service_id": "scan-service",
      "old_version": "v1",
      "new_version": "v2",
      "config": {
        "max_unavailable": 2,
        "min_replicas_per_domain": 2,
        "max_pods_per_rack": {"rack-A": 4},
        "min_available_replicas": 4,
        "enforce_available_lower_bound": true
      },
      "replicas": [
        {
          "replica_id": "pod-a-1",
          "node_id": "node-a-1",
          "version": "v1",
          "ready": true
        }
      ]
    }
  ],
  "events": [
    {"seq": 1, "type": "replica_ready", "replica_id": "pod-a-1", "ready": false}
  ]
}
```

兼容常见别名：`maxUnavailable`、`minReplicasPerDomain`、`maxPodsPerRack`、`pods`、`pod_id`、`nodeId` 等。`nodes` 也可写成 `node_id -> rack` 的映射，或使用 `rack_assignments`。`racks` 可显式声明空域。

副本的机架标签解析顺序为：副本显式 `rack/domain` → 节点机架映射。两者都没有时，副本标记为 `missing_rack_label`，进入 `unassignable` 列表，不计入域分布和偏差。

配置语义：

- `max_unavailable`：每批驱逐总数上限，必须至少为 `1`。
- `min_replicas_per_domain`：每域总副本下限；默认同时作为可用副本下限。
- `max_pods_per_rack`：每域总副本容量上限，可为全局整数或 `domain -> cap` 映射。它约束新建副本落点，也用于发现容量违规。
- `enforce_available_lower_bound`：为 `true` 时，驱逐就绪副本还须保证域内 `available >= min_replicas_per_domain`。
- `min_available_replicas`：服务级可用副本目标，不指定时取初始副本数。
- `max_evictions_per_domain`：可选的每域单批驱逐上限，用于额外的机架级节流。

## 分批裁决语义

1. 候选为仍处于旧版本、机架可归属、节点在线的副本；不可归属和离线节点副本会给出独立排除依据。
2. 每域安全空间取 `total - lower_bound`；若启用可用下限，再取 `available - lower_bound` 的约束。候选按“域总副本多、可用副本多、域标识”排序，并在域间轮转；同规模候选按 `replica_id` 稳定排序。
3. 批次最多选 `max_unavailable` 个，候选不足时允许小于上限，绝不为凑数突破域下限。
4. 先移除旧副本并校验驱逐后快照，再新建等量新副本。新副本优先落到在线且未达容量上限的最低负载域，节点选择按当前副本数、节点标识稳定排序。
5. 只要仍有安全候选就继续下一批；当剩余旧副本全部因域下限被排除时，暂停并输出批次号、冲突域、当前总/可用副本、下限和待驱逐副本。已提交批次不回退。
6. 新副本默认 `ready=true`，按 `service/new_version/batch/ordinal` 生成稳定标识。

### 均衡偏差

服务 `s` 的可归属总数记为 `N`，域数记为 `D`，域 `i` 的副本数为 `c_i`。均衡目标为 `N/D`，账目中同时保存精确整数账和展示用浮点账：

```text
sum_absolute_deviation_scaled = Σ |c_i * D - N|
sum_absolute_deviation        = sum_absolute_deviation_scaled / D
target_deviation_i            = (c_i * D - N) / D
max_skew                      = max(c_i) - min(c_i)
```

浮点字段只用于展示，审计以 `scaled` 整数账独立复算。

### 最终校验

`final` 包含：

- `old_version_remaining`：仍停留在旧版本的服务及其副本清单。
- `service_availability_deficits`：服务可用副本低于目标时的缺口。
- `domain_availability_deficits`：具体拓扑域可用副本低于下限时的缺口。
- `version_consistent`：是否已全部切换到新版本。
- `status`：`completed`、`paused`、`partial` 或 `interrupted`。

`paused` 表示存在拓扑下限冲突；`partial` 表示仍有旧副本或可用缺口但归因不是拓扑下限（例如节点离线、机架标签缺失）；`interrupted` 只用于模拟中断、尚未跑完的状态。

## 固定种子与事件

`SplitMix64` 在程序内实现，不依赖 Python `random` 的版本实现。生成器固定产出：

- 机架数、节点数、副本规模和失衡量级；
- 一个刻意偏少且容量饱和的低位机架；
- 节点上线/离线与副本就绪变更事件序列。

同一 seed 的 `sample.json`、裁决 JSON 和暂停账目逐字节一致；不同 seed 会改变副本总数、分布和偏差。

事件类型：

- `node_online`：节点上线，可附带 `rack`；新机架会加入拓扑域注册表。
- `node_offline`：节点下线，域内总副本仍保留，但可用副本下降。
- `replica_ready`：按 `replica_id` 修改就绪状态。

`compare-events` 从 `after_batch` 的已提交状态出发：

1. 用事件计算受影响服务集合。
2. 只对受影响服务重新生成剩余批次；未受影响服务复用基线计划。
3. 从同一检查点执行全量事件重算。
4. 逐批比较 `evictions`，再比较暂停归因；一致输出 `consistent=true`，否则输出首个分歧批次的 `field`、局部值和全量值。

## SQLite 容量账目与续算

账本表：

- `runs`：输入摘要、初始归一化状态、当前状态、最后已提交批次。
- `batches`：每批计划、前后状态、前后分布快照、驱逐/新建计数。
- `evictions`：逐批被驱逐的旧副本；`(run_id, service_id, replica_id)` 唯一，防止重复驱逐。
- `creations`：逐批新副本；同样唯一。
- `snapshots`：可按 SQL 查询的每批前后域分布、容量和偏差账。
- `pauses`：暂停批次、冲突域和候选决策。

每个批次在一个 `BEGIN IMMEDIATE` 事务中写入计划、驱逐、新建、快照、前后状态和 `last_committed_batch`。进程在某批提交后中断时，下一次 `run` 读取最后 `after_state_json`，从 `batch_no + 1` 继续；已提交批次不会重放。唯一约束、状态链和批次号连续性共同防止重复驱逐或漏批。

`audit` 从 `runs.initial_state_json` 开始，按账本驱逐/新建重建状态，逐批：

- 核对 `before_state` 状态链；
- 核对前后域分布快照；
- 用账本域计数独立复算 scaled 偏差；
- 核对 SQLite `snapshots` 查询行与 JSON 快照；
- 核对驱逐对象在驱逐前确实存在且为旧版本，新副本标识不重复。

因此可从任意 `--batch N` 回放并验证第 `1..N` 批账目。

## 验收覆盖

`tests/test_scan_rollout.py` 的 14 个测试覆盖：

- 缺失机架标签不进入域统计，并单独标注；
- `maxUnavailable=1/3` 边界、域下限硬约束和稳定排序；
- 每架容量上限及低位机架无法扩容导致的暂停；
- 可用副本下限对就绪副本驱逐的限制；
- 暂停批次、冲突域、当前副本数、下限和待驱逐清单；
- 独立算术偏差、SQLite 审计回放；
- 同 seed 裁决一致、不同 seed 规模/失衡变化；
- 中断两次提交后续算与不中断逐批一致且无重复驱逐；
- 事件后仅重算受影响服务、局部/全量一致，以及首个分歧字段定位。
