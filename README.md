# 跨院协同请求验签与防重放网关

这是一个可离线运行的 Python 3 验签与防重放裁决内核。运行时只使用标准库
（`http.server`、`sqlite3`、`hmac`、`hashlib`、`json` 等），不访问外部服务，
也不需要安装第三方包。

每次请求会得到以下三种结论之一：

- `ALLOW`：签名、时间窗口和 nonce 幂等检查全部通过，并已原子登记 nonce。
- `REJECT`：字段非法、未知密钥、签名不符、时间戳过期、配置不可用或存储不可用。
- `DUPLICATE`：同一 `key_id` 下当前窗口内已登记过相同 nonce。

所有裁决，包括重复请求和拒绝请求，都会追加到 SQLite 哈希链审计账本。

## 快速启动

```bash
cd /path/to/project
python3 scripts/init_db.py
python3 run_gateway.py --config config/gateway.json --db data/gateway.sqlite3
```

默认监听 `http://127.0.0.1:8080`，数据库路径为 `data/gateway.sqlite3`。

另开终端生成并提交一个签名请求：

```bash
python3 scripts/generate_request.py \
  --timestamp "$(date +%s)" \
  --nonce "demo-$(date +%s%N)" \
  --output /tmp/request.json

curl -sS -X POST http://127.0.0.1:8080/v1/adjudicate \
  -H 'Content-Type: application/json' \
  --data-binary @/tmp/request.json
```

再次发送同一个 `/tmp/request.json` 会得到 `DUPLICATE`，不会产生第二次业务影响。

## 请求协议

`POST /v1/adjudicate` 接收 JSON：

```json
{
  "method": "POST",
  "path": "/v1/cross-hospital/records/query",
  "query": "ward_id=W-03&record_id=MR-1001",
  "body_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "timestamp": "1700000000",
  "nonce": "fixture-nonce-valid-001",
  "key_id": "fixture-key-01",
  "signature": "1a19fe27c49d55bb6b64dd9db7c6a93a8431183ffa7d898e23e2781b649530fe"
}
```

字段说明：

- `method`：业务请求方法，规范化时转大写。
- `path`：原始、未解码的路径。必须含原始 `%XX` 形式，不能包含 `?`、`#` 或换行。
- `query`：原始查询串；也可改用 `query_params` 传入已解码的键值数组或对象。
- `body_sha256`：业务正文的 SHA-256 小写十六进制摘要；也可传 `body` 由网关计算。
- `timestamp`：非负 Unix epoch 秒，保留原始字符串参与签名。
- `nonce`：最多 256 字符，不能包含 CR/LF/NUL。
- `key_id`：客户端密钥标识，用于服务端查密钥。
- `signature`：对六段规范化串计算的 HMAC-SHA256 十六进制摘要。

响应包含 `decision`、`allowed`、`reason_code`、`audit_id`、`canonical_string`
以及各项检查结果 `checks.signature_valid`、`checks.window_valid`、
`checks.nonce_unique`、`checks.competition_result` 等。响应和审计记录都不会
包含密钥明文。

## 规范化与签名

待签字符串严格由六段组成，以 `\n` 连接：

```text
METHOD
RAW_PATH
CANONICAL_QUERY
BODY_SHA256
TIMESTAMP
NONCE
```

规则：

1. `method` 转大写。
2. `path` 取原始未解码形式，不做路径归一化。
3. 查询串按表单语义解码，按解码后的参数名升序排列；同名参数再按值升序，
   以消除重复参数次序影响。名称和值都按 RFC 3986 非保留字符集重新百分号编码
   （`-._~` 不编码，编码字母大写）。
4. `body_sha256` 必须是 SHA-256 小写十六进制。
5. `timestamp` 和 `nonce` 按原始文本插入；包含换行等控制字符会被拒绝。
6. 使用 `HMAC-SHA256(key, canonical_string.encode("utf-8"))`，输出小写十六进制。

示例规范化串：

```text
POST
/v1/cross-hospital/records/query
record_id=MR-1001&ward_id=W-03
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
1700000000
fixture-nonce-valid-001
```

标准 HMAC 向量在 `examples/standard_hmac_sha256.json`，确定性有效、篡改、过期和
重放样本在 `examples/generated/`。后一组样本固定逻辑时刻 `1700000000`，用于
直接内核测试；真实 HTTP 请求请用生成脚本按当前时间重新签名。

## 时间窗口与 nonce

配置文件的 `time_window_seconds` 同时约束时间戳和 nonce：

- 时间戳满足 `abs(logical_now - timestamp) <= time_window_seconds` 才放行；
  恰好落在边界时仍视为窗口内，nonce 边界语义保持一致。
- 服务端逻辑时间 = 本机 `time.time()` 向下取整 + `clock_offset_seconds` +
  `--clock-offset` 注入值。
- 每次裁决都重新读取配置文件，因此窗口和密钥可在不重启进程时更新。
- 新窗口缩短后，旧 nonce 只在新窗口时长内仍判定重复。
- 新窗口扩大后，即使旧 nonce 行已按较小窗口清理，仍会从不可变审计账本找回
  已接受的 nonce，避免扩大窗口后的重放漏判。

nonce 唯一边界是 `(key_id, nonce)`。登记使用 SQLite `BEGIN IMMEDIATE` 事务和
主键唯一约束，并在同一事务内追加审计记录。并发竞争只有一个请求得到
`ALLOW`，其余稳定得到 `DUPLICATE`，审计里记录
`NONCE_REGISTERED`、`REPLAY_EXISTING` 或 `UNIQUE_CONSTRAINT_CONFLICT`。

## 配置热更新

`config/gateway.json`：

```json
{
  "time_window_seconds": 30,
  "clock_offset_seconds": 0,
  "keys": {
    "hospital-gateway-demo-01": {
      "secret": "replace-this-local-demo-secret",
      "enabled": true
    }
  }
}
```

可接受 `window_seconds`、`allowed_window_seconds` 作为窗口字段别名。

- 配置损坏或写入未完成时，已有进程自动使用上一次有效配置，审计状态为
  `RECOVERED_LAST_KNOWN_GOOD`。
- 进程启动时没有有效配置，则明确拒绝为 `CONFIG_INVALID`，不会崩溃。
- 密钥列表缺失或为空时，请求明确拒绝为 `UNKNOWN_KEY_ID`。
- 建议管理员使用“临时文件 + 原子 rename”更新配置。

## 典型拒绝码

| `reason_code` | 含义 |
| --- | --- |
| `INVALID_REQUEST` | 字段缺失、类型错误或包含危险控制字符 |
| `INVALID_BODY_DIGEST` | 摘要格式错误或与 `body` 不一致 |
| `INVALID_TIMESTAMP` | 时间戳不是合法的非负 epoch 秒 |
| `UNKNOWN_KEY_ID` | `key_id` 不在当前密钥配置中 |
| `SIGNATURE_MISMATCH` | 规范化串的 HMAC-SHA256 不匹配 |
| `TIMESTAMP_OUT_OF_WINDOW` | 时间戳过旧或过新，超出窗口 |
| `NONCE_REPLAY` | 当前窗口内同一密钥标识下 nonce 已使用 |
| `CONFIG_INVALID` | 启动时无有效配置 |
| `STORAGE_BUSY` | SQLite 写竞争超过重试预算，请求未被放行 |
| `AUDIT_UNAVAILABLE` | 紧急审计文件也无法写入 |

SQLite 写竞争会先按配置重试。若仍失败，裁决为 `STORAGE_BUSY`，并将记录写入
`<db>.emergency-audit.jsonl`；下一次数据库可用时自动回填审计账本。

## 审计账本与复核

SQLite 表 `audit_ledger` 保存每次裁决的：

- 规范化签名串副本
- 方法、路径、原始查询串、正文摘要、时间戳、nonce、key_id、signature
- 签名、窗口、nonce 幂等判定和竞争结果
- 最终结论、拒绝码、逻辑处理时刻、窗口配置和配置版本
- `previous_hash`、`record_hash` 形成的 SHA-256 哈希链

`audit_ledger` 上安装 SQLite 触发器，禁止 `UPDATE` 和 `DELETE`。外部审计人员
可以重新执行规范化与 HMAC 验签，并检查哈希链。

HTTP 复核接口：

```bash
# 查看一条记录
curl -sS http://127.0.0.1:8080/v1/audit/<audit_id>

# 独立复核一条记录
curl -sS -X POST http://127.0.0.1:8080/v1/audit/review \
  -H 'Content-Type: application/json' \
  -d '{"audit_id":"<audit_id>"}'

# 复核完整哈希链
curl -sS http://127.0.0.1:8080/v1/audit/verify
```

离线复核：

```bash
python3 scripts/review_audit.py --audit-id <audit_id>
python3 scripts/review_audit.py --verify-all
```

复核返回 `status: CONSISTENT` 或 `INCONSISTENT`，并分别展示 `stored`、
`recomputed` 和链哈希检查结果。

## 异常注入与验收

时钟偏移可通过启动参数注入：

```bash
python3 run_gateway.py --clock-offset 3600
```

窗口配置损坏、密钥缺失、SQLite 写竞争等测试：

```bash
python3 scripts/anomaly_injection.py
```

并发 nonce 测试会真实启动临时 HTTP 端点，同时提交同一签名请求：

```bash
python3 scripts/concurrent_nonce_test.py --requests 16
```

完整自动化测试：

```bash
python3 -m unittest discover -s tests -v
```

确定性样本可重新生成：

```bash
python3 scripts/build_acceptance_fixtures.py
```

## 项目结构

```text
gateway/canonical.py       六段规范化、查询排序、HMAC
gateway/config.py          配置与密钥热加载、故障回退
gateway/storage.py         nonce 事务、审计哈希链、紧急审计队列
gateway/core.py            独立裁决函数、审计复核
gateway/http_api.py        http.server JSON 端点
run_gateway.py             启动入口
scripts/                   请求生成、并发、异常注入、离线复核
tests/                     单元与集成测试
config/gateway.json        本地演示配置
data/gateway.sqlite3       运行时数据库路径
examples/generated/        确定性验收样本
```

## 本地演示安全说明

`config/gateway.json` 中的密钥仅用于本地验收。部署时应改为从受控密钥文件或
密钥管理系统注入，并限制 SQLite、配置文件和紧急审计文件的操作系统权限。
本实现验证传输内容与重放状态，不替代 TLS；生产网关仍应在 TLS 通道上运行。
