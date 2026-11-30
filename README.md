# 污水处理工艺参数并行实验服务

这是一个可在值班机本地运行的 FastAPI 服务，用于在不整厂停机的前提下，
对旧策略与工艺参数推荐策略做站点、班组分层并行对比。

服务重点解决四类问题：

- 固定哈希种子下，同一 `(站点, 班组)` 在重启、乱序请求和重复请求后仍进入同一组。
- 曝光与指标事件分别幂等累计，重复投递不会改变组均值。
- 使用 alpha 消耗函数做序贯检验，避免按每批出水指标反复窥视放大假阳性。
- 出水达标、超标报警、吨水药耗三类关键指标方向一致后才允许停止或推广。

## 环境与启动

```bash
python3 -m pip install -r requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

服务文档位于 `http://127.0.0.1:8000/docs`。

运行状态默认原子写入 `data/state.json`。可通过环境变量指定其他路径：

```bash
EXPERIMENT_STATE_PATH=/var/lib/wwtp-experiment/state.json \
  uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

单个进程内请求由互斥锁串行更新。本地值班场景建议使用 `--workers 1`；
状态文件是单写者模型，不应让多个 uvicorn worker 同时写同一文件。

## 快速验证样本

仓库已准备：

- `data/sample_experiment.json`：实验配置。
- `data/sample_exposures.json`：16 个站点/班组分流键曝光。
- `data/sample_events.json`：5 类指标事件，含一条重复事件用于演示幂等。

```bash
curl -sS -X POST http://127.0.0.1:8000/experiments \
  -H 'Content-Type: application/json' \
  --data-binary @data/sample_experiment.json

curl -sS -X POST \
  http://127.0.0.1:8000/experiments/municipal-wwtp-pilot-001/exposures \
  -H 'Content-Type: application/json' \
  --data-binary @data/sample_exposures.json

curl -sS -X POST \
  http://127.0.0.1:8000/experiments/municipal-wwtp-pilot-001/events \
  -H 'Content-Type: application/json' \
  --data-binary @data/sample_events.json

curl -sS \
  http://127.0.0.1:8000/experiments/municipal-wwtp-pilot-001/report
```

样本结果为 `control=8, treatment=8`，总体与各站点/班组分流比例均为 50%，
关键指标方向一致，因此判定为“推广”。

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/health` | 健康检查 |
| `POST` | `/experiments` | 创建实验，重复提交相同配置为幂等成功 |
| `GET` | `/experiments` | 列出实验 |
| `POST` | `/experiments/{name}/assign` | 仅预览分层键分流，不写曝光 |
| `GET` | `/experiments/{name}/assignment` | 查询单个站点/班组分流 |
| `POST` | `/experiments/{name}/exposures` | 提交曝光批次 |
| `POST` | `/experiments/{name}/events` | 提交指标事件批次 |
| `POST` | `/experiments/{name}/batches` | 同一请求先提交 exposures，再提交 events |
| `GET` | `/experiments/{name}/report` | 当前完整报告与三态建议 |
| `GET` | `/experiments/{name}` | 同报告接口 |
| `DELETE` | `/experiments/{name}` | 删除本地实验状态 |

`/api/v1/...` 提供相同路径前缀。批次接口也接受
`/exposure-batch`、`/event-batch` 别名。

## 实验配置

```json
{
  "experiment_name": "municipal-wwtp-pilot-001",
  "control_strategy": "legacy-experience",
  "treatment_strategy": "load-aware-recommendation",
  "stratification_keys": ["station_id", "shift_id"],
  "target_ratio": 0.5,
  "ratio_tolerance": 0.2,
  "hash_seed": 1800,
  "experiment_start": "2026-01-01T00:00:00Z",
  "exposure_window_seconds": 3600,
  "metric_ranges": {
    "effluent_cod": {"min": 0, "max": 1000},
    "ammonia_nitrogen": {"min": 0, "max": 200},
    "dosage": {"min": 0, "max": 100000}
  },
  "sequential": {
    "alpha": 0.05,
    "spending_function": "obrien_fleming",
    "max_looks": 10,
    "confidence_level": 0.95,
    "min_continuous_samples_per_group": 3,
    "min_proportion_samples_per_group": 5
  }
}
```

说明：

- `target_ratio` 是实验组（`treatment_strategy`）目标份额，必须位于 `(0, 1)`。
- `ratio_tolerance` 是允许的绝对份额偏差，范围为 `[0, 1]`。
- `experiment_start` 建议显式提供；省略时使用确定性的 Unix 纪元，以便跨机重放。
- `stratification_keys` 必须各包含一个站点键和一个班组键；支持常见中英文别名。
- `metric_ranges` 可覆盖默认量程。
- `sequential.alpha_spending` 可提供逐次累计 alpha 数组，例如
  `[0.005, 0.012, 0.02, 0.03, 0.05]`。提供后优先于内置消耗函数。

内置 alpha 消耗函数以有效事件批次数 `k` 和 `max_looks` 计算信息比例
`t=min(k/max_looks,1)`：

- `obrien_fleming`：`2 - 2*Phi(z_(1-alpha/2)/sqrt(t))`
- `pocock`：`alpha*ln(1+(e-1)*t)`
- `linear`：`alpha*t`
- `constant`：每次都使用完整 `alpha`

一次包含至少一条新指标事件的批次构成一次序贯查看。纯重复、纯隔离或纯拒绝
批次不增加查看次数。报告中的 `p_value` 与累计 alpha 比较，边界为
`critical_boundary_z = Phi^-1(1 - cumulative_alpha/2)`。

## 曝光与事件格式

曝光批次：

```json
{
  "records": [
    {
      "exposure_id": "EXP-S01-A",
      "station_id": "S01",
      "shift_id": "A",
      "timestamp": "2026-01-01T01:00:00Z"
    }
  ]
}
```

指标事件批次：

```json
{
  "records": [
    {
      "event_id": "EV-S01-A-COD-001",
      "station_id": "S01",
      "shift_id": "A",
      "metric": "effluent_cod",
      "value": 30.5,
      "timestamp": "2026-01-01T02:00:00Z"
    }
  ]
}
```

事件也可提供 `exposure_id` 直接引用曝光。站点和班组仍会与所引用曝光校验。
时间和分层键也可放在 `stratum` / `stratifiers` / `layers` 对象内。

支持指标及默认方向：

| 指标 | 常用别名 | 类型 | 默认量程 | 更优方向 |
| --- | --- | --- | --- | --- |
| `effluent_cod` | `cod`、`出水COD` | 连续 | `[0, 1000] mg/L` | 越低越好 |
| `ammonia_nitrogen` | `ammonia`、`nh3_n`、`氨氮` | 连续 | `[0, 200] mg/L` | 越低越好 |
| `dosage` | `chemical_dosage`、`吨水药耗` | 连续 | `[0, 100000]` | 越低越好 |
| `compliance` | `outlet_compliance`、`出水达标` | 比例 | `{0,1}` | 越高越好 |
| `alarm` | `exceedance_alarm`、`超标报警` | 比例 | `{0,1}` | 越低越好 |

## 分流、去重与隔离

分流键按配置顺序规范化为规范 JSON，再计算：

```text
SHA-256(canonical_json({"seed": seed, "stratum": stratum_key}))
```

取摘要前 8 字节映射到 `[0,1)`，小于 `target_ratio` 时进入实验组。
因此不依赖 Python 随机状态、请求顺序或进程生命周期。

- 曝光去重键为 `(规范化分层键, 实际策略, 时段)`。
- 时段优先使用 `period_id`；否则按 `timestamp` 和
  `exposure_window_seconds` 分桶。
- 指标事件以 `event_id` 全局去重；相同编号、相同内容为重复，不进入统计。
- 相同编号、不同内容为 `E_DUPLICATE_EVENT_CONFLICT`。
- 找不到已登记曝光的事件进入隔离清单，计入诊断，但不进入组统计。
- 批次内每条坏记录单独处理，其他记录继续累计；响应中的
  `record_index` 为 0 起下标，`record_number` 为 1 起序号。

## 统计与三态判定

连续指标报告每组 `n`、均值、样本标准误、实验组减对照组的绝对效应量、
差值标准误和正态近似置信区间。比例指标使用
`variance=p*(1-p)`、`SE=sqrt(p*(1-p)/n)`。任一组样本量低于配置最小值时，
效应量和区间返回 `null`，并标记 `undetermined_reason`。

每个指标输出：

- `control`、`treatment`：组内样本量与统计量。
- `effect`、`confidence_interval`、`p_value`、`direction`。
- `crossed`、`status`：是否越过当前 alpha 消耗边界。
- `alpha_cumulative_spent`、`critical_boundary_z` 等序贯中间量。

最终建议只由 `compliance`、`alarm`、`dosage` 三类关键指标门控：

- 三类指标均未达到最小样本量：`continue` / 继续观察。
- 三类指标效应方向相互矛盾：`continue`，即使其中某项已越界，
  并在 `decision.directional_conflicts` 指明冲突指标。
- 三类指标未全部越界：`continue`。
- 三类指标全部越界且均更优：`promote` / 推广。
- 三类指标全部越界且均更差：`stop` / 停止。

出水 COD、氨氮仍会完整统计和报告，但不替代上述三类关键指标门控。

## 分流偏差诊断

`allocation_report` 同时给出总体、各站点、各班组和站点×班组交叉分布。
诊断明确分开：

- `diagnosis.overall_ratio_deviation`：总体实验组份额与目标值的绝对偏差。
- `diagnosis.hash_collapses`：某站点或某班组全部落入一组。
- `diagnosis.stratum_ratio_deviations`：未发生坍缩但份额偏差超容差。
- `diagnosis.status`：`ok`、`overall_ratio_deviation`、
  `hash_collapse`、`stratum_ratio_deviation` 或同时发生。

站点×班组交叉本身按设计只对应一个策略，因此不把交叉层全部单组视为
哈希坍缩；坍缩诊断针对站点维度和班组维度。

## 业务错误码

批次中的坏记录不会中断整批，返回 `status=rejected` 及对应 `code`：

- `E_MISSING_STRATUM_KEY`：缺少站点或班组键。
- `E_INVALID_STRATUM_KEY`：分层键不是标量。
- `E_STRATEGY_MISMATCH`：外部策略与确定性分流结果冲突。
- `E_INVALID_TIMESTAMP` / `E_MISSING_TIMESTAMP`：时间非法或缺失。
- `E_EVENT_BEFORE_EXPERIMENT` / `E_EXPOSURE_BEFORE_EXPERIMENT`：早于实验开始。
- `E_MISSING_EVENT_ID`：事件缺少唯一编号。
- `E_MISSING_METRIC` / `E_UNKNOWN_METRIC`：指标缺失或不支持。
- `E_MISSING_METRIC_VALUE` / `E_INVALID_METRIC_VALUE`：值缺失、非数值、非 0/1 或超量程。
- `E_DUPLICATE_EVENT_CONFLICT` / `E_DUPLICATE_EXPOSURE_CONFLICT`：相同编号内容冲突。
- `E_INVALID_EXPOSURE_ID`：显式曝光编号为空。
- `E_UNKNOWN_EXPOSURE`：事件无法归属已知曝光，状态为 `quarantined`。

常见整批错误码还包括 `E_INVALID_CONFIG`、
`E_EXPERIMENT_CONFIG_CONFLICT`、`E_EXPERIMENT_NOT_FOUND` 和
`E_BATCH_FORMAT`。

## 可复现性

- 分组只由配置中的种子和规范化分层键决定。
- 统计前对组内值排序，均值使用 `math.fsum`，避免事件提交顺序造成浮点漂移。
- 所有输出浮点统一舍入，列表与诊断项使用稳定排序。
- 报告不包含查询时刻或随机批次号。
- 状态文件原子替换写入，重启后重新加载同一状态。
- 在相同状态与固定顺序下，多次 `GET .../report` 返回字节级一致 JSON。

## 测试

```bash
EXPERIMENT_STATE_PATH=:memory: pytest -q
```

测试覆盖：乱序分流一致性、曝光/事件去重、隔离与错误码、冲突编号、
小样本比例不可判定、O'Brien-Fleming 边界独立公式比对、
关键指标方向冲突门控和人造事件流重放。
