# QUIC 路径迁移与 0-RTT 重放裁决内核

这是一个仅依赖 Python 标准库的离线模拟内核。它按输入事件顺序推进每个
QUIC 连接的状态，模拟路径验证、迁移期间回退到 1-RTT、0-RTT 票据重放裁决、
切换时延和重放拒绝热点。

## 快速运行

```bash
python3 quic_kernel.py samples/events.json --out-dir output
```

也可以使用命名参数：

```bash
python3 quic_kernel.py --input samples/events.json --out-dir output
```

输入文件无法读取或不是合法 JSON 时，命令返回 `2`。输入合法但包含非法事件时，
命令仍返回 `0`，非法事件写入 `validation_errors.json`，不会改变已有连接状态。

## 输入格式

时间单位统一为毫秒。时间戳必须是有限的 JSON 数字，事件序列的时间戳必须
单调不减；时间戳相同的事件按数组顺序处理。

```json
{
  "config": {
    "replay_window_ms": 500,
    "ticket_retention_ms": 1000,
    "ticket_ttl_ms": 2000
  },
  "tickets": [
    {
      "ticket_id": "ticket-wifi-001",
      "issued_at": 90,
      "expires_at": 2000,
      "retention_ms": 900,
      "connection_id": "cid-wifi-001"
    }
  ],
  "events": [
    {
      "type": "connection_open",
      "connection_id": "cid-wifi-001",
      "timestamp": 100,
      "path": {
        "client_address": "192.168.10.21:53000",
        "server_address": "10.0.0.8:443"
      },
      "session_params": {
        "alpn": "h3",
        "cipher": "TLS_AES_128_GCM_SHA256"
      }
    },
    {
      "type": "path_switch",
      "connection_id": "cid-wifi-001",
      "timestamp": 200,
      "new_path": {
        "client_address": "100.64.12.7:55100",
        "server_address": "10.0.0.8:443"
      }
    },
    {
      "type": "path_validation_response",
      "connection_id": "cid-wifi-001",
      "timestamp": 280,
      "result": "success"
    },
    {
      "type": "zero_rtt_request",
      "connection_id": "cid-wifi-001",
      "timestamp": 300,
      "ticket_id": "ticket-wifi-001",
      "request_fingerprint": "wifi-req-001",
      "endpoint": "/parts/query"
    }
  ]
}
```

### 配置

- `config.replay_window_ms`：重放窗口，必需，非负数。非法或缺失时记录配置错误，
  缺失值使用 `30000` 继续运行。
- `config.ticket_retention_ms`：全局票据保留期，可选。票据自身
  `retention_ms` 优先。
- `config.ticket_ttl_ms`：没有票据签发时间时，从首次实际进行票据检查的时间起算
  的默认 TTL，可选。
- 上述配置也接受放在文档顶层；`ticket_retention_ms` 还接受别名
  `ticket_max_age_ms`。

### 连接打开

`type` 为 `connection_open`。必需字段：

- `connection_id`：非空字符串，也是连接状态的唯一键。
- `timestamp`：事件时间。
- `path`：非空字符串、对象或数组；也可不写 `path`，改用
  `client_address`（以及可选 `server_address`）。
- `session_params`：可选 JSON 对象，缺省为 `{}`。内核保留其完整深拷贝。

### 路径切换

`type` 为 `path_switch`。必需字段：

- `connection_id`：已打开的连接。
- `timestamp`：事件时间。
- `new_path`：非空字符串、对象或数组；也接受 `path`、`to_path`，或
  `client_address`。

切换时必须满足：连接存在、当前没有待验证迁移、目标路径与当前活动路径不同。
状态机会保留旧路径和会话参数，生成确定性的 SHA-256 路径验证挑战，并把连接
标记为 `migrating`。

### 路径验证响应

`type` 为 `path_validation_response`。必需字段：

- `connection_id`：处于 `migrating` 状态的连接。
- `timestamp`：事件时间。
- `result`：`success`/`pass`/`passed`/`ok` 或
  `failure`/`fail`/`failed`/`reject`，也接受 `true`/`false`。
- `challenge_id`：可选；提供时必须与当前待处理挑战一致。

成功时活动路径切换到新路径；失败时保留旧路径，但连接仍处于
`validation_failed`，后续请求不能作为 0-RTT 直接接受。验证失败后允许再次
发起路径切换。

### 0-RTT 请求

`type` 为 `zero_rtt_request`。必需字段：

- `connection_id`：已打开的连接。
- `timestamp`：事件时间。
- `ticket_id`：非空字符串。
- `request_fingerprint`：非空字符串。
- `endpoint`：目标业务接口，非空字符串。

票据元数据可以在请求中通过 `ticket_issued_at`、`ticket_expires_at`、
`ticket_retention_ms`、`ticket_connection_id` 覆盖；未提供时使用 `tickets`
注册表中的同名票据。

## 状态与裁决规则

每个 `connection_id` 独立维护状态，其他连接的事件不影响该连接。

1. 连接处于 `migrating` 时，0-RTT 请求记为 `fallback_1rtt`，
   `forwarded_to_1rtt` 为 `true`。该请求不按 0-RTT 接受，也不消耗票据的首用
   记录，因此路径验证通过后同一请求可以重新进行票据裁决。
2. 连接处于 `validation_failed` 时，同样回退到 1-RTT，且不消耗票据。
3. 只有连接为 `open` 或 `validated` 时，请求才进入 0-RTT 票据裁决。
4. 票据裁决顺序为：连接绑定、签发时间、硬过期、保留期、重放。
5. `expires_at` 为票据可用的最后时刻；请求时间严格大于它时拒绝为
   `ticket_expired`。
6. 有签发时间时，`request_timestamp - issued_at > retention_ms` 拒绝为
   `ticket_out_of_retention`。没有签发时间且配置了 TTL 时，从第一次实际执行
   票据检查的时间起算。
7. 同一 `ticket_id` 只有第一个通过路径与票据时效检查的请求指纹会被接受。
   之后相同指纹拒绝为 `replay_duplicate_ticket`；不同指纹拒绝为
   `replay_ticket_fingerprint_conflict`。即使超出重放窗口，重复使用仍拒绝，
   输出中的 `within_replay_window` 用于说明是否落入配置窗口。

路径验证前的回退不是重放拒绝，也不会进入重放热点统计。

## 输出

每次运行在输出目录写入以下 UTF-8 JSON 文件。所有对象键排序、缩进固定、
末尾固定一个换行，且不含运行时刻或随机值，因此同一输入的重复运行逐字节一致。

- `connection_migrations.json`：每个连接迁移前后的路径、保留的会话参数、
  路径验证挑战与结果、回退次数、各迁移下的请求清单和切换时延。
- `request_decisions.json`：按事件顺序排列的全部有效 0-RTT 请求裁决。每条
  记录包含 `decision`、`accepted_0rtt`、`final_result`、`reason`、`basis`、
  路径状态和票据检查详情。
- `latency_ledger.json`：从路径切换到首个**接受成功的 0-RTT 请求**的时延。
  未测量迁移会给出原因，例如 `path_validation_failed` 或
  `no_accepted_0rtt_request`。
- `replay_hotspots.json`：仅聚合票据层面的拒绝，按目标接口统计拒绝次数、
  原因、票据 ID 和连接，并给出拒绝最多的接口及其对应票据。
- `validation_errors.json`：非法事件或配置错误。错误事件不改变连接状态。

### 示例预期

`samples/events.json` 的正常结果可用于人工核对：

- 2 个连接、3 次迁移：2 次验证成功、1 次验证失败。
- 13 条有效 0-RTT 请求：2 条接受、7 条票据拒绝、4 条回退 1-RTT。
- `cid-wifi-001` 从 200 切换到 300 首次接受，切换时延 100 ms。
- `cid-van-002` 第一次迁移失败；第二次迁移从 600 到 640 首次接受，时延 40 ms。
- 时延总计 140 ms，平均 70 ms。
- 重放拒绝 7 条；热点接口为 `/workorders`（4 次），对应
  `ticket-van-001`（3 次）。
- 5 条非法事件：时间戳倒退、未知连接、缺少请求指纹、无待验证挑战时注入响应、
  切换到当前活动路径。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试会校验样本关键裁决、时延与热点，并把样本分别运行到两个临时目录，
比较全部输出文件的字节内容。
