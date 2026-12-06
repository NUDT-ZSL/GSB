# HTTP/3 连接迁移与分片续传分析

本项目使用 Python 3 标准库实现一套可复现的 HTTP/3 连接迁移分析流水线：
确定性生成样本、严格装载校验、逻辑时钟状态机、路径验证裁决、流续传分类、
产物账目汇总、SQLite 断点恢复，以及独立参考状态机验收。

## 快速运行

```bash
cd h3_migration_resume
bash run.sh
```

`run.sh` 会固定使用种子 `20261207` 完成生成、校验、分析、参考验收和全部单元测试。
也可以分步运行：

```bash
export PYTHONPATH=src

python3 -m h3_resume.cli generate --seed 20261207 \
  --out samples/deterministic-seed-20261207

python3 -m h3_resume.cli validate \
  --input samples/deterministic-seed-20261207

python3 -m h3_resume.cli analyze \
  --input samples/deterministic-seed-20261207 \
  --output output/deterministic-seed-20261207

python3 -m h3_resume.cli verify \
  --input samples/deterministic-seed-20261207 \
  --output output/deterministic-seed-20261207

python3 -m unittest discover -s tests -v
```

不设置 `PYTHONPATH` 时，也可以直接使用根目录入口：

```bash
python3 main.py verify \
  --input samples/deterministic-seed-20261207 \
  --output output/deterministic-seed-20261207
```

恢复与装载错误演示：

```bash
bash scripts/recovery_demo.sh
bash scripts/check_loader_errors.sh
```

## 目录结构

```text
h3_migration_resume/
├── main.py                         # 无 PYTHONPATH 时的命令入口
├── run.sh                          # 一键生成、分析、验收、测试
├── requirements.txt                # 仅标准库说明
├── src/h3_resume/
│   ├── generator.py                # 固定种子场景生成器与三类人工样本
│   ├── loader.py                   # 多文件解析、跨引用和越界校验
│   ├── domain.py                   # 状态、原因码、默认配置和 ID 规则
│   ├── adjudicator.py              # challenge/response 裁决与超时
│   ├── state_machine.py            # 按逻辑时刻推进的主状态机
│   ├── accounting.py               # 产物续传账目和运维信号
│   ├── store.py                    # SQLite 提交点和恢复存储
│   ├── reference.py                # 独立参考状态机与逐项比对
│   ├── verifier.py                 # 验收报告和人工样本检查
│   ├── pipeline.py                 # 装载、分析、持久化串联
│   └── cli.py                      # 命令行
├── samples/deterministic-seed-20261207/
│   ├── config.json
│   ├── artifacts.json
│   ├── connections.json
│   ├── events.jsonl
│   ├── streams.json
│   ├── validations.json
│   ├── expected.json               # 生成器内嵌真值
│   └── manual_cases/               # 三类独立人工样本
├── output/deterministic-seed-20261207/
│   ├── migration_trajectory.json
│   ├── stream_decisions.json
│   ├── artifact_accounts.json
│   ├── analysis_summary.json
│   ├── verification_report.json
│   ├── store_snapshot.json
│   └── state/h3_resume.sqlite3
├── tests/
│   ├── test_acceptance.py
│   └── fixtures/invalid_bundle/
└── scripts/
```

## 输入数据契约

样本目录包含以下 JSON/JSONL 文件：

- `config.json`：`validation_timeout_ms`、`logical_horizon_ms` 和迁移策略。
- `artifacts.json`：产物大小、分片 `index`、`start`、`end`、`length`。
- `connections.json`：连接 ID、初始路径 `local_address/remote_address/local_nic`、
  HTTP/3 会话参数。
- `events.jsonl`：`address_change` 地址变更和可选 `stream_progress` 字节观察。
- `streams.json`：请求流 ID、所属连接、产物、分片引用、流状态、`sent_bytes`、
  `acked_bytes`、`opened_at_ms`。
- `validations.json`：每次地址变更对应的 challenge、响应时刻、回显 token、
  响应路径和样本裁决。
- `expected.json`：生成器同时写入的期望分类、续传偏移和中断原因。

装载器会校验：

- 连接 ID、流 ID、产物 ID、分片 ID 的非空与字符规则。
- 重复连接 ID、重复流 ID、重复事件/变更/验证 ID。
- 事件、流、验证样本指向未声明连接。
- 流引用的产物或分片不存在。
- `shard_index` 越界、分片范围超过产物大小、字节数超过分片长度。
- `acked_bytes > sent_bytes`、验证响应早于挑战、配置非法等问题。

所有装载错误都包含 `code`、`conn_id`、`stream_id`、`artifact_id` 和 `field_path`。
例如 `tests/fixtures/invalid_bundle` 同时覆盖：

- `event_connection_not_declared`：`events.jsonl[1].connection_id`，`conn_id=conn-missing`。
- `duplicate_stream_id`：`streams.json[1].stream_id`，`conn_id=conn-bad`、`stream_id=str-dup`。
- `shard_out_of_bounds`：`streams.json[1].shard_index`，`artifact_id=art-x`。

运行 `bash scripts/check_loader_errors.sh` 可看到 JSON 错误输出和退出码 `2`。

## 确定性与顺序无关

生成器使用 `random.Random(seed)` 构造地址、票据和场景变化，不读取当前时间，
也不依赖外部输入顺序。JSON 报告使用排序键和固定缩进，JSONL 使用规范序列化。
同一 seed 重复生成的全部文件字节级一致，已由
`tests/test_acceptance.py::DeterminismTests` 覆盖。

`generate --shuffle-events` 会用另一个由 seed 派生的确定性随机序列打乱
`events.jsonl` 行序。装载器按
`(logical_time, 事件类型, sequence, connection_id, change_id)` 排序，
并把原始行号排除在指纹之外；因此乱序事件得到相同指纹、迁移轨迹、流裁决和账目。

## 状态机与裁决矩阵

每个连接按逻辑时刻处理地址变更、流字节观察、验证响应、超时截止和逻辑 horizon。
地址变更产生一条迁移记录，包含：

- `migration_id`、`seq`、`change_id`、`logical_time`。
- `trigger=client_address_change` 和 `cause`（如 `nic_switch`、`nat_rebind`）。
- 新旧路径。
- 完整 `session_parameters` 快照。
- 迁移时刻每个已打开流的 `sent_bytes/acked_bytes/state` 快照。
- 路径验证挑战、截止时刻、响应裁决和原因码。

验证状态分为：

| 状态 | 含义 | 流处理 |
| --- | --- | --- |
| `validating` | 挑战已发出，在 horizon 或超时前没有终局响应 | 既有未完成流列为 `pending`；验证窗口内新建流默认按策略拒绝 |
| `passed` | 时限、token 回显、响应路径均通过 | 状态允许的未完成流可直接续传 |
| `timeout` | 样本标记超时或超过 `challenge_time + timeout_ms` | 超时单独标记；完整确认流仍为 `complete`，其余未完成流按验证超时中断 |
| `failed` | 样本无效、token 不匹配或响应路径不匹配 | 状态允许的未完成流按验证失败中断 |

流裁决优先级为：

1. `acked_bytes >= shard.length`：`complete`，即使路径验证超时或失败。
2. 流在验证窗口内新建且配置禁止验证期发新流：`interrupted`，
   原因 `stream_state_not_allowed`，明细 `new_stream_during_validation`。
3. 流状态属于 `reset/canceled/closed/stopped` 等不允许状态：
   `interrupted`，原因 `stream_state_not_allowed`。
4. 连接没有地址迁移且初始路径可用：未完成允许流为 `resumable`。
5. 以最后一次迁移的验证状态裁决：
   - `passed`：`resumable`。
   - `validating`：`pending`，不是中断。
   - `timeout`：`interrupted`，原因 `path_validation_timeout`。
   - `failed`：`interrupted`，原因 `path_validation_failed`。

续传起点采用“已确认字节是分片内连续前缀”的约定：

- 分片内偏移：`resume_offset_bytes = acked_bytes`。
- 产物绝对偏移：`resume_absolute_bytes = shard.start + acked_bytes`。

验证中允许既有流继续接收和确认字节，但不允许通过新请求流绕过路径验证；
若运维显式把 `config.policy.allow_new_streams_while_validating` 改为 `true`，
验证窗口内的新流不会被策略拒绝，而是继续等待验证终局。

## 产物续传账目

`artifact_accounts.json` 按产物汇总：

- `catalog_shard_count`、`tracked_stream_count`。
- `completed_shard_count`、`resumable_shard_count`、`pending_shard_count`、
  `interrupted_shard_count`。
- `restart_task_count` 和 `restart_tasks` 明细。
- `confirmed_bytes_total` 以及按完成、可续传、待定、重启保留分类的字节量。
- `restart_reason_counts`：验证失败、验证超时、流状态不允许。
- `new_stream_policy_rejection_count`。
- `operational_recommendation`：区分“提高验证超时/排查探测”和
  “排队或放宽验证期新发流限制”两类信号。

当前固定种子主数据集的结果为：6 个连接、6 次迁移、17 条流；
5 个分片可直接续传，6 个分片已完整确认，6 个分片需要重新发起任务；
总已确认字节 `164816`，其中重启任务保留的已确认字节为 `28596`。
主数据集包含验证通过、多次迁移保持字节、验证超时且分片完整、验证失败、
流状态异常和验证期新发流等场景。三个边界人工样本位于
`samples/deterministic-seed-20261207/manual_cases/`，并单独验收。

## 持久化与强制终止恢复

默认在 `output/<dataset>/state/h3_resume.sqlite3` 使用 SQLite 持久化：

- `runs`：按规范输入指纹生成 `run_id`，保存配置和运行状态。
- `migrations`：每次迁移创建或裁决更新后立即事务提交，主键为 `(run_id, migration_id)`。
- `connections`：连接分析完成后在一个事务中写入完整检查点和该连接全部流裁决。
- `stream_verdicts`：逐流保存最终裁决。
- `artifact_accounts`：保存产物账目。

报告文件通过临时文件、`fsync` 和 `os.replace` 原子替换。再次启动同一输入和
状态目录时，已 `completed` 的连接直接从检查点装载并跳过；未完成连接会幂等重放，
迁移表主键保证不会产生重复迁移。

`scripts/recovery_demo.sh` 会在第一条迁移记录提交后发送 `SIGKILL`，
确认退出码为 `137`、崩溃库中只有 1 条迁移且没有完成连接，然后重启并核对
最终仍为 6 条迁移、17 条流裁决、6 个完成连接。
`tests/test_acceptance.py::CrashRecoveryTests` 也用子进程真实执行该恢复路径。

## 独立参考状态机与验收

`src/h3_resume/reference.py` 不调用主状态机和裁决器，而是独立重建事件链、
验证结果、迁移快照和流分类。`verify` 会：

1. 逐连接核对迁移 ID、顺序、时刻、触因、新旧路径、会话参数和逐流字节快照。
2. 逐流核对 `decision`、续传偏移、`reason_code` 和中断原因。
3. 与 `expected.json` 的生成器真值核对。
4. 用账目模块从流裁决重新计算 `artifact_accounts.json` 并逐字比较。
5. 检查三类人工样本。

若不一致，`verification_report.json` 的 `reference_check.first_mismatch`
会输出首个 `connection_id`、`migration_id` 或 `stream_id`、`field_path`、
期望值、实际值和判定依据。`ReferenceMismatchTests` 会故意篡改续传偏移，
验证报告能定位到 `conn-0001/str-1001/resume_offset_bytes`。

三类人工样本的预期分类：

| 样本目录 | 流 | 预期结果 |
| --- | --- | --- |
| `manual-pass` | `str-mp-1` | `resumable`，偏移 `4242`，原因 `validation_passed_resume` |
| `manual-timeout-complete` | `str-mtc-1` | `complete`，原因 `fully_acknowledged`；验证超时不把完整分片判为中断 |
| `manual-validating-new` | `str-mvn-existing` | `pending`，原因 `awaiting_path_validation` |
| `manual-validating-new` | `str-mvn-new` | `interrupted`，原因 `stream_state_not_allowed`，明细 `new_stream_during_validation` |

最终验收命令的当前输出为 `PASS`，参考核对 `0` 个不一致，内嵌真值 `17/17`，
账目复算一致，三类人工样本全部正确。

## 设计约定

- 仅依赖 Python 3.10+ 标准库；开发验证环境为 Python 3.14。
- 所有逻辑时刻使用毫秒整数，排序和超时计算不依赖墙钟。
- 生成器不写当前时间，保证同一种子输出字节级稳定。
- 多个迁移的完整轨迹全部保留；最终流裁决以该连接最后一次迁移的当前验证阶段为准，
  历史失败仍可在轨迹和报告中审计。
- 已确认字节按累计连续前缀解释；若真实 QUIC/HTTP3 实现使用非连续 ACK 区间，
  可在 `loader.py` 和状态机中扩展区间模型，而不影响装载、持久化和验收框架。
