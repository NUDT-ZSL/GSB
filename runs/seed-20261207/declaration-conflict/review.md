# 提交影响复核报告 · 声明语义冲突降级探针

- Run Key: `seed-20261207::declaration-conflict::1c4595e4ec56b181`
- Seed: `20261207`
- Commit: `commit-declaration-conflict-d300211578c6`
- 输入指纹: `1c4595e4ec56b181871435c12480fef5c82293564852b24c985918e6d877ab0a`
- 提交说明: docs(billing): annotate invoice module while multi-version optimization semantics conflict

## 裁决总览

- 受影响目标: 1；复用 0，部分重建 0，保守重建 1
- 目标缓存键命中: 1/1（100.00%）；单元键命中 2/2（100.00%）
- 测试: 执行 3，跳过 0，范围外 18；计划耗时 58000ms / 预算 600000ms，余量 542000ms（ok）
- 降级事件: 1

## 逐目标引入路径与裁决

### billing-service · 保守重建 `rebuild`

- 触发变更: src/billing/invoice.py
- 主引入路径: `src/billing/invoice.py -> billing-service/invoice_lib -> billing-service`
- 路径上触发文件: src/billing/invoice.py
- 目标缓存键: `d39f579683009117083ac154df90f4811fbbe4d7253871b44afdabcc6126ae98`；命中 `CR-20261207-billing-service-TARGET-d39f579683009117` / `ART-billing-service-TARGET-d39f57968300`
- 逻辑键: `build-cache-key/v1|billing-service|target:billing-service|dep:1540315d8e9d|params:6ac39a0916be|tc:7925d18d14c5`
- 声明冲突: target.build_parameters.optimization(build-v1/build-v2)
- 测试账目: 执行 3，跳过 0
- 裁决依据:
  - source dependency closure affects target via: src/billing/invoice.py -> billing-service/invoice_lib -> billing-service
  - declaration semantic conflict in fields: build_parameters.optimization
  - conflict blocks trusting cross-version cache-key semantics; conservative full rebuild
- 单元缓存账目:
  - `invoice_lib` → `rebuild`；key `b0ad241851c8…`；记录 `CR-20261207-billing-service-invoice_lib-b0ad241851c8bb47`；原因 `declaration_semantic_conflict_forces_conservative_rebuild`
  - `runtime_deps` → `rebuild`；key `0242d18f9e0b…`；记录 `CR-20261207-billing-service-runtime_deps-0242d18f9e0b3dbe`；原因 `declaration_semantic_conflict_forces_conservative_rebuild`

## 必须执行测试

| 测试 | 覆盖目标 | 预计耗时 | 依据 |
| --- | --- | ---: | --- |
| `T-BILLING-GUARD` | billing-service | 30000ms | mandatory_regression_guard, covers_rebuild_or_partial_scope |
| `T-BILLING-INVOICE` | billing-service | 16000ms | covers_rebuild_or_partial_scope |
| `T-BILLING-RUNTIME` | billing-service | 12000ms | covers_rebuild_or_partial_scope |

## 跳测证据链

无跳测。

## 降级重算变化

- 降级事件数: 1
- 受影响集合前后一致: True；保守重建 1 个，部分重建 0 个
- 因降级提升为执行: T-BILLING-INVOICE, T-BILLING-RUNTIME
- 从跳测清单移除: T-BILLING-INVOICE, T-BILLING-RUNTIME

> 本报告由标准库内核确定性生成；完整逐路径、键组件与证据字段见同目录 `decision.json`。
