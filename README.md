# 航空维修软件发布准入审核器

本仓库提供一个仅依赖 Python 3 标准库的本地审核工具，用于把发动机孔探辅助软件、工卡电子签署服务、航材验收接口等制品送上机坪侧部署环境前，逐件给出 **准入 / 人工复核 / 隔离** 结论，并把判定依据写入可独立复算的 SQLite 证据账本。

工具不会因为单个制品缺字段、签名缺失、来源证明为空或依赖清单异常而中断整批处理；异常制品会带业务错误码进入隔离或降级路径，其他制品继续审核。

## 快速开始

要求：Linux / WSL Ubuntu，Python 3.11+，不需要第三方包、外部服务或系统组件。

```bash
# 1. 标准 HMAC-SHA256 签名向量自检（RFC 4231）
python3 review.py selftest

# 2. 执行样本批次，写入 build/review.sqlite3，并导出完整证据账本
python3 review.py run --export build/verdicts.json

# 3. 按制品编号查询单条证据链
python3 review.py query --artifact TASK-SIGN-002
python3 review.py query --artifact TASK-SIGN-002 --json

# 4. 仅从账本重放，比较记录裁决与重放裁决
python3 review.py replay
python3 review.py replay --json

# 5. 删除规范化中间结果，强制从追加式账本事件重建并重放
python3 review.py replay --clear-intermediate --rebuild

# 6. 导出 / 列出批次
python3 review.py export --output build/ledger-export.json
python3 review.py batches
```

默认路径：

- 制品目录：`samples/artifacts`
- 准入策略：`samples/policy/admission_policy.json`
- 依赖白名单：`samples/policy/dependency_allowlist.json`
- SQLite 账本：`build/review.sqlite3`

也可以使用模块入口：

```bash
python3 -m release_reviewer run --export build/verdicts.json
```

## 仓库结构

```text
review.py                         # 命令行入口
release_reviewer/
  canonical.py                    # 规范化 JSON、SHA-256
  signature.py                    # 签名覆盖范围、截断、内容一致性核验
  provenance.py                   # 来源字段、构建日志摘要核验
  dependencies.py                 # 物料段、依赖清单、白名单核验
  policy.py                       # 策略加载、条款匹配、最严格结论裁决
  engine.py                       # 单制品与整批审核
  ledger.py                       # SQLite、哈希链、导出、查询、重放
  cli.py                          # 命令行
  vectors.py                      # 标准签名向量自检
samples/
  artifacts/<制品编号>/           # 制品记录、内容、来源证明、日志、依赖清单
  policy/admission_policy.json    # 准入策略表
  policy/dependency_allowlist.json
  policy/signature_vectors.json   # RFC 4231 HMAC-SHA256 标准向量
  expected-decisions.json         # 16 个样本的期望裁决
tools/generate_samples.py         # 确定性重生成样本
tests/test_reviewer.py            # 验收测试
```

## 每个制品的输入

每个制品目录包含：

```text
artifact.json       声明摘要、签名、流水线/构建/提交字段
payload.bin         制品内容
provenance.json     构建来源证明
build-log.json      构建日志
dependencies.json   依赖清单
```

`artifact.json` 关键字段：

```json
{
  "artifact_id": "ENG-BORE-001",
  "artifact_class": "engine-borescope",
  "payload": "payload.bin",
  "declared_sha256": "<payload 原始字节的 SHA-256>",
  "declared_size": 302,
  "pipeline_id": "pipe-borescope-release-v3",
  "build_number": "B-ENG-2026-0001",
  "commit": "<40 位提交标识>",
  "build_log_sha256": "<build-log.json 原始字节的 SHA-256>",
  "provenance_file": "provenance.json",
  "build_log_file": "build-log.json",
  "dependencies_file": "dependencies.json",
  "signature": {
    "algorithm": "HMAC-SHA256",
    "key_id": "av-release-hmac-v1",
    "covered_fields": ["artifact_id", "sha256", "size", "pipeline_id", "build_number", "commit"],
    "signed": {
      "artifact_id": "ENG-BORE-001",
      "sha256": "<声明摘要>",
      "size": 302,
      "pipeline_id": "pipe-borescope-release-v3",
      "build_number": "B-ENG-2026-0001",
      "commit": "<40 位提交标识>"
    },
    "value": "<HMAC-SHA256 十六进制>"
  }
}
```

`provenance.json` 关键字段：

```json
{
  "pipeline_id": "pipe-borescope-release-v3",
  "build_number": "B-ENG-2026-0001",
  "commit": "<40 位提交标识>",
  "build_log_sha256": "<build-log.json 原始字节的 SHA-256>",
  "artifact": {
    "artifact_id": "ENG-BORE-001",
    "sha256": "<声明摘要>",
    "size": 302,
    "build_number": "B-ENG-2026-0001"
  },
  "materials": [
    {"name": "openssl", "version": "3.0.2", "license": "Apache-2.0"}
  ]
}
```

`dependencies.json`：

```json
{
  "dependencies": [
    {"name": "openssl", "version": "3.0.2", "license": "Apache-2.0"}
  ]
}
```

依赖与物料段按 `name + version` 精确对应；依赖白名单版本支持 `*` 与通配模式（例如 `3.12.*`）。

## 签名与摘要复算口径

规范化 JSON 固定为：

```python
json.dumps(value, ensure_ascii=False, sort_keys=True,
           separators=(",", ":"), allow_nan=False).encode("utf-8")
```

签名消息只由 `covered_fields` 指定的字段组成：

```text
message = canonical_json({field: signature.signed[field]
                          for field in signature.covered_fields})
value   = HMAC-SHA256(key_hex, message)
```

核验顺序：

1. `signature` 是否存在；`value` 是否为空、是否为合法十六进制、字节数是否为 32。
2. 算法是否为策略允许的 `HMAC-SHA256`，`key_id` 是否在受信密钥表。
3. `covered_fields` 集合是否与策略要求的六个字段完全一致。
4. 按 `signed` 中的值重算 HMAC，确认签名字节有效。
5. 逐字段比较 `signature.signed` 与制品记录；任何偏离都记录具体字段。
6. 重新计算 `payload.bin` 原始字节的 SHA-256，与 `declared_sha256` 比较。

构建日志摘要按 `build-log.json` **原始字节**计算，不做重新序列化；因此日志文件任意字节变化都会导致摘要偏离。

## 判定模型

策略表 `admission_policy.json` 为每个规则指定：

```json
{"id": "DEP-ISO-ALLOWLIST", "stage": "dependency",
 "finding": "DEP_NOT_ALLOWLISTED", "outcome": "isolate",
 "clause": "依赖名称或版本不在批准白名单时隔离"}
```

规则可限定 `stage`、`finding`、`field_in`、`artifact_classes`、`artifact_ids`、`dependency_name_in`。同一发现可以同时命中多条规则。

严格度固定为：

```text
admit (0) < manual_review (1) < isolate (2)
```

裁决算法：

1. 收集所有制品发现。
2. 对每个发现匹配全部策略条款。
3. 触发条款按严格度取最大值；同等严格度按策略表顺序、再按条款编号稳定排序。
4. `manual_review` 永远不会被自动升格为 `admit`；策略加载时强制要求启用该不变量。
5. 输出 `clauses`、`conflict`、`resolution=maximum_strictness`，供审核员说明“为什么不是准入”。

因此组合情形有唯一结果：

- 签名有效 + 来源证明字段不一致 → 来源证明条款生效，至少人工复核；若命中身份/日志/空证明条款则隔离。
- 签名有效 + 依赖越界 → 依赖条款生效，越界白名单命中隔离。
- 人工复核 + 隔离同时触发 → 隔离。

## 证据账本

SQLite 表：

| 表 | 内容 |
|---|---|
| `meta` | 批次号、输入指纹、策略/白名单摘要、账本头、账本总摘要、汇总 |
| `policy_snapshot` | 本批次使用的策略与白名单快照 |
| `input_manifest` | 每个输入文件的逻辑路径、SHA-256、大小 |
| `artifact_facts` | 声明/实际摘要、签名中间值摘要、来源字段比对、依赖事实 |
| `artifact_results` | 最终裁决、严格度、冲突标记、触发条款、发现 |
| `evidence_steps` | 每条发现命中每条策略条款的步骤及步骤摘要 |
| `dependency_risks` | 依赖名、版本、许可、命中准入条款、白名单条款 |
| `ledger_entries` | 追加式哈希链事件：批次、事实、发现、裁决、封存 |
| `replay_results` | 最近一次重放的记录裁决/重放裁决比对 |

账本条目哈希：

```text
entry_hash = SHA-256(prev_hash_hex + "\n" + canonical_json(payload))
```

第一条的 `prev_hash` 为 64 个 `0`。最后一条 `ledger_seal` 记录前序条目数量和前序摘要；`ledger_head` 是封存条目哈希，`ledger_digest` 是全部条目哈希串接后的 SHA-256。

`artifact_facts` 中保存：

- `payload.declared_sha256` / `payload.actual_sha256`
- `signature.value_sha256` / `signature.message_sha256`
- `provenance.comparisons` 逐字段 `record` / `provenance` / `match`
- `build_log.record_sha256` / `build_log.provenance_sha256` / `build_log.sha256`
- `dependencies.entries`、`materials_available`、`risk_count`

### 从账本重放

`replay` 不需要制品目录、内容文件或构建日志：

1. 读取 `ledger_entries`，验证序号连续、`prev_hash`、`entry_hash`、封存条目、账本头与总摘要。
2. 从 `batch` / `artifact_fact` / `finding` / `decision` 事件重建每件制品的事实、发现和记录裁决。
3. 读取账本内 `policy_snapshot`，重新执行条款匹配与最严格度裁决。
4. 逐件比较记录裁决、严格度和完整触发条款列表。

删除中间结果后再重建：

```bash
python3 review.py replay --clear-intermediate --rebuild
python3 review.py replay --json
```

`--clear-intermediate` 删除 `artifact_facts`、`artifact_results`、`evidence_steps`、`dependency_risks`，但保留 `ledger_entries`、策略快照和输入清单；`--rebuild` 从事件重建规范化表。测试会逐字段比较删除前与重建后的导出结果。

## 样本裁决矩阵

`python3 review.py run` 的期望结果：

| 制品 | 场景 | 裁决 | 主要发现 |
|---|---|---|---|
| ENG-BORE-001 | 干净制品 | 准入 | 无 |
| ENG-BORE-002 | 二进制内容被替换 | 隔离 | `DIGEST_MISMATCH` |
| ENG-BORE-003 | 签名截断 | 隔离 | `SIG_TRUNCATED` |
| ENG-BORE-004 | 签名覆盖字段缺失 | 隔离 | `SIG_COVERAGE_MISMATCH` |
| TASK-SIGN-001 | 干净制品 | 准入 | 无 |
| TASK-SIGN-002 | 来源流水线标识不一致，签名有效 | 人工复核 | `PROV_FIELD_MISMATCH` |
| TASK-SIGN-003 | 依赖越界，签名有效 | 隔离 | `DEP_NOT_ALLOWLISTED` |
| TASK-SIGN-004 | 签名覆盖的摘要与记录不一致 | 隔离 | `SIG_CONTENT_MISMATCH` |
| MAT-ACCEPT-001 | 干净制品 | 准入 | 无 |
| MAT-ACCEPT-002 | 依赖许可字段为空 | 隔离 | `DEP_LICENSE_MISSING` |
| MAT-ACCEPT-003 | 来源证明为空 | 隔离 | `PROV_EMPTY`、`DEP_MATERIALS_UNAVAILABLE` |
| MAT-ACCEPT-004 | 签名字节缺失 | 隔离 | `SIG_MISSING` |
| MAT-ACCEPT-005 | 重复依赖 + 空白许可 | 隔离 | `DEP_DUPLICATE`、`DEP_LICENSE_MISSING` |
| MAT-ACCEPT-006 | 依赖未出现在物料段 | 人工复核 | `DEP_MATERIAL_MISMATCH` |
| MAT-ACCEPT-007 | 构建编号无法回指同一制品 | 人工复核 | `PROV_BUILD_UNLINKED`、`PROV_FIELD_MISMATCH` |
| MAT-ACCEPT-008 | 来源证明制品摘要不一致 | 隔离 | `PROV_FIELD_MISMATCH` (`artifact.sha256`) |

汇总：总数 16，准入 3，人工复核 3，隔离 10。

`samples/expected-decisions.json` 是测试使用的机器可读矩阵；`tools/generate_samples.py` 可确定性重建全部样本。

若同一批次出现重复制品编号，工具不会中止整批：重复项会追加 `INPUT_ARTIFACT_ID_DUPLICATE`（`E_INPUT_005`），账本使用 `制品编号#目录名` 作为唯一键并隔离这些制品。

## 业务错误码

每个发现都带 `code` 与 `error_code`。主要错误码：

| 错误码 | 发现代码 | 含义 |
|---|---|---|
| `E_SIG_001` | `SIG_MISSING` | 签名字节缺失 |
| `E_SIG_002` | `SIG_TRUNCATED` | 签名截断或非法十六进制 |
| `E_SIG_004` | `SIG_UNTRUSTED_KEY` | 密钥标识不受信 |
| `E_SIG_005` | `SIG_COVERAGE_MISMATCH` | 签名覆盖字段与策略不一致 |
| `E_SIG_006` | `SIG_INVALID` | HMAC 与覆盖内容不匹配 |
| `E_SIG_007` | `SIG_CONTENT_MISMATCH` | 签署内容与制品记录不一致 |
| `E_DIG_001` | `DIGEST_MISMATCH` | 内容摘要偏离声明 |
| `E_PROV_002` | `PROV_EMPTY` | 来源证明为空 |
| `E_PROV_004` | `PROV_FIELD_MISSING` | 来源证明缺字段 |
| `E_PROV_005` | `PROV_FIELD_MISMATCH` | 来源字段与记录不一致 |
| `E_PROV_006` | `PROV_BUILD_UNLINKED` | 构建编号不能回指同一制品 |
| `E_PROV_008` | `PROV_LOG_MISMATCH` | 构建日志摘要不一致 |
| `E_DEP_001` | `DEP_MANIFEST_MISSING` | 依赖清单缺失 |
| `E_DEP_004` | `DEP_DUPLICATE` | 依赖清单重复条目 |
| `E_DEP_005` | `DEP_LICENSE_MISSING` | 依赖许可标识为空 |
| `E_DEP_006` | `DEP_NOT_ALLOWLISTED` | 依赖名称或版本越界 |
| `E_DEP_007` | `DEP_MATERIAL_MISMATCH` | 清单依赖不在物料段 |
| `E_INPUT_001` | `INPUT_ARTIFACT_RECORD_MISSING` | 制品记录缺失 |
| `E_SYS_001` | `SYSTEM_EXCEPTION` | 单制品处理异常，已隔离且不影响整批 |

完整映射见 `release_reviewer/constants.py`。

## 确定性与可复现性

- 不写入任何墙钟时间、随机数或主机绝对路径。
- 批次号由输入文件清单、策略摘要、白名单摘要内容寻址生成。
- 制品、发现、条款、依赖风险、账本事件均按稳定键排序。
- 同一输入重复执行到不同 SQLite 文件，`export` 的完整 JSON 逐字节一致。
- `replay` 只依赖账本事件和账本内策略快照，不依赖原始制品文件。

SQLite 数据库文件的物理页布局可能随 SQLite 版本变化，但逻辑账本内容以 `export` JSON 和哈希链摘要为准，测试比较的也是逻辑内容与哈希链。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- RFC 4231 HMAC-SHA256 标准向量；
- 16 个样本的裁决矩阵；
- 内容替换、签名截断/缺失/覆盖范围/签署内容偏离；
- 来源字段不一致、空来源证明、构建编号无法回指、日志摘要核对；
- 越界依赖、空白许可、重复依赖、依赖不在物料段；
- 策略冲突取最严格结论、人工复核不被升格；
- 两个数据库重复执行的账本一致性；
- 删除全部规范化中间表后仅从账本重建并重放；
- CLI `run` / `query` / `replay --clear-intermediate --rebuild` 端到端。

## 生产化边界

本任务要求仅使用 Python 标准库，因此签名 profile 使用本地确定性 `HMAC-SHA256`，标准向量来自 RFC 4231。它适合离线审核演练和账本复算，但 HMAC 是共享密钥验证，不等同于生产环境的非对称签名信任链。

生产部署时应把 `signature.py` 的验证后端替换为组织批准的 Ed25519/RSA/ECDSA 或硬件签名服务，并保留相同的覆盖字段、中间值摘要、来源比对、策略裁决和账本重放接口；账本结构与业务错误码不需要变化。
