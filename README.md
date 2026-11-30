# 入场核验契约兼容门禁

本仓库提供一个可离线反复运行的内核，用来回答：

> 当前提供者 OpenAPI 变更是否会让闸机固件或票务前台读不到票、验错票？

内核会解析提供者 OpenAPI 与消费者期望契约，归一字段并应用字段映射，生成兼容矩阵，启动本地提供者桩执行真实 HTTP 契约样例，最后按消费者等级与兼容级别输出阻断、告警或带理由代码的豁免证据。

## 安装与运行

要求 Python 3.10+。

```bash
python3 -m pip install -r requirements.txt
```

运行兼容夹具：

```bash
python3 -m admission_gate run \
  fixtures/compatible/contracts \
  fixtures/compatible/policy.yaml \
  ci-compatible-001
```

运行破坏性夹具：

```bash
python3 -m admission_gate run \
  fixtures/breaking/contracts \
  fixtures/breaking/policy.yaml \
  ci-breaking-001
```

也可使用命名参数：

```bash
python3 -m admission_gate run \
  --contracts fixtures/breaking/contracts \
  --policy fixtures/breaking/policy.yaml \
  --ci-commit ci-breaking-001 \
  --evidence-dir ./evidence \
  --json
```

### 退出码

- `0`：放行；可能存在告警或策略豁免。
- `1`：存在阻断项。
- `2`：命令行参数错误。
- `3`：契约、策略或执行结构错误，门禁裁决已终止。
- `4`：历史查询未找到证据。

## 契约目录

默认在契约目录中自动发现提供者、消费者、字段映射和示例文件：

```text
contracts/
├── provider.yaml
├── mappings.yaml
├── examples.yaml
└── consumers/
    ├── gate_firmware.yaml
    └── ticket_desk.yaml
```

也可显式指定：

```bash
python3 -m admission_gate run \
  contracts policy.yaml commit-001 \
  --provider contracts/provider.yaml \
  --mappings contracts/mappings.yaml
```

### 字段映射

映射把不同版本中的字段名归一到同一逻辑字段，同时保留原始文件和 JSON Pointer：

```yaml
field_mappings:
  - id: ticket-identifier
    logical: ticketId
    aliases: [ticketId, ticketCode, ticket_id]
    locations: [request.body, response.*.body]
```

`locations` 支持 `*` 通配。兼容矩阵中每个字段同时保留：

- `field_path`：归一后的逻辑路径。
- `raw_consumer_path` / `raw_provider_path`：两侧原始路径。
- `consumer_source` / `provider_source`：原始文件、JSON Pointer 与原始字段路径。

### 消费者期望契约

消费者文件支持两种写法：`operations` 列表，或按 `"METHOD /path"` 键控的对象。请求参数与请求/响应体使用 JSON Schema 风格：

```yaml
consumer:
  id: gate_firmware
  tier: critical
  version: 1.0.0
operations:
  - path: /v1/admission/verify
    method: POST
    request:
      parameters:
        query:
          deviceId:
            required: true
            schema:
              type: string
              enum: [AUTO, MANUAL]
      body:
        type: object
        additionalProperties: false
        required: [ticketCode, gateId]
        properties:
          ticketCode:
            type: string
            enum: [T-1, T-2, T-3]
          gateId:
            type: string
    responses:
      "200":
        body:
          type: object
          required: [admission, ticketCode]
          properties:
            admission:
              type: string
              enum: [ADMITTED, REJECTED, EXCEPTION]
            ticketCode:
              type: string
```

消费者文件内可带 `examples` / `samples`；外部 `examples.yaml` 可用 `consumer` 字段关联消费者：

```yaml
examples:
  - consumer: gate_firmware
    name: peak-hour-old-device
    operation: POST /v1/admission/verify
    request:
      query: {deviceId: AUTO}
      body: {ticketCode: T-1, gateId: G-01}
    expected_response:
      status: 200
      compare: false
```

## 兼容策略

策略按消费者等级与兼容级别组合裁决。兼容级别严重度、各变更类型的级别和合并优先级均来自策略表：

```yaml
policy_version: "1"
levels:
  compatible: 0
  warning: 1
  breaking: 2
allowed_types: ["string", "integer", "number", "boolean", "object", "array", "null"]
change_levels:
  type_changed: breaking
  field_renamed: breaking
  enum_removed: breaking
  required_added: {request: breaking, response: compatible}
  default_changed: warning
  nullable_added: {request: compatible, response: warning}
change_priorities:
  type_changed: 100
  field_renamed: 99
  enum_removed: 90
  required_added: 80
  default_changed: 50
rules:
  - consumer_tier: critical
    compatibility_level: breaking
    decision: block
    reason_code: CRITICAL_BREAKING
  - consumer_tier: critical
    compatibility_level: warning
    decision: warn
    reason_code: CRITICAL_WARNING
  - consumer_tier: standard
    compatibility_level: warning
    decision: exempt
    reason_code: STANDARD_WARNING_WAIVED
    message: desk warning covered by release waiver
default_decision: block
default_reason_code: NO_MATCHING_POLICY_RULE
```

同一字段出现多个不兼容项时，矩阵保留全部 `issues`，并按 `change_priorities` 中最高优先级的非兼容项归并 `compatibility_level`，而不是直接按严重度或数组顺序取最大项。豁免规则必须提供 `reason_code`。未命中任何规则的组合使用缺省阻断，并在门禁结论的 `default_reasons` 和 `message` 中说明。

## 契约测试与本地桩

内核会从消费者契约生成请求样例，覆盖：

- 所有必填请求字段。
- 请求与响应枚举的每个声明值。
- 数值最小/最大值、排他边界、字符串长度边界和数组长度边界。
- 消费者提供的显式示例。

每次样例都通过真实 HTTP 调用本地提供者桩。桩使用当前 OpenAPI 校验路径、查询参数、请求头和 JSON 请求体；成功时按提供者响应 Schema 生成响应，再由消费者响应契约校验。失败记录包含 `phase`、`field_path` 和错误信息。

独立启动桩：

```bash
python3 stub_server.py --provider fixtures/compatible/contracts/provider.yaml
```

也可把已启动桩交给门禁：

```bash
python3 -m admission_gate run \
  fixtures/compatible/contracts \
  fixtures/compatible/policy.yaml \
  ci-001 \
  --stub-base-url http://127.0.0.1:18080
```

## 证据与历史

默认写入 `evidence/`：

- `evidence/<CI>.gate.json`：最新规范证据文件。
- `evidence/.runs/<CI>/<time_ns>.json`：同一提交的运行归档，内容与规范文件一致。

证据包含：

- `contracts`：契约解析摘要、操作、字段计数、映射和输入摘要。
- `compatibility_matrix`：每个操作/字段的逐项兼容结论与策略裁决。
- `contract_tests`：每个样例的请求、响应、通过/失败和失败字段路径。
- `affected_consumers` / `affected_items`：受影响消费者、具体操作、字段路径、兼容级别、直接破坏/消费者声明不一致分类、裁决和理由代码。
- `gate`：阻断/放行结论、告警数、豁免数、缺省规则原因。
- `parse.errors`：结构错误文件与 JSON Pointer；存在错误时 `conclusion=error` 且 `release_allowed=false`。

证据不写入时间戳、端口或运行耗时；同提交、同输入重复运行会生成字节稳定的规范证据。历史查询按文件写入时间选择最新一份：

```bash
python3 -m admission_gate history --ci-commit ci-breaking-001
python3 -m admission_gate history --ci-commit ci-breaking-001 --all --json
```

比较两次裁决：

```bash
python3 -m admission_gate compare ci-compatible-001 ci-breaking-001 --json
```

输出 `added_blocks`、`removed_blocks`、受影响消费者新增/解除/变化，以及实际使用的 base/target 证据来源。

## 结构错误

以下问题会终止门禁裁决，不会输出放行结论：

- OpenAPI `paths` 或操作路径缺失/非法。
- 本地或外部 `$ref` 无法解析。
- Schema 类型不在策略 `allowed_types` 内。
- `$ref` 环、Schema/参数/响应结构非法。

错误示例：

```bash
python3 -m admission_gate run \
  fixtures/invalid/contracts \
  fixtures/compatible/policy.yaml \
  invalid-001 --json
```

## 独立复核与测试

独立检查器不导入内核模块，只读取证据并核对受影响清单完整性、矩阵覆盖、豁免理由、门禁结论与失败字段路径：

```bash
python3 independent_check.py evidence/ci-breaking-001.gate.json
```

运行完整测试：

```bash
python3 -m unittest discover -s tests -v
```

验收夹具：

- `fixtures/compatible`：24 个契约样例全部通过，门禁放行。
- `fixtures/breaking`：闸机固件被阻断，票务前台命中标准告警豁免；字段改名、类型漂移、枚举收缩、必填新增、默认值和可空性变化均有证据。
- `fixtures/invalid`：未解析引用和非法字段类型均输出文件 + JSON Pointer，并终止裁决。

