# 夜间红外相机模型分片装载内核

本项目是一个纯本机、确定性的 Python 装载内核：用固定种子生成夜间红外相机批处理请求、新版模型分片清单和显存租约，逐逻辑时刻模拟分片拓扑装载、影子副本预热、显存账本、原子版本切换、饥饿告警、失败回滚与续排。不需要 GPU、外部服务或真实红外照片；数值核算使用 NumPy。

题面原文已存档于 `docs/TASK_PROMPT.md`。

## 快速运行

环境要求：Python 3.10+（已在 WSL Ubuntu 的 Python 3.14.4 + NumPy 2.5.5 验证）。

```bash
# 安装/确认 NumPy（当前环境已安装时会直接通过）
bash scripts/setup_env.sh

# 一键生成样本、运行全部关键场景、独立校验和单元测试
./run.sh

# 或使用可执行入口
./bin/wildlife-loader check-env
./bin/wildlife-loader generate --seed 20261203
./bin/wildlife-loader run --case samples/night-seed-20261203/case.json
```

也可以使用源码入口：

```bash
PYTHONPATH=src python3 main.py --help
PYTHONPATH=src python3 -m wildlife_loader --help
```

`run.sh` 会生成：

- `samples/night-seed-20261203/case.json`：完整用例。
- `samples/night-seed-20261203/manifest.json`：分片清单。
- `samples/night-seed-20261203/requests.json`：批处理请求序列。
- `samples/night-seed-20261203/memory_lease.json`：显存租约。
- `results/*.json`：正常、三态显存临界、装载失败、校验失败、恢复和非法清单结果。

## 样本生成参数

```bash
./bin/wildlife-loader generate \
  --seed 20261203 \
  --shard-count 8 \
  --batch-count 14 \
  --out-dir samples/night-seed-20261203
```

参数说明：

- `--seed`：固定种子，默认 `20261203`；生成器使用 `random.Random(seed)`，同参数多次生成逐字节一致。
- `--shard-count`：分片数量，默认 `8`，至少 `1`。
- `--batch-count`：红外照片批次数，默认 `14`，可为 `0`。
- `--out-dir`：输出目录，默认 `samples/night-seed-<seed>`。
- `--inject`、`--boundary`、`--fail-shard`：生成时也可直接构造异常用例；更常用的是在 `run` 时注入，避免改写基础样本。

生成的逻辑时间单位是 `tick`：

- 分片装载耗时：`max(1, ceil(size_bytes / load_bytes_per_tick))`，默认装载速率为 `2 MiB/tick`。
- 批次推理耗时：`max(1, ceil(photo_count / inference_photos_per_tick))`，默认每 `tick` 处理 `4` 张照片。
- 每照片推理工作区默认 `128 KiB`，在批次开始时预占、完成时释放；它会进入同一显存账本。

## 输入 Schema

完整 `case.json` 的核心结构：

```json
{
  "schema": "wildlife-loader/case/v1",
  "seed": 20261203,
  "memory_lease": {
    "capacity_bytes": 67895296,
    "old_version_id": "wildlife-v1-day",
    "old_version_bytes": 14221312,
    "load_bytes_per_tick": 2097152,
    "inference_photos_per_tick": 4,
    "workspace_bytes_per_photo": 131072,
    "accounting_scope": "full_gpu",
    "release_events": []
  },
  "shards": [
    {
      "shard_id": "SH-001",
      "size_bytes": 1572864,
      "dependencies": [],
      "tensor": "vision.encoder",
      "version_id": "wildlife-v2-night"
    }
  ],
  "requests": [
    {
      "batch_id": "B-001",
      "arrival_time": 3,
      "max_latency_ticks": 24,
      "photo_count": 8,
      "workspace_bytes": 1048576
    }
  ]
}
```

字段约束：

- `shards[].shard_id`：非空且唯一。
- `shards[].size_bytes`：非负整数；负数返回字段级错误。
- `shards[].dependencies`：前驱分片 ID 数组；引用不存在、重复 ID 或依赖成环都会拒绝整份输入。
- `shards[].tensor`：分片所属参数张量。
- `requests[].batch_id`：非空且唯一。
- `requests[].arrival_time`：非负逻辑时刻。
- `requests[].max_latency_ticks`：正整数；批次完成延迟超过 `arrival_time + max_latency_ticks` 时产生饥饿告警。

也可以分别传入三个文件：

```bash
./bin/wildlife-loader run \
  --manifest samples/night-seed-20261203/manifest.json \
  --requests samples/night-seed-20261203/requests.json \
  --lease samples/night-seed-20261203/memory_lease.json \
  --output results/custom.json
```

## 异常注入

所有注入只修改进程内用例字典，不修改源码或样本文件。

| 参数 | 行为 | 典型结果 |
| --- | --- | --- |
| `--inject cycle` | 把生成清单改成依赖环 | JSON 字段错误，退出码 `2`，不进入装载 |
| `--inject missing-dependency` | 增加不存在的前驱 | JSON 字段错误，业务码 `1104`，退出码 `2` |
| `--inject load-failure` | 指定分片装载失败 | 释放该片预留，记录回滚点和重排计划 |
| `--inject verify-failure` | 指定分片预热校验失败 | 失效并释放该片，记录回滚点和重排计划 |
| `--inject memory-boundary --boundary exact` | 容量=新旧并存字节 | 全部装载并原子切换 |
| `--inject memory-boundary --boundary minus-one` | 容量=并存字节-1 | 下一片 `1` 字节阻断，不发布指针 |
| `--inject memory-boundary --boundary shadow-only` | 容量=影子全部分片字节 | 全部预热，但发布门拒绝，不切换 |

失败分片可用 `--fail-shard SH-001` 指定；缺省选择拓扑顺序第 `4` 片，以便默认样本同时具有“已有部分就绪”的回退点。

```bash
# 部分分片就绪后的失败回滚
./bin/wildlife-loader run --case samples/night-seed-20261203/case.json \
  --inject load-failure --output results/load-failure.json

# 回滚后执行重排：保留就绪分片，只重试失效片和剩余片
./bin/wildlife-loader run --case samples/night-seed-20261203/case.json \
  --inject load-failure --recover --output results/load-recover.json

# 三种显存临界矩阵
./bin/wildlife-loader boundary --seed 20261203 --output results/boundary-matrix.json
```

## 确定性调度规则

1. 用 Kahn 拓扑推导依赖次序。
2. 每轮可装集合按 `size_bytes` 降序、`shard_id` 升序选择唯一分片；运行时遇到内存阻断时保持队首阻断片，余量释放后从同一分片继续。
3. 装载 worker 与推理 worker 是两个确定性逻辑流水线；批次按截止时间最早优先（EDF），同截止时间按到达时刻、批号排序。
4. 分片开始时按 `size_bytes` 预占影子显存；成功后持续驻留，失败或校验失败立即释放。
5. 只有全部分片 `ready` 才在一个逻辑时刻执行指针替换；替换前的旧版本和全部新分片构成并存窗口。
6. 同一逻辑 tick 内先接纳到达请求，再执行原子切换，因此 `arrival_time <= switch_time` 的请求归旧版本；切换后到达的请求归新版本。推理开始时固定版本，在途批次不会换版。
7. 若装载失败且无就绪影子分片，状态为 `ABANDONED_SWITCH_NO_SHADOW`，旧版本继续服务；若已有就绪分片，状态为 `ROLLED_BACK_OLD_PARTIAL`，回滚记录包含 `fallback_point.ready_shard_ids` 与 `invalidated_shard_ids`，恢复计划不会把就绪且未失效分片列入重装顺序。

## 显存临界的三态核算

默认种子 `20261203` 的关键字节数为：

- 旧版本常驻：`14,221,312` 字节。
- 新影子分片总和：`51,183,616` 字节。
- 新旧并存需求：`65,404,928` 字节。

| 构造 | 容量 | 内核判定 | 账本结果 |
| --- | ---: | --- | --- |
| `exact` | `65,404,928` | `SWITCHED` | 临界注入关闭批次工作区，峰值恰为并存字节，切换 1 次 |
| `minus-one` | `65,404,927` | `BLOCKED_MEMORY` | 前 7 片就绪后阻断 `SH-007`：需要 `6,029,312`，余量 `6,029,311`，缺口 `1`；无切换 |
| `shadow-only` | `51,183,616` | `PUBLISH_BLOCKED_SHADOW_READY` | 8 片全部预热，峰值 `51,183,616`；发布门需要并存 `65,404,928`，缺口 `14,221,312`；指针不变 |

`shadow-only` 是人工构造的“仅授予影子租约”临界输入：`memory_lease.accounting_scope="shadow_lease"` 时，逐时刻账本核算影子分片租约；原子发布门另算旧版本+新分片的并存窗口。`full_gpu` 则从 `t=0` 起把旧版本计入总显存账本。两种口径都由独立重算器按时间区间复算。

## JSON 结果与退出码

`run` 的主要字段：

- `status` / `business_code`：内核裁决状态和整数业务码。
- `parsed_view` / `parsed_view_sha256`：规范化解析视图及其哈希。
- `schedule.topological_order`：唯一拓扑顺序。
- `schedule.shard_events`：每片大小、依赖、计划次序、状态、尝试次数、开始/完成时刻和耗时。
- `schedule.timeline`：到达、启动、完成、阻断、释放、切换、回滚等有序事件。
- `memory_ledger.snapshots`：每个事件逻辑时刻的驻留分片、分配明细、已用、余量和峰值。
- `memory_ledger.tick_ledger.snapshots`：展开到每个整数 tick 的重算账本。
- `batches`：每批到达、截止、开始、完成、延迟、是否满足上限和唯一 `used_version_id`。
- `version_events`：切换时刻、前后版本、并存字节、新旧批号边界。
- `rollback_records`：回退点、就绪集合、失效分片和影响下游。
- `recovery_plan`：保留分片、重排顺序和动作。
- `block_points` / `publish_block`：超限阻断点或发布门阻断。
- `incidents` / `starvation_warnings`：异常与饥饿告警。
- `reference_check`：独立参考重算结论。

退出码：

| 码 | 含义 |
| --- | --- |
| `0` | 命令成功；有效输入的模拟结果可以是切换、受控回滚或阻断，具体看 JSON `status` |
| `2` | 清单/请求字段校验失败，JSON 含整数业务码和 `field_errors` |
| `3` | 输入文件、JSON 或命令参数值错误 |
| `4` | 内核内部错误 |
| `5` | 独立参考重算发现不一致 |
| `6` | `--strict-outcome` 下最终状态不是 `SWITCHED` 或 `RECOVERED_SWITCHED` |

非法清单错误示例业务码：`1102` 负尺寸、`1103` 重复 ID、`1104` 前驱缺失、`1105` 依赖成环、`1106` 租约非法、`1107` 请求非法。

## 独立校验与测试

```bash
# 对已有 case 和 run 结果做独立区间重算
./bin/wildlife-loader verify \
  --case samples/night-seed-20261203/case.json \
  --result results/normal.json

# 15 个单元/集成测试
PYTHONPATH=src python3 -m unittest discover -s tests -v

# 两次生成和两次运行的字节级一致性
bash scripts/check_determinism.sh

# 批量复核 results/ 下所有完整运行产物
python3 scripts/verify_results.py
```

独立参考器位于 `src/wildlife_loader/reference.py`。它不读取内核运行时状态，而是从分片尝试区间、批次区间、租约释放事件反向重建每个时刻的占用与驻留集合，并核对：

- 拓扑顺序和分片启动前缀；
- 分片耗时与依赖先完成关系；
- 事件快照与逐 tick 账本；
- NumPy 峰值审计；
- 每批版本归属、延迟和告警；
- 切换时刻与批号边界；
- 显存阻断算式；
- 回滚集合和重排保留规则；
- 同一批次时间线中只有一个版本。

当前 `./run.sh` 的正常、三态边界、失败/恢复场景均通过参考校验；15 个测试全部通过。

## 目录结构

```text
src/wildlife_loader/
  codes.py          # 整数业务码与退出码
  canonical.py      # 稳定 JSON、指纹、NumPy 字节核算
  errors.py         # 字段级校验异常
  model.py          # 用例数据模型
  validation.py     # 解析、字段校验、环检测、唯一拓扑排序
  generator.py      # 固定种子样本与 CLI 注入变换
  ledger.py         # 显存分配、释放、峰值与快照
  engine.py         # 确定性事件内核、调度、发布、回滚、恢复
  reference.py      # 独立区间重算参考器与 tick 账本
  cli.py            # generate/run/boundary/verify/check-env
tests/test_kernel.py
scripts/setup_env.sh
scripts/check_determinism.sh
scripts/verify_results.py
bin/wildlife-loader
main.py
run.sh
```
