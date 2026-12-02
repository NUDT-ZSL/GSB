# GSB 光谱训练编排内核

本项目是一个本地可运行的事件驱动编排内核。它把成员声明、采集设备台账、设备故障/加入事件和伪样本索引流装载到内存，使用 SQLite 原子检查点保存重组后的成员分配、样本位点、报告历史与检查点版本，并通过 FastAPI 在回环地址提供推进和查询接口。

## 环境

- Linux / WSL Ubuntu
- Python 3.11+
- NumPy、FastAPI、Uvicorn

```bash
python3 -m pip install -r requirements.txt
```

开发测试：

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

## 快速开始

在工作区根目录生成固定种子的输入：

```bash
python3 -m spectral_orchestrator generate --seed 20261203 --out data
```

生成文件：

- `data/members.json`：成员声明
- `data/devices.json`：初始设备台账
- `data/events.json`：按 `logical_time` 排序的设备故障/加入事件
- `data/sample_stream.jsonl`：连续、唯一的伪样本索引流
- `data/config.json`：本次生成实际使用的配置
- `data/manifest.json`：每个输入文件的 SHA-256

同一 `seed` 和全部生成参数会产出逐字节相同的文件。可用 `cmp` 对两个输出目录做验证。

初始化基线并查看分配：

```bash
python3 -m spectral_orchestrator init --data-dir data
```

逐个事件推进：

```bash
python3 -m spectral_orchestrator advance --data-dir data
```

一次跑完并输出续训有效性报告：

```bash
python3 -m spectral_orchestrator simulate --data-dir data
```

启动本地 FastAPI 服务：

```bash
python3 -m spectral_orchestrator serve --data-dir data --host 127.0.0.1 --port 8000
```

SQLite 默认写入 `data/orchestrator.db`，可用 `--db` 或环境变量 `GSB_DB_PATH` 指定。

## 事件语义

每个事件包含：

```json
{
  "event_id": "evt-0001",
  "logical_time": 14,
  "type": "device_join",
  "device_id": "spec-candidate-01",
  "instrument_type": "vis-nir",
  "gpu_capacity_mb": 6144,
  "max_step_samples": 160,
  "steps_after_event": 1
}
```

故障事件使用 `type=device_failure`，只需 `device_id`。一次推进严格按以下顺序执行：

1. 校验请求对应的是下一条事件，记录推进序号。
2. 应用设备故障或候选设备加入。故障设备上的已挂载成员标记为 `failed`，从有效成员集合剔除。
3. 在全部在线设备上按“显存大者优先、最佳适配、稳定 ID 排序”重新分配所有仍有效的成员；放不下的成员进入等待队列。
4. 校验每个在线设备的配额总和不越界。
5. 对账检查点成员集合与重组后有效/活跃/等待成员集合，并校验历史样本区间覆盖到检查点游标。
6. 对账通过后，活跃成员按 `member_id` 顺序消费样本，每个成员每轮消费其 `step_samples` 个连续位点。
7. 新状态、分配、样本区间、报告事件和 SQLite 检查点在同一事务提交。

`steps_after_event` 表示完成本次重组后要执行的训练轮数，缺省为 1。故障成员不参与后续消费；等待成员不参与消费。

## 校验与业务码

所有输入条目都保留合法条目。成员 ID 重复时所有同 ID 条目均拒绝，避免歧义挂载。

| 业务码 | 含义 |
| --- | --- |
| `2001` | 成员 ID 重复 |
| `2002` | 成员采集仪类型不在有效设备台账 |
| `2003` | 成员显存配额超过同类设备最大容量 |
| `2004` | 成员显存配额非正数 |
| `2005` | 成员单步样本量非正数 |
| `2006` | 成员单步样本量超过同类设备最大单步能力 |
| `2007` | 成员 ID 为空或条目格式错误 |
| `2101` | 设备 ID 为空或条目格式错误 |
| `2102` | 设备 ID 重复 |
| `2103` | 设备显存容量无效 |
| `2104` | 设备单步上限无效 |
| `2105` | 设备采集仪类型无效 |
| `3001` | 推进序号或事件 ID 与下一条事件不匹配 |
| `3002` | 事件类型不受支持 |
| `3003` | 故障事件引用未知设备 |
| `3004` | 加入事件对应设备已在线 |
| `3005` | 加入事件缺少设备类型、容量或单步上限 |
| `3006` | 样本流不足以完成本次推进 |
| `3007` | 没有待处理事件 |
| `3008` | 检查点成员集合/样本连续性与重组结果不一致 |
| `4001` | 检查点格式版本不支持 |
| `4002` | 检查点完整性校验失败 |
| `5001` | 输入文件在检查点生成后发生变化 |
| `6001` | HTTP 请求格式错误 |

API 的业务失败返回 HTTP 200，响应体包含整数 `error_code` 和符号名 `error_name`。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/advance` | 推进一条事件；请求体可为空、`{"event_id":"evt-0001"}` 或 `{"expected_sequence":1}` |
| `GET` | `/api/v1/assignments` | 当前成员挂载、样本区间、等待/失效成员、设备剩余配额 |
| `GET` | `/api/v1/validation` | 合法成员与带业务码的拒绝记录 |
| `GET` | `/api/v1/events` | 全部事件及已处理状态 |
| `GET` | `/api/v1/report` | 续训有效性报告 |
| `GET` | `/api/v1/report/export` | 下载 JSON 报告 |
| `GET` | `/api/v1/checkpoints` | 检查点链、校验状态与恢复审计 |
| `GET` | `/api/v1/state` | 分配状态别名 |
| `GET` | `/health` | 服务、当前序号与恢复状态 |

成功推进响应一定包含 `sequence`（与事件列表中的 1-based 序号一致）、`checkpoint` 版本/校验和、分配结果、等待成员和本次训练统计。

示例：

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/advance \
  -H 'content-type: application/json' -d '{}'

curl -s http://127.0.0.1:8000/api/v1/assignments
curl -s http://127.0.0.1:8000/api/v1/report
```

## 样本连续性

- 伪样本流的位置从 `0` 开始严格连续。
- 全局游标只前进不后退；每个成员的消费区间互不重叠。
- 报告中每个事件的 `training.position_start` 必须等于上一事件的 `position_end_exclusive`。
- 所有成员的全部区间排序后必须无缝覆盖 `[0, cursor)`。
- 故障成员保留已消费区间，便于审计，但不再产生新区间。

## 检查点与恢复

SQLite 中包含：

- `checkpoints`：完整快照 JSON、版本、父检查点、SHA-256 和字节数
- `checkpoint_members`：每个检查点的成员状态与样本区间
- `checkpoint_sample_ranges`：逐成员样本区间
- `checkpoint_devices`：逐设备已用和剩余配额
- `checkpoint_reorgs`：每次重组后的成员变化、等待队列和训练统计
- `checkpoint_audit`：恢复时拒绝残缺/不匹配检查点的审计记录

检查点第 `0` 版是初始基线，此后每个事件提交一个递增版本。启动时按版本和父链逐项验签；只有父链、格式版本、payload 字节数、SHA-256 和内部版本全部匹配才接受。最新检查点残缺时整体回退到上一个完整版本，删除其后的不可达版本并重建投影表；回退后的游标来自完整快照，因此不会重复消费已提交样本。

故障注入用于验证事务边界：

```bash
GSB_FAILPOINT=checkpoint_before_commit \
python3 -m spectral_orchestrator advance --data-dir data
```

- `before_checkpoint_write`：写检查点前退出
- `checkpoint_before_commit`：检查点行和投影已写入事务但未提交时退出，重启后回滚
- `checkpoint_after_commit`：事务已提交后退出，重启后接受新检查点

这些故障点使用 `os._exit(86)` 强制终止进程。SQLite 使用 WAL 和 `synchronous=FULL`。

## 报告复算

报告中的 `stats` 可由 `events` 逐项复算：

- `effective_training_steps = sum(event.training.member_steps)`
- `training_rounds = sum(event.training.rounds_completed)`
- `samples_consumed_total = sum(event.training.samples_consumed)`
- `final_cursor = sum(event.training.position_end_exclusive - position_start)`
- `removed_members_total = sum(len(event.removed_members))`
- `migrated_members_total = sum(kind=device_migration)`
- `remounted_members_total = sum(kind=waiting_to_assigned)`
- `event_count = len(events)`

报告顶层 `continuation_valid` 与 `verification.all_passed` 表示全部复算和连续性检查通过。`verification.checks` 同时验证事件游标链、样本区间全量覆盖、逐设备配额安全和每个事件均有对应检查点版本。
