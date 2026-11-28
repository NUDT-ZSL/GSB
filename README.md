# 污水处理厂排放监控 HTTP 导出服务

这是一个仅使用 Python 标准库实现的本机 HTTP 服务。它从固定种子生成的监测数据与文件清单出发，支持：

- `application/json` / `text/csv` 内容协商
- `identity` / `gzip` 内容编码协商
- 单区间 `Range` 下载与 `206 Partial Content`
- `If-Range` 强 ETag / HTTP-date 条件校验
- 不可满足范围与非法范围的 `416` 结构化错误
- 无法接受任何表示时的 `406`，并返回全部支持组合与 q 值来源
- 可重复的本地测试客户端与 JSON 校验报告

运行环境为 Python 3.10+，不需要安装第三方依赖。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-520

# 1. 生成确定性数据、gzip 表示与清单
python3 generate_data.py

# 2. 启动回环地址 HTTP 服务
python3 serve.py --host 127.0.0.1 --port 8000

# 3. 另开终端运行仓库内测试客户端
python3 validate_http.py
```

`validate_http.py` 默认会在回环地址临时启动服务并自动关闭；也可以验证已启动的服务：

```bash
python3 validate_http.py --base-url http://127.0.0.1:8000
```

测试报告写入 `reports/validation.json`。当前验收结果为 32 个用例全部通过。

## 项目结构

```text
.
├── generate_data.py             # 确定性数据生成器 CLI
├── serve.py                     # HTTP 服务 CLI
├── validate_http.py             # HTTP 测试客户端与报告生成器
├── wwtp_http/
│   ├── config.py                # 固定种子、站点、时间和协议常量
│   ├── dataset.py               # 数据生成、清单、过滤与文件读取
│   ├── negotiation.py           # Accept / Accept-Encoding 解析与排序
│   ├── range_utils.py           # Range / If-Range 解析
│   ├── representations.py       # CSV / JSON / gzip / ETag
│   └── server.py                # http.server / socketserver 服务
├── data/
│   ├── manifest.json            # 文件清单，静态导出的唯一真值来源
│   ├── monitoring.csv
│   ├── monitoring.csv.gz
│   ├── monitoring.json
│   └── monitoring.json.gz
├── tests/                       # 标准库 unittest 测试
└── reports/validation.json      # 可重复校验报告
```

## 确定性数据与清单

默认参数：

- 固定种子：`20261129`
- 监测点：`WWTP-A1`、`WWTP-B2`、`WWTP-C3`
- 时间范围：`2026-11-01T00:00:00Z` 至 `2026-11-14T23:30:00Z`
- 采样间隔：30 分钟
- 记录总数：2016

字段：

| 字段 | 含义 | CSV 缺失值 | JSON 缺失值 |
| --- | --- | --- | --- |
| `station_id` | 监测点编号 | - | - |
| `timestamp` | UTC 时间 | - | - |
| `cod_mg_l` | COD | 空字段 | `null` |
| `ammonia_n_mg_l` | 氨氮 | 空字段 | `null` |
| `ph` | pH | 空字段 | `null` |
| `flow_m3_h` | 流量 | 空字段 | `null` |
| `note` | 备注 | 空字段 | `null` |

数据中包含逗号、双引号、换行和缺失值的确定性样本，用于验证 CSV 转义。`manifest.json` 为每个数据文件记录：

- `version`
- `length`
- `sha256`
- `etag`
- `last_modified`
- `media_type`
- `content_encoding`

`Last-Modified` 固定为 `Sun, 15 Nov 2026 00:00:00 GMT`，gzip 使用 `mtime=0`，因此重复生成的数据、编码字节和 ETag 完全一致。

校验已有清单和数据：

```bash
python3 generate_data.py --check
python3 generate_data.py --check --json
```

## HTTP 端点

### `GET /api/monitoring`

按监测点与时间段返回监测记录，`/api/export` 是等价别名。

查询参数：

- `station`：监测点编号；同时兼容 `station_id`、`site`
- `start`：ISO-8601 日期或 UTC 时间，起始时间包含
- `end`：ISO-8601 日期或 UTC 时间，结束时间包含

日期形式的 `end` 会覆盖当天完整 UTC 日，例如 `end=2026-11-01` 等价于 `2026-11-01T23:59:59.999999Z`。

示例：

```bash
curl -i \
  -H 'Accept: application/json;q=0.4, text/csv;q=0.8' \
  -H 'Accept-Encoding: gzip' \
  'http://127.0.0.1:8000/api/monitoring?station=WWTP-A1&start=2026-11-01T00:00:00Z&end=2026-11-01T06:00:00Z'
```

无查询参数时返回完整数据集。未知监测点返回 `404 unknown_station`，非法时间返回 `400`。

### `GET /api/files/<name>`

直接提供清单中的原始表示，支持同一套 Range / If-Range 逻辑：

- `/api/files/monitoring.csv`
- `/api/files/monitoring.csv.gz`
- `/api/files/monitoring.json`
- `/api/files/monitoring.json.gz`

`/exports/<name>` 是等价别名。静态文件的长度、ETag 与 Last-Modified 直接取自清单。

### 其他端点

- `GET /api/negotiate`：返回本次请求的协商证据，不发送数据文件
- `GET /health`：数据集版本、记录数、站点、时间段
- `GET /`：端点索引

## 内容协商规则

服务端支持四种表示组合：

- `application/json` + `identity`
- `application/json` + `gzip`
- `text/csv` + `identity`
- `text/csv` + `gzip`

媒体类型和编码分别按最具体的匹配项确定 q 值：

1. `Accept` 中精确媒体类型优先于 `type/*`
2. `type/*` 优先于 `*/*`
3. 显式 `Content-Encoding` 优先于 `*`
4. q=0 明确排除该候选
5. 组合质量为 `media_q * encoding_q`
6. 同质量时依次按媒体 q、编码 q、匹配具体度、客户端声明顺序、服务端顺序打破平局

未发送 `Accept` 时视为 `*/*;q=1`。未发送 `Accept-Encoding` 时默认选择 identity；显式 `gzip` 与隐式 identity 同 q 时选择 gzip；`*;q=1` 也让显式通配符命中的 gzip 在平局时胜出；`identity;q=0` 或 `*;q=0` 可排除 identity。

每个响应的 `X-Negotiation` 头包含：

- 原始 `Accept` / `Accept-Encoding`
- 每个媒体类型的 q 值、匹配来源、是否命中通配符
- 每个编码的 q 值、匹配来源、是否命中通配符
- 所有排序后的表示组合及其 q 值计算方式
- 最终选择与理由

当没有任何可接受的媒体类型或编码时返回 `406`。响应体为 JSON，并在 `supported_representations` 中列出四种组合的媒体 q、编码 q、组合 q 与来源；响应 ETag 同样基于该错误表示内容和编码计算。

## 表示与头部

- JSON 使用 UTF-8、紧凑编码，缺失值为 `null`
- CSV 使用 UTF-8、CRLF 行结束符和标准最小引用规则
- 含逗号的字段会加引号
- 含双引号的字段会将 `"` 转义为 `""`
- 含换行的字段会作为带引号的多行字段输出
- gzip 使用标准库 `gzip.compress(..., mtime=0)`

`ETag` 为强 ETag，摘要输入包括表示字节、媒体类型、内容编码和数据集版本。`Content-Type`、`Content-Encoding`、`Content-Length`、`ETag` 均针对最终发送的表示计算。

## Range 与 If-Range

支持的单区间形式：

```text
Range: bytes=0-99
Range: bytes=100-
Range: bytes=-64
```

可满足区间返回：

- `206 Partial Content`
- `Content-Range: bytes start-end/length`
- 与当前表示逐字节一致的区间内容
- 精确的 `Content-Length`
- 与完整表示相同的 ETag

`end` 超过资源长度时会被截断到最后一个字节。起点越界、后缀为 0、起点大于终点、零长度资源返回 `416`。

以下情况也返回 `416`：

- 语法非法，例如 `bytes=abc`
- 多区间，例如 `bytes=0-1,4-5`
- 非 bytes 单位，例如 `items=0-1`

`416` 响应包含 `Content-Range: bytes */length`，响应体是带 `error.code`、原始 Range、资源总长度和资源 ETag 的 JSON。

对于 `/api/monitoring` 的范围请求，如果 identity 可接受，服务端会优先选择 identity 表示，使 Range 偏移直接对应未压缩导出文件。只有客户端显式排除 identity（例如 `identity;q=0`）时，才在 gzip 表示上执行字节范围。静态 `.gz` 文件的 Range 始终对应压缩文件的字节。

`If-Range` 仅在同时存在 `Range` 时生效：

- 强 ETag 与当前 ETag 完全相等：应用 Range，返回 `206`
- HTTP-date 与当前 `Last-Modified` 完全相等：应用 Range，返回 `206`
- 强 ETag 不相等或日期不相等：忽略 Range，返回完整 `200`
- 弱 ETag、非法 ETag 或非法日期：忽略 Range，返回完整 `200`

响应头 `X-If-Range-Evaluation` 会给出本次 If-Range 判断的简短原因。

## 自动化验收

```bash
python3 validate_http.py
```

测试客户端会核对：

- 显式 q 值、通配符、q=0 与编码取舍
- CSV 逗号、双引号、换行、缺失字段
- gzip 解压后与 identity 字节一致
- `bytes=start-end`、`bytes=start-`、`bytes=-suffix` 和越界截断
- 206 的 Content-Range、Content-Length 与逐字节内容
- 416 的总长度、结构化错误与 ETag
- If-Range 的强 ETag、HTTP-date、过期值和非法值分支
- 406 的类型/编码组合和 q 值来源
- 静态清单文件与清单 ETag、长度、Last-Modified
- 默认导出与清单原始文件逐字节一致

报告为确定性 JSON，不写入动态端口或当前时间。失败用例返回非零退出码，并打印失败断言。

运行单元测试：

```bash
python3 -m unittest discover -s tests -v
```

当前共 38 个单元测试，覆盖协商、Range、If-Range、表示序列化、确定性清单和 HTTP 集成路径。
