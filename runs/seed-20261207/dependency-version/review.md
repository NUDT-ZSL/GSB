# 提交影响复核报告 · 改依赖版本提交

- Run Key: `seed-20261207::dependency-version::246bea1515eea39c`
- Seed: `20261207`
- Commit: `commit-dependency-version-331b1cad5b4a`
- 输入指纹: `246bea1515eea39cf956a58ce680c28769a250e9dfd52863d99e011b8bd1c6ea`
- 提交说明: chore(deps): upgrade commerce-platform lock from 1.4.2 to 1.5.0

## 裁决总览

- 受影响目标: 2；复用 0，部分重建 2，保守重建 0
- 目标缓存键命中: 0/2（0.00%）；单元键命中 3/5（60.00%）
- 测试: 执行 7，跳过 3，范围外 11；计划耗时 196000ms / 预算 600000ms，余量 404000ms（ok）
- 降级事件: 2

## 逐目标引入路径与裁决

### checkout-service · 部分重建 `partial_rebuild`

- 触发变更: deps/commerce-versions.json
- 主引入路径: `deps/commerce-versions.json -> checkout-service/runtime_deps -> checkout-service`
- 路径上触发文件: deps/commerce-versions.json
- 目标缓存键: `421bc897737b697f051b95f79900fe97f145a184b61e7509a43cb9111ea5fcb0`；无精确命中
- 逻辑键: `build-cache-key/v1|checkout-service|target:checkout-service|dep:672031e6a83e|params:af7623370260|tc:c7923ea88656`
- 测试账目: 执行 3，跳过 1
- 裁决依据:
  - source dependency closure affects target via: deps/commerce-versions.json -> checkout-service/runtime_deps -> checkout-service
  - reusable units: cart_lib
  - rebuild units: runtime_deps
  - unaffected exact-key units reuse artifacts; changed-key/missing units rebuild
- 单元缓存账目:
  - `cart_lib` → `reuse`；key `50b5312ad2f9…`；记录 `CR-20261207-checkout-service-cart_lib-50b5312ad2f95d67`；原因 `exact_unit_cache_key_hit`
  - `runtime_deps` → `rebuild`；key `0ad6ad280847…`；记录 `MISS`；原因 `no_exact_unit_cache_key`

### payment-service · 部分重建 `partial_rebuild`

- 触发变更: deps/commerce-versions.json
- 主引入路径: `deps/commerce-versions.json -> payment-service/runtime_deps -> payment-service`
- 路径上触发文件: deps/commerce-versions.json
- 目标缓存键: `81eb7c81056ba2ac431fff116abd14fce89799fd34f9c2f4e890f7790265abc8`；无精确命中
- 逻辑键: `build-cache-key/v1|payment-service|target:payment-service|dep:b3fcd750dd8f|params:80300fd8d583|tc:fd3c31e94dc7`
- 测试账目: 执行 4，跳过 2
- 裁决依据:
  - source dependency closure affects target via: deps/commerce-versions.json -> payment-service/runtime_deps -> payment-service
  - reusable units: api, charge_lib
  - rebuild units: runtime_deps
  - unaffected exact-key units reuse artifacts; changed-key/missing units rebuild
- 单元缓存账目:
  - `api` → `reuse`；key `ffc5804e0c99…`；记录 `CR-20261207-payment-service-api-ffc5804e0c99a6a1`；原因 `exact_unit_cache_key_hit`
  - `charge_lib` → `reuse`；key `9db309f7ad82…`；记录 `CR-20261207-payment-service-charge_lib-9db309f7ad821455`；原因 `exact_unit_cache_key_hit`
  - `runtime_deps` → `rebuild`；key `c55508cf219a…`；记录 `MISS`；原因 `no_exact_unit_cache_key`

## 必须执行测试

| 测试 | 覆盖目标 | 预计耗时 | 依据 |
| --- | --- | ---: | --- |
| `T-CHECKOUT-DEPENDENCY-REGRESSION` | checkout-service | 24000ms | mandatory_regression_guard, covers_rebuild_or_partial_scope |
| `T-CHECKOUT-GUARD` | checkout-service | 32000ms | mandatory_regression_guard, covers_rebuild_or_partial_scope |
| `T-CHECKOUT-RUNTIME` | checkout-service | 14000ms | covers_rebuild_or_partial_scope |
| `T-PAYMENT-DEPENDENCY-REGRESSION` | payment-service | 26000ms | mandatory_regression_guard, covers_rebuild_or_partial_scope |
| `T-PAYMENT-GUARD` | payment-service | 36000ms | mandatory_regression_guard, covers_rebuild_or_partial_scope |
| `T-PAYMENT-INTEGRATION` | payment-service | 42000ms | covers_rebuild_or_partial_scope |
| `T-PAYMENT-RUNTIME` | payment-service | 22000ms | covers_rebuild_or_partial_scope |

## 跳测证据链

### `T-CHECKOUT-CART` · checkout cart unit tests

- 跳过依据: `covered_by_other_executing_tests`
- 最新历史通过: `EV-20261207-T-CHECKOUT-CART-T0-R2` at round 1223
- 超时预算余量: 404000ms (总预算 600000ms，执行计划 196000ms)
- 覆盖保障 `checkout-service`: 由执行测试覆盖: T-CHECKOUT-DEPENDENCY-REGRESSION, T-CHECKOUT-GUARD, T-CHECKOUT-RUNTIME
- 证据链: EV-20261207-T-CHECKOUT-CART-T0-R0@r1221=passed; EV-20261207-T-CHECKOUT-CART-T0-R1@r1222=passed; EV-20261207-T-CHECKOUT-CART-T0-R2@r1223=passed

### `T-PAYMENT-API` · payment API unit tests

- 跳过依据: `covered_by_other_executing_tests`
- 最新历史通过: `EV-20261207-T-PAYMENT-API-T0-R2` at round 1087
- 超时预算余量: 404000ms (总预算 600000ms，执行计划 196000ms)
- 覆盖保障 `payment-service`: 由执行测试覆盖: T-PAYMENT-DEPENDENCY-REGRESSION, T-PAYMENT-GUARD, T-PAYMENT-INTEGRATION, T-PAYMENT-RUNTIME
- 证据链: EV-20261207-T-PAYMENT-API-T0-R0@r1085=passed; EV-20261207-T-PAYMENT-API-T0-R1@r1086=passed; EV-20261207-T-PAYMENT-API-T0-R2@r1087=passed

### `T-PAYMENT-CHARGE` · payment charge unit tests

- 跳过依据: `covered_by_other_executing_tests`
- 最新历史通过: `EV-20261207-T-PAYMENT-CHARGE-T0-R2` at round 1070
- 超时预算余量: 404000ms (总预算 600000ms，执行计划 196000ms)
- 覆盖保障 `payment-service`: 由执行测试覆盖: T-PAYMENT-DEPENDENCY-REGRESSION, T-PAYMENT-GUARD, T-PAYMENT-INTEGRATION, T-PAYMENT-RUNTIME
- 证据链: EV-20261207-T-PAYMENT-CHARGE-T0-R0@r1068=passed; EV-20261207-T-PAYMENT-CHARGE-T0-R1@r1069=passed; EV-20261207-T-PAYMENT-CHARGE-T0-R2@r1070=passed

## 降级重算变化

- 降级事件数: 2
- 受影响集合前后一致: True；保守重建 0 个，部分重建 2 个
- 因降级提升为执行: 无
- 从跳测清单移除: 无

> 本报告由标准库内核确定性生成；完整逐路径、键组件与证据字段见同目录 `decision.json`。
