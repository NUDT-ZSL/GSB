# 内部域名切换裁决内核（DNS Cutover Kernel）

一套可在同一发布工程上反复运行的本地裁决内核，用于在闸口终端接入域名从旧版本后端
切换到新版本后端的窗口内，回答四件事：

1. 哪些终端已经用上新解析、哪些仍被本地缓存钉在旧 IP；
2. 每个到达请求应复用旧连接、复用新连接还是新建到新后端；
3. 旧后端按权重计划如何逐步排空、何时可安全下线；
4. 滞留连接比例过高时是否回滚，以及回滚后的恢复序列。

全程只使用逻辑时刻（logical tick）与本地数据结构，**不连接真实 DNS 或后端服务**。

## 环境与依赖

- Linux（WSL Ubuntu），Python 3.10+（开发环境为 Python 3.14）
- 仅依赖 Python 标准库（含 `sqlite3`）与 Flask

```bash
python -m pip install -r requirements.txt
```

## 目录结构

```
dns_cutover/
  rng.py          固定种子 LCG/FNV 随机源，保证逐字段可复现
  models.py       数据模型常量与工程结构校验
  generator.py    固定种子工程生成器（事件/TTL/权重/缓存/连接池/请求/排空参数）
  resolution.py   终端解析版本映射、缓存失效与矛盾识别（要求 1）
  simulator.py    逐请求连接状态机，cutover / baseline 两模式共用（要求 2、8）
  drain.py        排空时序、滞留清单、代价评估与回滚判定（要求 3、4、5）
  baseline.py     无切换基准与连接轨迹比对（要求 8）
  engine.py       编排一次完整推演，输出全部结论
  storage.py      SQLite 工程/运行/审计登记记录（要求 7）
  service.py      无状态服务辅助
  app.py          Flask 应用与 HTTP 接口
  cli.py          命令行入口
run.py            python run.py 启动本地服务
projects/         样本发布工程（含回滚 / 不回滚两个对照样本）
artifacts/        最近一次推演结果
tests/            pytest 用例（24 个）
```

## 快速开始

命令行：

```bash
# 1) 固定种子生成工程（同 seed+params 逐字段一致）
python -m dns_cutover.cli generate --seed 42 --out projects/sample_project.json

# 2) 执行完整裁决并写入 SQLite，结果同时落 artifacts/
python -m dns_cutover.cli run --project projects/sample_project.json \
    --db instance/cutover_audit.db --out artifacts/last_run.json

# 3) 启动本地 Flask 服务（默认 127.0.0.1:5000）
python run.py
# 或
python -m dns_cutover.cli serve --db instance/cutover_audit.db --port 5000
```

## 业务要求与实现对照

### 1. 终端解析版本映射（`resolution.py`）

对每个终端依据 `last_resolve_time + cached_ttl` 计算缓存失效时刻
`cache_expire_time`，并结合切换事件时刻给出 `first_new_resolution_time`
（= `max(切换时刻, 缓存失效时刻)`）。以下终端会被独立标注：

- `cache_missing`：缓存状态缺失，切换时刻即可用新解析；
- `time_contradiction`：时刻矛盾，例如新版本事件发布前就缓存了 `new`、
  或解析时刻晚于快照时刻；
- 缓存已过期（`expired` 或失效时刻不晚于快照）在快照时刻即按新解析处理。

终端原始 `effective_time` 作为独立字段保留在工程与映射结果中，供核对。

### 2. 逐请求转发判定（`simulator.py`）

按到达时刻推进请求，先结算已完成请求、回收空闲超时连接，再依据终端当前生效版本、
连接远端 IP/协议、`active_requests`、`max_concurrency`、`idle_timeout` 判定：

- `reuse_old` / `reuse_new`：同版本侧、协议匹配且有并发余量的连接可复用；
- `new_connection_new`：解析已切到新版本，新建到新后端（按权重确定性选实例）；
- `new_connection_old`：仍在旧解析侧但无可用旧连接时，在旧后端新建。

每条决策都带 `chosen_connection_id`、`basis`（命中规则与字段取值）和
`pool_snapshot_before_decision`（决策前连接池快照），可完整回溯。

### 3. 旧后端排空时序（`drain.py`）

对每个旧后端按 `weight_schedule` 逐步（`step_seconds`）输出：

- `retained_weight` 保留权重；
- `expected_active_connections` / `expected_idle_connections` / `total_connections`；
- `waiting_queue_requests` 与 `not_on_new_backend_requests`；
- `count_source` 说明连接数如何由各连接的请求结束时刻与空闲超时解析得到；
- `estimated_completion_time` 与是否满足 `timeout_seconds` 约束。

### 4. 滞留连接清单与代价（`drain.py`）

在排空超时时刻仍为 `active` 或 `idle` 保持的连接进入滞留清单，逐项给出所属终端、
关联的未完成请求（含快照在途请求的合成标识）、保持时长、是否违反
`max_idle_hold`，以及强制断开的 `forced_disconnect_cost`（`severity` 与重试请求数）。

### 5. 回滚判定与恢复序列（`drain.py`）

按后端计算滞留占初始连接比 `stranded_ratio`、未完成请求数与连接保持约束，
任一阈值越界即触发回滚。输出含终端与连接证据，并给出有序恢复序列：
恢复旧 DNS 记录 → 反向恢复旧后端权重并将新后端权重置 0 → 引导滞留终端重试。

### 6. 固定种子生成器（`generator.py` + `rng.py`）

使用自带 64 位 LCG（不依赖全局 `random`），按实体派生独立随机流。
同一 `seed + params` 重复生成的工程逐字段相等；终端 `effective_time` 独立保留。
样本固定包含缺失、时刻矛盾、过期三类异常终端，并注入跨超时点的长请求以覆盖活跃滞留。

### 7. SQLite 可筛选审计（`storage.py`）

每次推演写入 `resolution` / `request_decision` / `drain_step` / `stranded` /
`rollback` 五类登记记录，每条都含判定依据、命中的缓存/连接状态与逻辑时刻，
支持按 `terminal_id`、`backend_id`、`stage` 筛选，可回溯“某终端为何被判滞留”
与“某排空步连接数来源”。

### 8. 无切换基准与轨迹比对（`baseline.py`）

`baseline` 模式不插入任何切换，所有请求固定走旧解析，仅由空闲超时与请求序列演化。
比对网格中：

- 排空窗口前只核对快照连接，两侧必须一致（`pre_window_snapshot_consistent`）；
- 窗口内比较全部旧后端连接，偏离只允许出现在排空步骤
  （`divergence_only_in_drain_steps`），并输出 `first_divergence` 的时刻与两侧连接数。

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查 |
| POST | `/api/projects/sample` | 按 `seed`/`params` 生成样本工程 |
| POST | `/api/projects` | 提交工程并触发完整推演，返回 `run_id` 与摘要 |
| GET | `/api/projects` | 已提交工程列表 |
| GET | `/api/runs?project_id=` | 推演运行列表 |
| GET | `/api/runs/<run_id>?section=` | 取整份结果或单个区段 |
| GET | `/api/runs/<run_id>/audit` | 审计登记，支持 `stage/terminal_id/backend_id` 筛选 |

`section` 取值：`resolution`、`decisions`、`drain`、`stranded`、`rollback`、
`baseline`、`lifecycle`、`summary`。

```bash
curl -s http://127.0.0.1:5000/api/runs/<run_id>/audit?stage=stranded
curl -s "http://127.0.0.1:5000/api/runs/<run_id>/audit?terminal_id=t-01"
```

## 测试

```bash
python -m pytest -q
```

覆盖生成确定性、解析异常识别、四类转发决策、活跃/空闲滞留、回滚证据与恢复序列、
基准轨迹约束，以及 Flask/SQLite 审计筛选与错误码。

## 样本

- `projects/sample_project.json`：默认种子 42，含活跃与空闲滞留，触发回滚；
- `projects/sample_project_no_rollback.json`：种子 7 与宽超时参数，连接自然排空、
  不触发回滚，作为安全下线对照。
