# 缓存复用与跳测裁决内核

本项目是仅使用 Python 标准库实现的本地、确定性裁决内核。它读取固定种子生成的源码依赖图、提交变更清单、多版本构建声明、缓存记录、历史测试证据和超时预算，输出受影响目标闭包、缓存复用/重建/部分重建裁决、测试选择与可回溯账目。

## 运行环境

- Python 3.10+（当前环境使用 Python 3.14 验证）
- 不依赖任何第三方包，不需要联网安装依赖
- 所有生成样本、运行报告和台账均写入当前工作目录

## 快速开始

在项目根目录执行：

```bash
python3 -m cache_kernel.cli demo --seed 20261207
```

该命令会：

1. 生成 `data/seed-20261207/` 下的固定种子样本与四类提交探针。
2. 对每个场景执行裁决。
3. 写入 `runs/seed-20261207/<scenario>/decision.json` 和 `review.md`。
4. 更新 `ledger/` 下的缓存账目、目标历史和跳测证据索引。
5. 运行独立验收并写入 `data/seed-20261207/acceptance-report.json` 与 `acceptance-report.md`。

也可以分步执行：

```bash
python3 -m cache_kernel.cli generate --seed 20261207
python3 -m cache_kernel.cli adjudicate \
  --input data/seed-20261207/scenarios/comment-only/input.json
python3 -m cache_kernel.cli verify --seed 20261207
python3 -m unittest discover -s tests -v
```

## 固定种子场景

| 场景 | 提交变化 | 预期裁决分支 | 验收关注点 |
| --- | --- | --- | --- |
| `comment-only` | `src/common/comments.py` 仅注释变化，语义哈希不变 | `core-service`、`payment-service` 均 `reuse` | 缓存键一致；7 个测试凭复用安全/覆盖证据跳过，3 个守卫测试执行 |
| `dependency-version` | `deps/commerce-versions.json` 依赖版本变化 | `payment-service`、`checkout-service` 均 `partial_rebuild` | 运行时单元键失效，稳定源码单元继续命中；两个依赖回归用例必须执行 |
| `build-parameter` | `config/search-parameters.json` 与 `query_timeout_ms` 250→500 | `search-service` 为 `partial_rebuild` | 仅 `query_api` 单元重建，`indexer_lib` 复用；参数回归用例必须执行 |
| `declaration-conflict` | `src/billing/invoice.py` 仅注释变化，但声明 v1/v2 的 `optimization` 语义冲突 | `billing-service` 为 `rebuild` | 即使目标键精确命中，冲突仍强制保守重建，并提升账单测试执行 |

默认种子 `20261207` 的一次最终验收包含 108 项自动检查，全部通过；重复运行 `verify` 后所有 `runs/` 与 `ledger/` 文件哈希逐项一致。

## 输出文件

- `data/seed-<seed>/manifest.json`：种子、场景和文件索引。
- `data/seed-<seed>/scenarios/<scenario>/input.json`：自包含内核输入。
- `data/seed-<seed>/scenarios/<scenario>/ground_truth.json`：生成器内嵌闭包真值、裁决真值和已知失败用例。
- 同目录还拆分写入 `source_graph.json`、`commit.json`、`build_declarations.json`、`cache_records.json`、`test_catalog.json`、`test_evidence.json`、`timeout_budget.json`。
- `runs/seed-<seed>/<scenario>/decision.json`：完整机器可读裁决报告。
- `runs/seed-<seed>/<scenario>/review.md`：供构建工程师提交前复核的中文报告。
- `ledger/cache_accounts.json`：每次运行的逐目标缓存账目、裁决依据和引入路径摘要。
- `ledger/run_index.json`：运行索引与命中率统计。
- `ledger/target_history.json`：按种子和目标跨提交回看历史裁决。
- `ledger/test_skip_ledger.json`：每个被跳过测试的证据链、预算余量和覆盖保障。
- `data/seed-<seed>/acceptance-report.json` / `.md`：独立验收结果。

## 台账查询

跨提交查看某个目标为何复用或重建：

```bash
python3 -m cache_kernel.cli ledger-target \
  --seed 20261207 --target payment-service
```

查看某个测试为何被跳过：

```bash
python3 -m cache_kernel.cli ledger-test --test-id T-SEARCH-INDEXER
```

例如默认台账中 `payment-service` 会保留两条历史：注释提交时 `reuse` 并命中目标缓存记录；依赖版本提交时变为 `partial_rebuild`，目标聚合键未命中但 `charge_lib`、`api` 单元仍命中。

## 裁决口径

- 图边按常规依赖方向存储为“依赖方 → 被依赖方”；变更影响沿反向边传播，因此能发现 `comments.py → version.py → cli.py → cli 单元 → core-service` 这类传递影响。
- 统一缓存键为：
  `sha256(canonical_json({key_schema,target_id,scope,scope_name,dependency_fingerprint,build_parameters,toolchain_version}))`。
- `dependency_fingerprint` 来自目标或单元可达文件的规范化语义哈希闭包；`build_parameters` 做稳定 JSON 归一，并合并单元对目标默认参数的覆盖；`toolchain_version` 支持字符串或按作用域聚合。
- 每个键组件都在 `decision.json` 的 `key_field_basis` 与 `field_sources` 中给出摘要、来源声明和归一方式。
- 同一字段在多个声明版本中的 `semantic_type`、`encoding`、`unit` 或 `normalization` 不一致时，输出 `DECLARATION_FIELD_SEMANTIC_CONFLICT`、字段、涉及版本和各版本值，并将相关目标降级为保守重建。
- 目标聚合键精确命中且全部单元键可用时裁决 `reuse`；部分单元命中、部分单元键缺失或变化时裁决 `partial_rebuild`；无完整复用路径或声明冲突时裁决 `rebuild`。
- 测试选择先强制执行回归守卫和覆盖重建/部分重建作用域的测试；仅覆盖复用安全目标且有当前键通过证据，或其每个受影响目标已有其他执行测试覆盖时，才允许跳过。
- 每条跳测记录包含证据 ID、历史通过轮次、证据缓存键、覆盖目标、覆盖保障和预算余量。若执行计划超过超时预算，报告会将 `budget_status` 标记为 `violated`，不会通过跳过来掩盖必须执行的回归测试。

## 验收方式

`cache_kernel/acceptance.py` 不直接复用键计算函数，而是用独立的反向图遍历和独立 SHA-256 规范化公式核对：

- 生成器内嵌变更闭包真值与内核受影响目标、触发文件、引入路径一致。
- 独立计算的目标级和单元级缓存键与报告逐字段一致。
- 独立缓存记录索引得到的命中状态与内核一致。
- 注释、依赖版本、构建参数、声明冲突四类分支的裁决符合预期。
- `ground_truth.json.test_truth.known_failing_test_ids` 中的失败用例全部位于执行清单，绝不在跳测清单。
- 所有跳测均满足“复用安全且有证据”或“被其他执行测试覆盖”的保障。
- 同一输入重复裁决结果相同；重复保存后台账文件内容哈希一致。

运行单元测试：

```bash
python3 -m unittest discover -s tests -v
```
