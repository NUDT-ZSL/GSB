# 水轮机监测配置 · 资源版本存储服务（Resource Version Store）

水电站检修平台上，多台终端同时维护同一台水轮机的监测配置。终端 A 刚保存了新的振动阈值，终端 B 却用半小时前加载的旧版本把配置整体覆盖回去，界面显示过期参数，现场测点按错误阈值告警。

本工程是一套**本地可反复运行**的资源版本存储服务：每个监测配置对象携带递增的 `resourceVersion`；更新请求必须携带客户端手中的版本号，服务比对当前存储版本后决定受理或拒绝；冲突时终端重新拉取最新版本再提交。所有裁决逐请求留痕，检修工程师可在诊断台看清每次更新被接受还是拒绝、携带的版本号与决策依据，并确认重试后的最终配置就是最后一次成功写入的内容。

- 服务默认监听 `127.0.0.1:8765`（本地回环固定端口）。
- 存储文件与导入清单均在工作目录 `data/` 下；仅依赖 Python + Flask + requests，无外部服务、无网络依赖。
- 固定种子 `20261205` 生成多终端交错更新序列，回放结果同种子逐条一致。

## 一键验收

```bash
python3 -m pip install -r requirements.txt   # 当前环境已预装 Flask/requests/pytest
python3 scripts/acceptance.py                 # 端到端验收，退出码 0 即全部通过
python3 -m pytest -q                          # 62 个测试：单元/集成/真实并发/重启/故障注入
```

`scripts/acceptance.py` 会自动完成：重建 `data/manifest.json` → 清空运行时存储 → 子进程启动服务 → 导入清单 → 固定种子回放并逐条比对预期 → 两次重启验证版本延续 → 损坏 JSON / 未知 schema 拒绝启动检查，报告写入 `data/acceptance_report.json`。最近一次运行结果为 **ACCEPTANCE PASSED（18/18 检查通过）**，回放摘要：37 个脚本步骤展开为 52 个 HTTP 请求，**24 次受理、20 次 409 冲突、15 次冲突后重试全部成功**，最终版本 `TURBINE-HL-01=11 / TURBINE-HL-02=5 / TURBINE-ZZ-03=11`，三对象最终内容均与最后一次成功写入指纹一致。

## 快速开始（分步）

```bash
make manifest          # 生成 data/manifest.json（3 个水轮机对象，初始 resourceVersion=1）
make reset             # 清除 data/store.json，回到干净基线（可反复运行）
make server            # 启动服务：http://127.0.0.1:8765 （或 bash scripts/run_server.sh）
make import            # 另一终端执行：导入清单并建立版本基线
make sequence          # 生成 data/sequence.json（固定种子序列，无需服务）
make replay            # 回放序列并打印裁决摘要，写出 data/replay_result.json
make test              # 运行 pytest
make acceptance        # 一键端到端验收（自带启停与重启）
```

浏览器打开 <http://127.0.0.1:8765/> 即可看到检修工程师诊断台：每个对象的当前版本、参数快照、逐次裁决表（提交版本 / 当时存储版本 / 结论 / 生效版本 / 审计号 / 依据），以及独立的冲突审计表和“当前内容=最后成功写入”一致性横幅（每 3 秒可开自动刷新）。

## 目录结构

```text
├── app.py                      # 服务入口：python3 app.py [--host --port --data-dir]
├── Makefile                    # setup/manifest/reset/server/import/sequence/replay/test/acceptance
├── requirements.txt
├── conftest.py                 # pytest 路径引导
├── rvs/
│   ├── catalog.py              # 固定水轮机配置目录、终端与重试策略、默认种子/端口
│   ├── schema.py               # 清单/配置校验、规范化、SHA-256 指纹与摘要
│   ├── store.py                # VersionStore：严格加载、原子写盘、锁内 CAS 裁决、审计/诊断
│   ├── seed.py                 # 固定种子序列生成器 + 内置 CAS 预期推演
│   ├── replay.py               # requests 回放客户端、逐请求记录、预期比对、摘要
│   ├── dashboard.py            # 诊断台 HTML/JS（零外部 CDN，离线可用）
│   ├── server.py               # Flask 路由、错误码、启动失败退出码 2
│   └── paths.py                # 项目路径与 RVS_HOST/PORT/DATA_DIR 解析
├── scripts/
│   ├── generate_manifest.py    # 生成 data/manifest.json
│   ├── generate_sequence.py    # 固定种子生成 data/sequence.json（独立可运行）
│   ├── import_manifest.py      # 命令行导入清单
│   ├── run_replay.py           # 命令行回放并输出摘要
│   ├── reset_data.py           # 删除运行时 store.json 与临时文件
│   ├── acceptance.py           # 端到端验收（启停/重启/损坏拒启）
│   └── run_server.sh
├── tests/                      # 62 个 pytest 用例（见下“测试覆盖”）
└── data/
    ├── manifest.json           # 导入清单（交付基线）
    ├── sequence.json           # 固定种子序列（生成产物，字节级可复现）
    ├── replay_result.json      # 最近一次回放的逐请求记录与摘要
    └── acceptance_report.json  # 最近一次验收的逐项检查报告
```

运行时还会生成 `data/store.json`（持久化存储，已在 `.gitignore`）与 `data/server.log`（验收子进程日志）。

## 数据模型与持久化

`data/store.json` 为单个 JSON 文件，`schemaVersion: 1`：

```json
{
  "schemaVersion": 1,
  "decisionSeq": 46,
  "objects": {
    "TURBINE-HL-01": {
      "objectId": "TURBINE-HL-01",
      "name": "1号水轮机（混流式 HL260）",
      "monitoringParameters": {
        "vibrationThreshold": {"value": 4.5, "unit": "mm/s", "label": "振动报警阈值"},
        "bearingTemperatureThreshold": {"value": 65.0, "unit": "°C", "label": "轴承温度报警阈值"}
      },
      "resourceVersion": 11,
      "createdAt": "...", "updatedAt": "..."
    }
  },
  "decisions": [ { "decisionId": "D-000007", "verdict": "conflict", "...": "..." } ],
  "imports": [ { "batchId": "...", "objectIds": [...], "initialVersions": {...} } ]
}
```

- **原子写入**：每次变更先在内存副本上构建新状态，再写同目录临时文件 → `flush + fsync` → `os.replace` 原子替换 → fsync 目录；只有落盘成功后才发布为当前内存状态。写入失败时清理临时文件并保留旧内存状态，对象必然停留在旧版本、旧内容，不会出现“版本加一内容未换”或“内容已换版本未变”。
- **启动严格校验**：文件 JSON 损坏、缺少/未知 `schemaVersion`、结构或字段非法时抛出 `StoreStartupError`，`app.py` 打印指明文件路径与具体问题的 `[FATAL]` 信息并以退出码 `2` 结束，**不加载任何部分数据**。验收脚本对“损坏 JSON”和 `schemaVersion=999` 两种情形做了子进程验证。
- **重启延续**：重启后从 `store.json` 恢复对象当前版本、内容与完整裁决/审计链，下一次更新在恢复版本上继续 `+1`，绝不回退到清单初始版本。

## HTTP API

Base URL：`http://127.0.0.1:8765`。所有响应为 JSON（诊断页面除外），中文不转义。

### 1. 资源清单导入

`POST /api/import`

支持三种提交方式：

- `Content-Type: application/json`，体为裸数组 `[ {...}, ... ]`；
- `Content-Type: application/json`，体为 `{"objects": [ {...}, ... ]}`（也接受 `manifest/items/resources` 键）；
- `multipart/form-data`，文件字段名 `file`，内容为 JSON 清单文件。

每个对象必须包含：

| 字段 | 规则 |
| --- | --- |
| `objectId`（或 `id`） | 非空字符串，批次内唯一；重复出现拒绝整批 |
| `name` | 非空字符串 |
| `monitoringParameters` | 非空对象；参数值为有限数值或 `{"value": number, "unit"?, "label"?}` |
| `resourceVersion` | **正整数**；`0/负数/小数/字符串/布尔/null` 均拒绝 |

成功 `201`：

```json
{ "ok": true, "code": "MANIFEST_IMPORTED", "importedCount": 3,
  "imported": [ { "objectId": "TURBINE-HL-01", "name": "...", "resourceVersion": 1,
                  "summary": { "fingerprint": "sha256:64f84ab50d21145f", "parameterCount": 5, ... } } ] }
```

整批校验失败 `400`（**不建立任何基线**），错误可定位到下标、对象与字段：

```json
{ "ok": false, "error": { "code": "MANIFEST_VALIDATION_FAILED",
  "errors": [ { "index": 1, "objectId": "DUP-1", "field": "objectId",
                "reason": "对象标识 'DUP-1' 在清单中重复出现（首次出现在第 1 项）" } ] } }
```

对象已存在于存储时返回 `409 OBJECT_ALREADY_EXISTS`，不覆盖既有基线。

### 2. 版本化更新

`POST /api/objects/<objectId>/updates`（别名：`PUT /api/objects/<objectId>/config`；`POST /api/updates` 并在体中带 `objectId`）

请求体：

```json
{
  "resourceVersion": 2,
  "terminalId": "terminal-A",
  "config": {
    "name": "1号水轮机（混流式 HL260）",
    "monitoringParameters": { "vibrationThreshold": {"value": 4.8, "unit": "mm/s"} }
  }
}
```

- `resourceVersion` 缺失 → `400 MISSING_RESOURCE_VERSION`；类型不是正整数（含 `true`、`1.0`、`"2"`、`null`）→ `400 INVALID_RESOURCE_VERSION`。服务不会把非法版本静默当作无冲突。
- `terminalId` 可选（也接受 `terminal/terminal_id/clientId/sourceTerminal`），缺省记为 `unknown-terminal`，用于审计来源终端。
- `config`（或 `content`）为完整配置；`config.monitoringParameters` 为参数映射，也允许直接传参数映射（整体替换语义，不与旧配置合并）；`config.name` 缺省时沿用当前名称。

版本匹配 → `200`，单次原子完成版本递增与内容替换：

```json
{ "ok": true, "code": "UPDATE_ACCEPTED", "decisionId": "D-000007", "objectId": "TURBINE-HL-01",
  "resourceVersion": 3, "previousVersion": 2, "submittedVersion": 2, "terminalId": "terminal-A",
  "summary": { "parameterCount": 5, "headlineValues": {"vibrationThreshold": 4.8},
               "fingerprint": "sha256:..." }, "object": { "...": "更新后完整记录" } }
```

版本不相等 → `409 VERSION_CONFLICT`，携带冲突双方版本与审计号（审计条目与该响应一一对应，`auditId == decisionId`）：

```json
{ "ok": false, "code": "VERSION_CONFLICT",
  "objectId": "TURBINE-HL-01", "submittedVersion": 1, "currentVersion": 2,
  "auditId": "D-000002", "decisionId": "D-000002", "terminalId": "terminal-B",
  "timestamp": "2026-12-05T00:20:30.123+08:00",
  "error": { "code": "VERSION_CONFLICT", "submittedVersion": 1, "currentVersion": 2,
             "auditId": "D-000002", "...": "..." } }
```

其他状态：`404 OBJECT_NOT_FOUND`、`400 MISSING_CONFIG/INVALID_CONFIG`、`500 STORE_WRITE_FAILED`（写回失败时本次修改已放弃，对象停留旧版本）。

### 3. 查询、审计与诊断

| 接口 | 说明 |
| --- | --- |
| `GET /api/health` | 健康检查、schema 版本、对象数 |
| `GET /api/objects` | 全部对象摘要（当前版本、参数数、指纹） |
| `GET /api/objects/<objectId>` | 单个对象完整记录 + `summary` |
| `GET /api/objects/<objectId>/audits` | 该对象全部冲突审计，按发生顺序 |
| `GET /api/audits?objectId=<id>` | 全部（或按对象过滤）冲突审计 |
| `GET /api/objects/<objectId>/decisions` | 该对象全部更新裁决（含受理/冲突/参数错误） |
| `GET /api/diagnostics` | 全部对象的诊断视图（裁决链 + 一致性核对） |
| `GET /api/diagnostics/<objectId>` | 单对象诊断视图 |
| `GET /`（或 `/diagnostics`） | 检修工程师诊断台 HTML 页面 |

每条裁决记录包含：`decisionId`、`seq`、`objectId`、`terminalId`、`timestamp`、`submittedVersion`（提交版本）、`currentVersionAtDecision`（裁决时存储版本）、`verdict`（`accepted`/`conflict`/`invalid_param`）、`httpStatus`、`effectiveVersion`（生效后版本；冲突时等于当前版本）、`auditId`（冲突时）、`reason`；受理记录还带 `configSnapshot` 与 `configFingerprint`。诊断视图据此给出 `contentMatchesLastSuccess` 与 `lastAcceptedDecisionId`：若最终配置与最后一次成功写入不符，可直接在裁决链中定位是哪条 `conflict` 被拒（过期覆盖未生效）或数据被异常篡改。

## 固定种子回放

种子常量 `DEFAULT_SEED = 20261205`（`rvs/__init__.py`，可用 `--seed` 覆盖）。`rvs/seed.py` 用 `random.Random(seed)` 生成场景，种子只决定阈值数值与随机交错顺序；关键叙事骨架固定，保证验收主线不依赖随机性：

1. `terminal-A` 对 `TURBINE-HL-01` 用 v1 保存新振动阈值 → 受理 v2；
2. `terminal-B` 用半小时前的 v1 整体覆盖 → **409（当前 v2）**，B 按重试协议重新拉取并用 v2 重提同一内容 → 受理 v3；
3. 同类主线在 `TURBINE-HL-02`（A/C 交错）、`TURBINE-ZZ-03`（D 不重试 + 连续两次过期冲突 + 拉取后成功）展开；
4. `terminal-D` 对 `TURBINE-HL-01` 连续两次用 v1 覆盖 → 两条顺序保留的冲突审计，拉取 v3 后重试成功 v4；
5. 随后 24 个种子随机交错步骤（更新/拉取，4 个终端、3 个对象）。

回放客户端**按逻辑时刻顺序串行发送**（上一请求裁决完成才发下一请求），服务端处理顺序与脚本顺序一致；对标记 `retryOnConflict` 的步骤，收到 409 后执行真实协议 `GET 最新版本 → 用该版本原样重提`，重试作为独立请求记录。生成器内置同语义 CAS 模型，为每个请求预演预期状态码与版本；回放后 `rvs/replay.py` 把真实记录与预期逐条对齐并核对最终指纹。两个独立干净实例、同种子的回放裁决签名经测试断言**逐条完全一致**。

回放摘要字段见 `data/replay_result.json` 的 `summary`：`acceptedCount / conflictCount / retryCount / retrySucceededCount / finalVersions / expectedFinalVersions / finalContentConsistent / verdictMismatchCount / replayDeterministicAgainstSeed`，每条 HTTP 请求记录在 `records`（含 `requestSeq/stepSeq/kind/httpStatus/submittedVersion/currentVersion/responseVersion/auditId/decisionId/fingerprint`）。

> 回放应在干净基线（已导入 `data/manifest.json`、`data/store.json` 为初始基线）上进行；`scripts/acceptance.py` 自动保证。对已被推进过的服务回放，校验器会报告不一致（有测试覆盖该防护行为）。

## 并发正确性

- 服务以 `threaded=True` 运行，`VersionStore` 内一把 `threading.RLock` 把“读当前版本 → 比对 → 构建新状态 → 原子落盘 → 发布”串行化，CAS 判定与写入之间无竞态。
- `tests/test_concurrency.py` 用真实线程 + 屏障验证：12 个线程同时以 v1 提交不同内容 → 恰 1 个 `200`（v2，内容为胜者）、11 个 `409`（当前 v2，各带独立审计号）；10 个线程拉到 v2 后并发重试 → 每轮恰 1 个成功到 v3，其余 `409`（当前 v3）；多终端混合交错的最终版本与内容等于串行 CAS 推演。
- 本地 Flask 开发服务器足以支撑本任务的反复回放与验收；如需长期部署，可在不改接口与存储格式的前提下换成 waitress/gunicorn 等 WSGI 服务器（多进程时建议把数据目录放共享盘并仅运行单写者，或为 `store.json` 增加文件锁）。

## 测试覆盖（`python3 -m pytest -q`，62 passed）

- `tests/test_manifest_import.py`：裸数组/包装文档/multipart 导入、重复对象整批拒绝且无基线、版本号 9 种非法值参数化、字段缺失定位、非法 JSON、重复导入 409。
- `tests/test_update_cas.py`：匹配受理与版本递增、摘要指纹、整体替换非合并、过期 409 字段与审计号、10 种非法 `resourceVersion`、缺失字段、缺 config、未知对象 404、路由别名、连续递增、非法配置不改版本。
- `tests/test_retry_and_diagnostics.py`：冲突→拉取→重试成功且内容等于重试载荷、审计一一对应、连续冲突顺序、六步交错裁决、诊断视图字段与一致性标记、HTML 页面、异常不一致标记。
- `tests/test_persistence_and_faults.py`：重启恢复版本/内容/审计并继续递增、写盘失败回滚、`os.replace` 失败保留旧文件并清理临时文件、5 种损坏/schema 用例、子进程拒启退出码 2 且输出文件名与问题。
- `tests/test_seed_replay.py`：种子字节级确定性、骨架计数、双干净实例回放签名逐条一致、结果文件落盘、状态发散时能检出不一致。
- `tests/test_concurrency.py`：真实多线程 CAS 单胜者、重试风暴单胜者、混合交错与诊断一致性。

## 需求对照

| 业务要求 | 实现位置 | 验收方式 |
| --- | --- | --- |
| 1. 清单导入与逐字段校验、整批拒绝、返回标识与初始版本 | `rvs/schema.py`、`rvs/server.py` `POST /api/import`、`scripts/generate_manifest.py` | `test_manifest_import.py`、acceptance 第 3 项 |
| 2. 更新携带 resourceVersion 比对；不等 409 带当前/提交版本；缺/错类型明确 400 | `rvs/server.py` `_handle_update`、`rvs/store.py` `apply_update` | `test_update_cas.py`、acceptance 回放 |
| 3. 匹配更新单次原子完成递增+替换；写失败放弃且停留旧版本 | `rvs/store.py` `_atomic_write/_commit`（临时文件+fsync+replace，先落盘后发布） | `test_persistence_and_faults.py` |
| 4. 冲突审计含对象/提交版本/当前版本/终端/时间戳，有序完整，与响应一一对应，可按对象查询 | `decisions`(verdict=conflict)、`GET /api/objects/<id>/audits` | `test_retry_and_diagnostics.py`、acceptance 审计项 |
| 5. 冲突后重拉重试成功 +1；多终端交错逐次按当前版本裁决；内容为该次提交（非合并） | `rvs/replay.py` 重试协议、store 锁内 CAS | `test_retry_and_diagnostics.py`、`test_concurrency.py`、回放摘要 |
| 6. 持久化重启恢复并延续递增；损坏/未知 schema 拒启并指明文件与问题、不加载部分 | `data/store.json`、`VersionStore._load_state`、`main` 退出码 2 | `test_persistence_and_faults.py`、acceptance 重启与拒启项 |
| 7. 固定种子多终端序列按逻辑时刻交错回放，记录状态码与版本，输出摘要，同种子逐条一致 | `rvs/seed.py`、`scripts/generate_sequence.py`、`scripts/run_replay.py`、`rvs/replay.py` | `test_seed_replay.py`、`data/replay_result.json` |
| 8. 诊断视图按对象列出提交版本/当时版本/结论/生效版本，可定位被拒冲突或未拦截覆盖 | `GET /api/diagnostics`、`rvs/dashboard.py` 页面 | `test_retry_and_diagnostics.py`、浏览器诊断台 |

**验收标准对应**：并发过期版本被拒返回 409（回放 20 次冲突 + 12 线程并发测试）；重试成功后最终配置与最后一次成功写入一致（三对象指纹核对 `matchesLastSuccess=true`）；重启后版本延续（acceptance 两次重启 + 11→12→13 递增验证）。

## 环境说明

验证环境：Ubuntu 26.04 / Python 3.14.4 / Flask 3.1.3 / requests 2.32.5 / pytest 9.2.0。代码使用 `from __future__ import annotations`，在 Python 3.10+ 均可运行；依赖见 `requirements.txt`。端口可通过 `--port`、`RVS_PORT` 修改，默认 `8765`；数据目录可通过 `--data-dir`、`RVS_DATA_DIR` 修改，默认为项目根下 `data/`。
