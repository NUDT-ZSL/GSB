# 提交影响复核报告 · 改构建参数提交

- Run Key: `seed-20261207::build-parameter::6f0a580a226ef758`
- Seed: `20261207`
- Commit: `commit-build-parameter-6c6e3d7613f5`
- 输入指纹: `6f0a580a226ef758207637fe2156cd67aecf95608640c79b20b40088e27d3726`
- 提交说明: build(search): raise query timeout parameter from 250ms to 500ms

## 裁决总览

- 受影响目标: 1；复用 0，部分重建 1，保守重建 0
- 目标缓存键命中: 0/1（0.00%）；单元键命中 1/2（50.00%）
- 测试: 执行 3，跳过 1，范围外 17；计划耗时 74000ms / 预算 600000ms，余量 526000ms（ok）
- 降级事件: 1

## 逐目标引入路径与裁决

### search-service · 部分重建 `partial_rebuild`

- 触发变更: config/search-parameters.json
- 主引入路径: `config/search-parameters.json -> search-service/query_api -> search-service`
- 路径上触发文件: config/search-parameters.json
- 目标缓存键: `bde81626470ad4343c7b80637d9728b90964c7e910d5541ea68ce9e1229f1c84`；无精确命中
- 逻辑键: `build-cache-key/v1|search-service|target:search-service|dep:17d883251f2e|params:1ba6c5f7decb|tc:3f50ac6809f8`
- 测试账目: 执行 3，跳过 1
- 裁决依据:
  - source dependency closure affects target via: config/search-parameters.json -> search-service/query_api -> search-service
  - reusable units: indexer_lib
  - rebuild units: query_api
  - unaffected exact-key units reuse artifacts; changed-key/missing units rebuild
- 单元缓存账目:
  - `indexer_lib` → `reuse`；key `e0c6e46174d6…`；记录 `CR-20261207-search-service-indexer_lib-e0c6e46174d684a7`；原因 `exact_unit_cache_key_hit`
  - `query_api` → `rebuild`；key `a4ffa1e8202d…`；记录 `MISS`；原因 `no_exact_unit_cache_key`

## 必须执行测试

| 测试 | 覆盖目标 | 预计耗时 | 依据 |
| --- | --- | ---: | --- |
| `T-SEARCH-E2E` | search-service | 34000ms | covers_rebuild_or_partial_scope |
| `T-SEARCH-PARAMETER-REGRESSION` | search-service | 22000ms | mandatory_regression_guard, covers_rebuild_or_partial_scope |
| `T-SEARCH-QUERY` | search-service | 18000ms | covers_rebuild_or_partial_scope |

## 跳测证据链

### `T-SEARCH-INDEXER` · search indexer unit tests

- 跳过依据: `covered_by_other_executing_tests`
- 最新历史通过: `EV-20261207-T-SEARCH-INDEXER-T0-R2` at round 1291
- 超时预算余量: 526000ms (总预算 600000ms，执行计划 74000ms)
- 覆盖保障 `search-service`: 由执行测试覆盖: T-SEARCH-E2E, T-SEARCH-PARAMETER-REGRESSION, T-SEARCH-QUERY
- 证据链: EV-20261207-T-SEARCH-INDEXER-T0-R0@r1289=passed; EV-20261207-T-SEARCH-INDEXER-T0-R1@r1290=passed; EV-20261207-T-SEARCH-INDEXER-T0-R2@r1291=passed

## 降级重算变化

- 降级事件数: 1
- 受影响集合前后一致: True；保守重建 0 个，部分重建 1 个
- 因降级提升为执行: 无
- 从跳测清单移除: 无

> 本报告由标准库内核确定性生成；完整逐路径、键组件与证据字段见同目录 `decision.json`。
