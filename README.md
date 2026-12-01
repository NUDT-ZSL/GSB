# 构建制品离线重试判定内核

本项目在 Linux/WSL Ubuntu 上使用 Python 3 标准库离线运行，不访问网络。它读取构建请求序列、代理转发日志、上游故障事件和重试策略，逐请求完成幂等性、疑似部分执行、故障瞬时/持久分类、受限重试和基准对比，最终写出确定性的 JSON Lines 审计结果。

## 快速运行

```bash
python3 generate_samples.py
python3 retry_kernel.py
python3 -m unittest discover -s tests -v
```

默认输入位于 `sample_data/`，默认输出为 `result.jsonl`。也可显式指定文件：

```bash
python3 retry_kernel.py \
  --requests sample_data/requests.jsonl \
  --logs sample_data/proxy_logs.jsonl \
  --events sample_data/failure_events.jsonl \
  --policy sample_data/retry_policy.json \
  --output result.jsonl
```

`--output -` 将 JSONL 写到标准输出。`--fail-on-conflict` 会在基准比对或汇总自洽检查失败时返回退出码 `3`；输入错误返回 `2`。

## 文件说明

- `retry_kernel.py`：判定、重试模拟、统计与 CLI 入口。
- `generate_samples.py`：固定种子样本生成器，默认种子为 `20261202`。
- `sample_data/requests.jsonl`：15 条构建请求。
- `sample_data/proxy_logs.jsonl`：28 条代理尝试记录。
- `sample_data/failure_events.jsonl`：20 条上游故障事件。
- `sample_data/retry_policy.json`：窗口、阈值、重试上限和方法语义配置。
- `result.jsonl`：固定样本的审计结果，共 122 条记录。
- `tests/test_retry_kernel.py`：标准库 `unittest` 验收测试。

## 输入契约

### 构建请求 `requests.jsonl`

必填字段：

- `request_id`：逻辑构建请求唯一标识。
- `sequence`：请求序列号，输出按该字段稳定排序。
- `method`：`GET`、`HEAD`、`PUT`、`DELETE`、`POST`、`PATCH` 或其他方法。
- `artifact_url`：制品上游地址。
- `body_total_bytes`：请求体总字节数。

判定相关字段：

- `body_sha256`：请求体摘要；也可使用别名 `body_digest`、`content_sha256`。
- `idempotency_key`：显式幂等标识；也可使用别名 `idempotency_token`。
- `method_semantics_allowed`：PUT/DELETE 的方法语义是否允许自动重试。缺省时读取策略中的 `method_semantics`，再缺省为 `true`。

### 代理日志 `proxy_logs.jsonl`

必填字段：

- `log_id`、`request_id`、`attempt`。
- `outcome` 或可推导结果的 `status_code`/`success`；无法推导时按失败处理。

部分执行与故障关联字段：

- `sent_bytes`：已发往上游的请求体字节数。
- `body_total_bytes`：日志侧观测的请求体总字节数；缺省时取请求字段。
- `response_headers_complete`：响应头是否完整。
- `response_header_bytes` 或 `received_header_bytes`：已接收响应头字节数。
- `connection_interrupted`：连接是否中断。
- `status_code`：HTTP 响应状态码。
- `event_id`：关联的故障事件编号。

`attempt` 从 `0` 开始，`0` 为基准尝试，`1..N` 为受限重试尝试。若某重试序号既没有代理日志也没有失败事件，离线场景按“无新增故障、成功”处理；若只有失败事件没有日志，则按失败处理。固定样本为每个尝试都提供了完整日志。

### 故障事件 `failure_events.jsonl`

必填字段：

- `event_id`、`artifact_url`、`event_type`、`timestamp_ms`。

可选字段：

- `request_id`、`attempt`、`status_code`。
- `fault_group_id`：同一逻辑请求的多次失败重试应使用相同分组；缺省为 `request_id`。

支持的事件类型包括 `connection_reset`、`read_timeout`、`http_502`、`http_503`，以及 `502`、`503`、`occasional_502` 等常见别名。未知事件类型默认不自动重试，按持久故障处理。

### 重试策略 `retry_policy.json`

```json
{
  "seed": 20261202,
  "max_retries": 3,
  "failure_window_seconds": 300,
  "persistent_failure_threshold": 3,
  "window_origin_epoch_ms": 1796083200000,
  "transient_event_types": [
    "connection_reset",
    "read_timeout",
    "http_502",
    "http_503"
  ],
  "method_semantics": {"PUT": true, "DELETE": true}
}
```

`window_origin_epoch_ms` 是窗口对齐原点。事件窗口为 `[start, start + failure_window_seconds)`，边界时刻归入右窗；窗口索引为 `floor((timestamp - origin) / window_size)`。

## 判定规则

### 幂等性

- `GET`、`HEAD` 始终幂等。
- `PUT`、`DELETE` 仅在请求体摘要存在且方法语义允许时幂等。
- `POST`、`PATCH` 仅在显式幂等标识存在且与请求体摘要完全一致时幂等。
- 其他方法、摘要缺失、标识不匹配或语义不允许时均非幂等。

每条请求判定都输出 `idempotency_basis`，包含方法规则、摘要是否存在、标识是否存在、两者是否一致及方法语义来源。

### 疑似部分执行

满足任一条件即硬阻断自动重试：

- `0 < sent_bytes < body_total_bytes`。
- 已收到部分响应头后连接中断，即响应头不完整、`connection_interrupted=true`，且已收到响应头字节或已观测到响应状态码。

`partial_execution_basis` 同时记录已发送字节数、请求体总字节数、响应头状态和连接状态。

### 瞬时与持久故障

连接重置、读超时、502 和 503 基数为瞬时故障。故障按 `artifact_url` 和半开时间窗口分组；同一 `fault_group_id` 的多次尝试只占一个失败序号，避免把同一请求的重试重复累计。窗口内独立失败序号达到 `persistent_failure_threshold` 后，从达到阈值的那个序号起判为持久故障。

每个 `fault_attribution` 记录自己的窗口、事件编号、是否计入阈值、失败序号、基数和用于归因的事件编号列表。达到阈值的记录额外给出 `threshold_basis_event_ids`。

### 受限重试与基准

- 仅幂等且不存在疑似部分执行的请求可进入自动重试。
- 初始故障为持久故障时禁止重试。
- 重试次数严格受 `max_retries` 限制，耗尽后转失败。
- 重试失败事件重新进入同一故障分组分类，不重复增加该逻辑请求的窗口失败序号。
- 基准运行只采用 `attempt=0`，受限运行使用实际尝试序列；逐请求输出基准状态、受限状态、差异类别和冲突标记。

## 输出记录

`result.jsonl` 一条记录一行，字段顺序固定，UTF-8 编码、紧凑 JSON、末尾单个换行。重复运行同一输入得到逐字节一致的文件。记录顺序依次为：

1. `run_metadata`：策略参数与输入计数。
2. `request_decision`：逐请求幂等性、部分执行、故障和最终结论。
3. `fault_attribution`：逐故障事件窗口归因。
4. `retry_attempt`：受限运行中的逐次尝试结果。
5. `baseline_comparison`：逐请求基准与受限结果差异。
6. `retry_difference_summary`：失败转成功、仍失败、禁止重试等请求列表。
7. `manual_review`：人工复核清单，原因顺序固定为“非幂等、疑似部分执行、已达重试上限、持久故障”。
8. `summary`：按 `artifact_url`、`artifact_url_method`、`method`、`fault_classification`、`fault_type` 和总计汇总。
9. `summary_consistency`：制品合计与方法拆分、各维度与总计的差额定位。
10. `baseline_consistency`：不允许出现差异的请求冲突清单。

统计口径中：

- `retryable_count`：实际进入自动重试的请求数。
- `non_retryable_count`：初始失败且未进入自动重试的请求数。
- `initial_success_count`：首次尝试即成功的请求数。
- `transient_count` / `persistent_count`：按最后一个失败事件的分类统计请求数。
- `retry_success_count`：首次失败、至少重试一次并最终成功的请求数。
- `final_failure_count`：最终状态为失败的请求数。

三者满足 `retryable_count + non_retryable_count + initial_success_count = request_count`，且每个制品地址的指标等于其方法拆分之和。

## 固定样本覆盖

样本覆盖 GET/HEAD/PUT/DELETE/POST/PATCH、摘要缺失、方法语义关闭、幂等标识不匹配、请求体部分发送、响应头部分接收、连接重置、读超时、502/503、窗口边界、阈值触发、重试成功和重试耗尽。

样本汇总：

- 请求总数 15，可重试 8，不可重试 6，首次成功 1。
- 瞬时故障请求 12，持久故障请求 2。
- 重试后成功 7，最终失败 7。
- 人工复核 7 条，其中 `req-003` 同时命中“非幂等”和“疑似部分执行”。

## 验收

```bash
python3 -m unittest discover -s tests -v
python3 retry_kernel.py
sha256sum result.jsonl
python3 retry_kernel.py
sha256sum result.jsonl
```

测试会核对幂等与部分执行、故障归类、重试事件去重、半开窗口边界、重试差异范围、人工复核排序、汇总自洽、字段顺序和重复运行逐字节一致性。
