# 铁路调度压测链路与影子隔离

这是一个可直接在 Linux / WSL Ubuntu 上运行的本地调度压测工程，仅使用 Python 3 标准库：

```text
受理入口 ingress :18080
   -> 列车运行图 timetable :18081
   -> 检修计划 maintenance :18082
   -> 调度记录写入 dispatch_writer :18083
   -> 指标汇总 metrics :18084
```

五个服务各自运行在独立 Python 进程中，通过 `127.0.0.1` 上的 HTTP + JSON 调用。服务调用顺序来自 `config/topology.json`，数据源路由来自 `config/routing_rules.json`，调用代码中不写死下游服务。

## 快速开始

要求 Python 3.10+、Linux（当前验证环境为 Python 3.14 / WSL Ubuntu）。

```bash
# 1. 创建生产库、影子库、批次账本目录，并校验路由规则
python3 scripts/init_environment.py --reset

# 2. 启动五个独立服务进程
python3 scripts/start_services.py start

# 3. 用固定种子生成请求流
python3 scripts/generate_samples.py --count 48

# 4. 发起批次，结束后自动汇总指标并执行只读污染审计
python3 scripts/run_batch.py --sample-file data/samples.json

# 5. 查看进程和续跑状态
python3 scripts/start_services.py status
```

也可以直接使用 Makefile：

```bash
make reset start sample batch
make status
make stop
```

端口在 `config/topology.json` 中配置，默认是 `18080` 到 `18084`。启动前会校验：

- 两个 SQLite 文件存在且生产/影子物理路径不同；
- 三张业务表在双库中存在，且结构一致；
- 每条路由规则的服务、操作、匹配字段、匹配运算符合法；
- 每条规则的目标数据库和目标表真实存在；
- 服务依赖无环、端口不重复、所有服务都在入口链路上。

任一校验失败都会拒绝启动，错误信息包含文件、规则 ID、字段或目标表。

## 目录

```text
config/app.json            环境、账本、数据库、压力标识和样本种子
config/topology.json       服务端口、入口和下游依赖
config/routing_rules.json  生产/影子库表路由规则
db/schema.sql              生产库与影子库共用的表结构
railway_sre/               服务运行时、染色、账本、路由、审计、指标
scripts/                   初始化、样本、批次、审计、服务启停
tests/                     核心单元测试与完整端到端验收
data/                      运行期 SQLite、JSONL 账本、日志
reports/                   指标报告与污染审计报告
```

## 染色协议

入口识别以下请求头，缺失时按固定顺序读取 JSON 请求体或 `trace.dye`：

- `X-Load-Test: 1`：声明这是压测请求；
- `X-Stress-Batch`：压测批次号；
- `X-Stress-Seq`：批次内请求序号；
- `X-Business-Request-Id`：原始业务请求号；
- `X-Stress-Expected`：是否预期存在压测标识；
- `X-Stress-Id`：可选的调用方预签发标识。

如果请求带有 `X-Load-Test` 但没有 `X-Stress-Id`，入口生成：

```text
ST1-<批次号>-<6 位以上请求序号>-<20 位大写十六进制 HMAC>
```

HMAC 材料为 `批次号 | 请求序号 | 业务请求号`，密钥在 `config/app.json` 的 `stress.secret` 中声明。相同批次、序号和业务号重放时会得到同一标识；服务端会重算 HMAC 并核对批次和序号。

标识与业务号的追溯关系同时记录在：

- 批次账本的 `request_received` 事件；
- 每个服务产生的 `node_trace` 事件；
- 生产/影子表的 `business_request_id`、`stress_id`、`stress_batch` 列。

缺失、格式非法、签名不匹配或字段不一致的请求不进入影子隔离，按生产请求处理，同时写入 `pending_review` 账本事件。入口不会伪造或修复调用方给出的非法标识。

## 路由与隔离

`routing_rules.json` 按 `service`、`operation` 和匹配条件选择目标：

- 有效压测标识：`timetable`、`maintenance`、`dispatch_writer` 的写入全部进入影子库；
- 普通生产请求：进入生产库；
- 两个库是独立 SQLite 文件，表名和结构一致；
- 影子表的 `stress_id` 有唯一索引，同一请求重放不会重复写；
- 写入结果中的 `rule_id`、`database`、`role`、`table`、`row_id` 会进入节点证据。

路由规则示例：

```json
{
  "id": "maintenance-write-shadow",
  "service": "maintenance",
  "operation": "write",
  "priority": 200,
  "match": {
    "all": [
      {"field": "request.is_stress", "op": "eq", "value": true}
    ]
  },
  "target": {
    "database": "shadow",
    "table": "maintenance_plans"
  }
}
```

## 指标与剔除规则

指标汇总服务从批次账本读取 `metric_sample`，只把同时满足以下条件的样本计入压测指标：

1. 请求携带可校验的有效压测标识；
2. 四个主链路节点均收到并原样传出该标识；
3. 该实例没有漏染色告警。

报告包含：

- 压测样本吞吐、p50/p95/p99、最小/最大时延、错误率和错误数；
- 被剔除样本总数与原因分布：`production_traffic`、`missing_stress_id`、`invalid_stress_id`、`incomplete_dye_chain`；
- 被剔除样本实例明细；
- `stress_metrics_contains_production_traffic=false` 置信度标记；
- 按实例生成的完整染色链路清单：每个节点是否收到、是否传出、缺失字段、上游节点和路径。

生产请求不进入压测指标，即使它与压测批次在同一时间窗口内到达。

## 漏染色告警

任何非入口节点收到 `X-Stress-Expected=1` 但缺少有效标识时，立即写入 `alert`：

- 发生时间、服务名、请求序号、批次号、实例号、业务号；
- 缺失字段名、非法原因；
- 上游服务、已走路径、实际收到的染色字段；
- 告警键与证据，按请求序号可在 `/chain` 和指标报告中串联完整路径。

默认样本是干净的，不会故意污染生产库。可用以下命令注入一条“检修节点漏写 `X-Stress-Id`”的请求：

```bash
python3 scripts/run_batch.py \
  --batch-id FAULT-DEMO \
  --count 12 \
  --inject-fault
```

预期结果：

- `maintenance` 节点 `emitted=false`，`missing_fields_emitted=["X-Stress-Id"]`；
- `dispatch_writer` 告警的 `upstream_service="maintenance"`；
- 指标报告 `break_origin="maintenance"`；
- 下游误写入生产表的记录被审计为疑似污染，并定位到 `dispatch_writer`。

还可以加入非法标识样本：

```bash
python3 scripts/run_batch.py \
  --batch-id MALFORMED-DEMO \
  --count 12 \
  --inject-malformed
```

## 污染审计

批次结束自动审计，也可以单独重跑：

```bash
python3 scripts/audit.py --batch-id LOAD-20261201-A
```

审计使用 SQLite 只读 URI 打开生产库，不执行任何写语句。它扫描全部生产表记录，检查：

- `stress_id` / `stress_batch` / `is_stress` 列；
- `payload_json` 中的压测字段；
- 字段值中的合法 `ST1-...` 压测标识指纹。

报告包括生产表总记录数、疑似压测记录数、逐条主键位置、业务号、请求序号、证据字段和写入服务，并同时写入：

- `reports/audit_<batch>.json`；
- 批次账本的 `audit_report` 事件（含完整稳定结构报告）。

## 中断与恢复

每个服务在每次请求后向 `data/batch_ledger.jsonl` 追加 `service_state`，包含：

- 已染色的不同请求序号计数 `stress_counter`；
- 已处理请求序号、处理数量和最后序号；
- 影子表写入位点 `shadow_write_offsets`；
- 当前服务的告警清单。

正常 SIGTERM/SIGINT 会等待在途请求结束、写最终检查点并显式同步账本。SIGKILL 后只能依赖已写入账本事件的持久化前缀（进程终止不会清空内核页缓存）；影子表/生产表的实例唯一索引、压测标识唯一索引和写入位点保证重放幂等。

模拟中断并续跑：

```bash
# 完成若干条后暂停本次派发
python3 scripts/run_batch.py \
  --batch-id RECOVERY-DEMO \
  --count 30 \
  --stop-after 5

# 重启服务，/health 会显示从账本恢复的状态
python3 scripts/start_services.py restart
python3 scripts/start_services.py status

# 跳过账本中已成功的实例，继续后续请求并自动审计/汇总
python3 scripts/run_batch.py \
  --batch-id RECOVERY-DEMO \
  --count 30 \
  --concurrency 3 \
  --resume
```

对于真实进程崩溃，可使用同样方式：先重启服务，再执行 `run_batch.py --resume`，最后单独执行 `scripts/audit.py`。

## HTTP 接口

- `POST /ingest`：入口受理，仅入口服务开放；
- `POST /invoke`：服务间通用调用，请求体为 `{request, trace}`；
- `POST /summarize`：指标服务按 `batch_id` 汇总并落报告；
- `GET /chain?batch_id=...&request_seq=...`：查看指定请求的节点证据和告警；
- `GET /health`：进程、下游、恢复状态。

所有服务只监听 `config/app.json` 中的 `host`，默认 `127.0.0.1`。

## 验证

纯核心测试不会改动数据库：

```bash
python3 -m unittest tests.test_core -v
```

完整端到端验收会重置本地数据库并启动/停止服务，覆盖干净批次、服务重启恢复、断点续跑、故障注入、告警证据和污染审计：

```bash
RUN_RAILWAY_E2E=1 python3 -m unittest tests.test_e2e -v
```

独立核对 SQLite 的示例：

```bash
python3 - <<'PY'
import sqlite3
for name in ("production", "shadow"):
    db = sqlite3.connect(f"data/{name}.sqlite3")
    for table in ("timetable_entries", "maintenance_plans", "dispatch_records"):
        total = db.execute(f"select count(*) from {table}").fetchone()[0]
        stress = db.execute(
            f"select count(*) from {table} where stress_id is not null"
        ).fetchone()[0]
        print(name, table, "total=", total, "stress=", stress)
PY
```
