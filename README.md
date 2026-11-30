# 塘口多段上传归档服务

这是一个仅使用 Python 3 标准库实现的本地上传会话内核与对象存储服务。服务面向水产养殖塘口的录像、监测日志归档：大对象按段上传，SQLite 持久化会话和分段清单，全部分段到齐后按段号合并，并通过单个数据库事务原子切换可见版本。取消或超时的会话会清除分段、暂存文件和临时对象，不会产生可见对象。

## 快速启动

```bash
cd /path/to/workspace
python3 -m pondstore --host 127.0.0.1 --port 8080 --data-dir ./runtime
```

也可以使用：

```bash
./run.sh --port 8080
```

服务启动时会自动创建：

```text
runtime/
  state.sqlite3        # 会话、分段清单、事件、对象版本、逻辑时钟
  segments/            # 已验收的正式分段
  staging/             # 正在接收的临时分段，启动时清空
  tmp/                 # 每个上传会话的临时对象目录
  objects/             # 已完成对象的不可变版本文件
```

要求 Python 3.10+，无第三方依赖。

## 摘要策略

摘要算法由“对象类别 + 段号”共同决定：

| 类别 | 奇数段 | 偶数段 |
| --- | --- | --- |
| 录像 `video` | CRC32C | SHA-256 |
| 日志 `log` | SHA-256 | CRC32C |

服务返回的规范摘要字符串为：

```text
crc32c:12345678
sha256:64位小写十六进制
```

客户端可以把摘要放在 `X-Segment-Digest` 头中，也可以使用 `crc32c:<hex>`、`sha256:<hex>`、`algorithm=payload`、裸十六进制或 base64 载荷。SHA-256 允许至少 8 位的十六进制前缀。接口响应中的 `part_algorithms` 会直接列出每个期望段号的算法，避免客户端猜规则。

CRC32C 采用 Castagnoli 多项式 `0x82F63B78`。标准向量 `b"123456789"` 的结果为 `e3069283`。

## HTTP API

所有 JSON 成功响应都含 `"code":"OK"`，业务失败响应含稳定的 `E_xxx` 业务码。

### 会话与分段

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/uploads` | 创建上传会话 |
| `GET` | `/api/uploads/{session_id}` | 从 SQLite 查询已收/缺失/建议重传段号 |
| `POST` / `PUT` | `/api/uploads/{session_id}/parts/{n}` | 提交第 `n` 段 |
| `POST` | `/api/uploads/{session_id}/parts?partNumber={n}` | 查询参数形式的段号 |
| `POST` | `/api/uploads/{session_id}/complete` | 合并并切换可见版本 |
| `POST` / `DELETE` | `/api/uploads/{session_id}/cancel` | 取消并清理 |
| `GET` | `/api/uploads/{session_id}/evidence` | 导出生命周期与一致性证据 |
| `POST` | `/api/maintenance/cleanup` | 到期会话清理 |
| `GET` | `/api/clock` | 当前逻辑时钟 |
| `GET` | `/api/digest-policy?category=video&part_number=1` | 查询单段摘要规则 |

创建会话：

```http
POST /api/uploads
Content-Type: application/json

{
  "bucket": "pond-archive",
      "key": "camera/pond-1/2026-12-01.mp4",
  "content_type": "video/mp4",
  "category": "video",
  "expected_parts": 4,
  "lease_deadline": 100,
  "expected_merge_digest": "sha256:..."
}
```

`category` 可写 `video`（或 `recording`）和 `log`（或 `monitoring`）；也可由 `video/*`、`text/*`、`application/json` 推导。`expected_parts` 必须是正整数。`lease_deadline` 是逻辑整点，省略时默认为创建时刻后 3600。`expected_merge_digest` 是合并后完整字节的 SHA-256，可省略；还可用 `expected_object_digest` 或 `expected_object_sha256`。上述 `content_type`、`category`、`expected_parts` 也可放在嵌套的 `metadata` 对象中。

成功返回 `201`，包含：

```json
{
  "code": "OK",
  "session_id": "upl_...",
  "upload_id": "tmp_...",
  "status": "in_progress",
  "accepted_parts": [],
  "missing_parts": [1, 2, 3, 4],
  "retry_parts": [1, 2, 3, 4],
  "part_algorithms": {
    "1": "crc32c",
    "2": "sha256",
    "3": "crc32c",
    "4": "sha256"
  },
  "lease_deadline": 100
}
```

同一 `bucket + key` 已有 `in_progress` 会话时返回 `409 E_SESSION_CONFLICT`，并带 `existing_session_id`、`existing_upload_id`，不会覆盖在途分段。

### 提交分段

大文件推荐直接发送原始字节，服务流式写入 `staging/`，不会把整段读入内存：

```http
PUT /api/uploads/{session_id}/parts/2
Content-Type: application/octet-stream
X-Segment-Digest: sha256:...

<part bytes>
```

也支持 `Transfer-Encoding: chunked`。小段可用 JSON：

```json
{
  "part_number": 2,
  "data_base64": "...",
  "digest": "sha256:..."
}
```

服务先重算摘要再决定是否原子落位：

- 摘要不符：`422 E_SEGMENT_DIGEST`，不保留分段。
- 同段号、同内容：`200`，`"idempotent": true`。
- 同段号、不同内容：`409 E_SEGMENT_CONFLICT`，原分段不变。
- 段号小于 1 或大于 `expected_parts`：`400 E_INVALID_PART`。
- 已取消、超时或已完成会话再提交：`410 E_SESSION_CLOSED`。

并发提交使用 SQLite `BEGIN IMMEDIATE`、主键约束和会话锁协作。不同段可并发接收；同段号只有一个写入事务胜出，其他请求得到幂等或冲突结果。

### 断点续传

```http
GET /api/uploads/{session_id}
```

响应包含 `status`、`accepted_parts`、`missing_parts`、`retry_parts`、`accepted_count`。这些字段每次均从 SQLite 读取，进程重启后保持一致。取消或超时后 `accepted_parts` 为空且 `available` 为 `false`。

### 完成合并

```http
POST /api/uploads/{session_id}/complete
Content-Type: application/json

{
  "expected_merge_digest": "sha256:...",
  "expected_manifest_digest": "sha256:..."
}
```

两个摘要均可省略。`expected_merge_digest` 是完整合并字节的 SHA-256；`expected_manifest_digest` 是规范分段清单的 SHA-256。完成流程：

1. 校验会话未关闭且段号 1..N 全部到齐，否则返回 `409 E_INCOMPLETE`。
2. 按段号升序读取分段，逐段重新计算摘要和大小。
3. 同步计算整对象 SHA-256，生成规范分段摘要清单与合并顺序摘要。
4. 任一重算摘要或期望摘要不符返回 `422 E_MERGE_DIGEST`，不产生可见版本。
5. 将合并临时文件原子移动为不可变版本文件，再用一个 SQLite 事务写入版本、切换 `current_objects` 指针并标记会话完成。

返回示例：

```json
{
  "code": "OK",
  "status": "completed",
  "version_id": "v1",
  "version_no": 1,
  "object_sha256": "sha256:...",
  "merge_order_digest": "sha256:...",
  "size_bytes": 866338,
  "part_count": 4,
  "segment_manifest": [...],
  "visible": true
}
```

同一对象后续完成会生成 `v2`、`v3` 等版本。旧版本元数据和内容永久保留可查，当前版本通过数据库指针原子切换。

### 取消与超时

```http
POST /api/uploads/{session_id}/cancel
```

取消进行中的会话会把状态置为 `cancelled`，删除该会话所有分段、暂存文件和临时对象，不创建对象版本。重复取消返回幂等成功。

超时清理：

```http
POST /api/maintenance/cleanup
Content-Type: application/json

{"logical_time": 106}
```

清理所有 `lease_deadline < logical_time` 的进行中会话，语义与取消一致，状态为 `expired`。逻辑时钟只前进不后退；`logical_time` 省略时会自动前进一格。响应列出全部被清理的会话标识。

### 对象与版本

对象键应作为一个 URL 段进行百分号编码：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/objects/{bucket}/{urlencoded-key}` | 当前版本元数据 |
| `GET` | `/api/objects/{bucket}/{urlencoded-key}/content` | 当前版本内容 |
| `GET` | `/api/objects/{bucket}/{urlencoded-key}/versions` | 全部版本 |
| `GET` | `/api/objects/{bucket}/{urlencoded-key}/versions/{version_id}` | 指定版本元数据 |
| `GET` | `/api/objects/{bucket}/{urlencoded-key}/versions/{version_id}/content` | 指定版本内容 |
| `GET` | `/api/object?bucket=...&key=...` | 查询参数形式的元数据 |
| `GET` | `/api/object/versions?bucket=...&key=...` | 查询参数形式的版本列表 |
| `GET` | `/api/object/content?bucket=...&key=...&version=v1` | 查询参数形式的内容 |

内容响应带 `Content-Type`、`Content-Length`、`ETag`、`X-Object-Version` 和 `X-Object-Digest`。也支持 `HEAD`。

### 生命周期证据

```http
GET /api/uploads/{session_id}/evidence
```

返回：

- `events`：创建、分段接收、幂等命中、冲突、摘要拒绝、完成、取消、超时、合并摘要拒绝等事件及逻辑时刻。
- `accepted_segments`：持久化分段清单。
- `merge_order_manifest`：按段号排序的算法、摘要、大小清单。
- `merge_order_digest`：规范清单 SHA-256。
- `object_sha256`：合并后整对象 SHA-256。
- `final_visible_version`：最终版本标识、当前可见性及版本元数据。
- `integrity`：数据库段号与磁盘分段文件集合是否一致、缺失文件、临时对象是否清理、完成清单是否可复算等检查。

## 稳定业务码

| 业务码 | HTTP | 场景 |
| --- | --- | --- |
| `E_SESSION_CONFLICT` | 409 | 同桶键已有未完成会话 |
| `E_SESSION_NOT_FOUND` | 404 | 会话不存在 |
| `E_SEGMENT_DIGEST` | 422 | 客户端摘要与重算摘要不符 |
| `E_SEGMENT_CONFLICT` | 409 | 同段号已有不同内容 |
| `E_SESSION_CLOSED` | 410 | 已取消/超时/完成会话仍被写入或合并 |
| `E_MERGE_DIGEST` | 422 | 分段重算或合并期望摘要不符 |
| `E_INVALID_PART` | 400 | 段号非法 |
| `E_INVALID_PART_COUNT` | 400 | 期望总段数非正 |
| `E_INCOMPLETE` | 409 | 未收齐全部段就合并 |
| `E_ALREADY_COMPLETED` | 409 | 已完成会话再次完成或取消 |
| `E_INVALID_REQUEST` | 400 | 请求格式、字段或逻辑时间非法 |
| `E_INVALID_CATEGORY` | 400 | 无法识别录像/日志类别 |
| `E_OBJECT_NOT_FOUND` | 404 | 没有可见对象或指定版本 |
| `E_NOT_FOUND` | 404 | 未定义路由 |
| `E_INTERNAL` | 500 | 非业务内部错误 |

异常请求不会终止服务，后续合法请求仍可正常处理。

## 样本与验收

生成确定性分段与摘要向量：

```bash
python3 samples/generate_samples.py
```

样本位于 `samples/video/`、`samples/log/`，摘要和整对象摘要位于 `samples/vectors.json`。录像样本共 4 段，覆盖两种算法与乱序上传。

运行全部 HTTP 集成测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖标准 CRC32C/SHA-256 向量、创建冲突、摘要拒绝、幂等与冲突、乱序续传、服务重启、并发不同段、同段并发竞争、合并版本、旧版本读取、取消/超时清理、异常后继续服务、样本端到端核验。

服务启动后可运行演示客户端：

```bash
python3 samples/demo_client.py --base-url http://127.0.0.1:8080
```

## 一致性设计

- SQLite 是唯一权威状态源；查询不依赖进程内缓存。
- 分段先写唯一暂存文件，摘要通过后在会话锁与 `BEGIN IMMEDIATE` 事务内原子 `rename` 并写入数据库行。
- 同段号由 `(session_id, part_number)` 主键约束保证唯一。
- 启动时删除无数据库行对应的正式分段文件和无主暂存文件，确保已收段号集合与磁盘正式分段一致。
- 完成对象先写临时文件，再原子移动到不可变对象路径；版本行和当前指针在同一事务中提交。
- 取消/超时先提交终态并删除分段行，再清理分段、暂存和临时对象目录。
- 本地服务按单进程多线程部署；SQLite WAL 与 `synchronous=FULL` 用于持久化和并发写安全。
