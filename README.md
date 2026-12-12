# 区域巡检推理换版服务

单机 Linux / WSL 可启动的 FastAPI 服务。提交副本清单、制品加载声明、巡检片段请求流和逐副本事件后，服务完成逻辑时刻调度，输出逐请求执行归属、段级采信结论、版本不一致清单、换版审计和性能指标。

## 启动

```bash
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# 或
./run.sh
```

OpenAPI 文档位于 `http://127.0.0.1:8000/docs`，健康检查为 `GET /health`。默认数据目录是工作区下的 `results/`，可用环境变量 `INSPECTION_DATA_DIR` 修改。

## 提交资料

同步提交（默认，处理完成后返回结果摘要）：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/jobs \
  -F replicas=@replicas.json \
  -F artifacts=@artifacts.json \
  -F requests=@requests.ndjson \
  -F events=@events.ndjson
```

异步提交（立即返回 `run_id`，适合换版尚未结束时在线查询）：

```bash
curl -sS -X POST 'http://127.0.0.1:8000/api/v1/jobs?wait=false' \
  -F replicas=@replicas.json \
  -F artifacts=@artifacts.json \
  -F requests=@requests.ndjson \
  -F events=@events.ndjson
```

也支持一个包装 JSON：

```json
{
  "replicas": [{"replica_id": "r1", "vram_budget_mb": 8192, "max_concurrency": 8}],
  "artifacts": [{"artifact_id": "a1", "version": "v1", "vram_mb": 2200,
                 "shard_count": 16, "available_shards": 16,
                 "checksum": "sha256:x", "checksum_actual": "sha256:x", "initial": true}],
  "requests": [{"request_id": "q1", "segment_id": "s1", "terminal_id": "t1",
                "size_bytes": 1048576, "arrival": 1.0, "deadline_s": 2.0}],
  "events": [{"replica_id": "r1", "event_type": "ready",
              "time": 0.0, "artifact_id": "a1"}]
}
```

接口兼容 JSON、NDJSON/JSONL、CSV、TSV、空白分隔表、ZIP 包和标准 multipart 上传。字段别名覆盖常见的 `snake_case`、`camelCase`、英文及中文名称；文件名可用于区分 `replicas`、`artifacts`、`requests`、`events` 四类资料。逻辑时间可使用相对秒数、Unix 时间戳或 ISO 时间字符串。

## 查询接口

| 接口 | 用途 |
| --- | --- |
| `GET /api/v1/jobs/{run_id}/status` | 任务状态、当前逻辑时刻和处理进度 |
| `GET /api/v1/jobs/{run_id}/segments?segment_id=...` | 按区段查询已解析数、待处理数、版本分布和采信结论 |
| `GET /api/v1/jobs/{run_id}/assignments?segment_id=&request_id=&artifact_version=` | 按区段、请求或制品版本反查唯一执行归属 |
| `GET /api/v1/jobs/{run_id}/inconsistencies?segment_id=` | 新旧版本结论不一致清单及采信版本 |
| `GET /api/v1/jobs/{run_id}/swaps` | 每次换版的就绪间隔、可承接状态和原因码 |
| `GET /api/v1/jobs/{run_id}/metrics` | 全部验收指标与零越界检查 |
| `GET /api/v1/jobs/{run_id}/result` | 结果文件清单和汇总 |
| `GET /api/v1/jobs/{run_id}/files/assignments.jsonl` | 下载逐请求结果 |

同一 `run_id + request_id` 来自 SQLite 主键，重复查询返回完全相同的归属与采信信息。

## 结果与数据库

每次运行写入：

- `results/inspection.db`：SQLite 数据库，包含 `runs`、`requests`、`assignments`、`inconsistencies`、`swaps`、`artifacts`、`replicas`、`metrics` 表。
- `results/runs/{run_id}/assignments.jsonl`：每条请求恰好一行结论或失败。
- `results/runs/{run_id}/inconsistencies.jsonl`：全部版本分歧请求。
- `results/runs/{run_id}/segments.json`：段级可采信标记和版本/结论分布。
- `results/runs/{run_id}/swaps.json`：换版服务能力、显存和首次承接时刻。
- `results/runs/{run_id}/metrics.json`、`summary.json`：验收指标与文件索引。

关键字段：

- 成功归属：`replica_id`、`artifact_id`、`artifact_version`、`adopted_version`、`conclusion`。
- 版本分歧：`inconsistent=true`、`reference_artifact_version`、`reference_conclusion`。
- 失败：`status=failed` 和 `reason_code`，常见码为 `NO_READY_ARTIFACT`、`ALL_ARTIFACTS_UNAVAILABLE`、`SERVICE_WINDOW_CLOSED`。
- 制品不可承接：`ARTIFACT_SHARDS_MISSING`、`ARTIFACT_CHECKSUM_MISMATCH`、`ARTIFACT_NOT_READY`、`VRAM_BUDGET_EXCEEDED`。

## 调度与审计规则

- 请求按到达时刻排序；只选择到达时刻已就绪且尚未退出的制品时间窗。
- 同一副本任一时刻仅保留一个在服务制品，并按声明的常驻显存计费；声明占用超过预算的制品不会承接请求。
- 换版结束后的新制品获得一次优先承接机会，保证有请求到达时首次实际开始处理的间隔不超过 1.5 秒。
- 换版失败、分片不齐或校验摘要不符的新制品不进入服务时间窗，旧版或其他可用版本继续服务。
- 每副本按 `max_concurrency` 维护并发槽位。排队等待、开始时刻、完成时刻和期限命中情况均写入逐请求记录。
- 若资料提供 `old_conclusion` / `new_conclusion`，直接用于版本分歧判定；否则使用稳定的请求特征生成可重复的缺陷类别，并仅对少量请求模拟版本差异。每个分歧请求都会进入不一致清单，段级 `credible=false` 当且仅当该段清单非空。

## 复跑验收

```bash
python3 scripts/generate_sample.py --out sample_data --requests 100000 --replicas 8
python3 scripts/validate.py --requests 100000 --replicas 8
python3 scripts/validate.py --requests 30000 --replicas 3 --invalid-artifact
```

`validate.py` 会检查归属唯一、无缺失结论、显存零越界、换版 1.5 秒就绪、版本分歧清单完整、不可承接制品零请求、段级标记对应、排队/期限约束，以及 700 MiB/400 秒或 1 GiB/240 秒组合。
