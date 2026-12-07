# 培养室 TLS 接入路由裁决内核

本项目是一个只依赖 Python 标准库的本地内核，用于复现培养室监测终端与消毒通道终端接入采集网关时的 ClientHello 解析、SNI 证书路由、拒绝归因、增量重路由和独立参考比对。它不连接真实终端或外部服务，所有握手字节、证书映射与后端状态均由固定种子在本地生成。

## 快速验收

```bash
python3 -m unittest discover -s tests -v
python3 main.py demo
```

`demo` 的 JSON 结果写入标准输出，简要验收摘要写入标准错误；全部检查通过时退出码为 `0`。需要保存完整结果时：

```bash
python3 main.py demo --seed 20261208 --output artifacts/demo-result.json
python3 -m gateway_router verify
```

生成可复现的采样文件：

```bash
python3 main.py build-samples --seed 20261208 --outdir sample_output
```

输出目录包含：

- `events.json`：按逻辑时刻与连接编号排序的握手事件和十六进制 ClientHello。
- `mappings.json`：SNI、证书批次和后端服务映射及映射表版本。
- `certificate_states.json`：按 SNI 展平的证书指纹、有效期与启用标记。
- `backend_states.json`：后端实例启停声明。
- `expected.json`：样本类别和每个连接的预期裁决。

同一 `seed` 与 `base_time` 重复生成，文件内容与 ClientHello 字节序列完全一致。

## 实现结构

- `gateway_router/tls.py`：TLS record/握手/ClientHello 分层解析，提取 SNI、ALPN、supported_versions。
- `gateway_router/engine.py`：主路由裁决、增量更新、重路由差异、账目、SNI/后端聚合。
- `gateway_router/reference.py`：不导入主解析器和主引擎的独立参考解析与路由实现。
- `gateway_router/samples.py`：固定种子的六类以上样本、边界证书与可写出的 JSON fixtures。
- `gateway_router/cli.py`：`demo`、`verify`、`build-samples` 命令。
- `tests/`：解析、路由、增量、后端启停、账目、聚合、确定性、参考比对和 CLI 测试。

## ClientHello 解析

解析器接受三种常见字节形态：

1. `TLS record + handshake + ClientHello body`
2. `handshake + ClientHello body`
3. 裸 `ClientHello body`

解析结果按 `connection_id` 保存在 `GatewayRouter.parse_results`，包含 `sni`、`alpn`、`supported_versions`（原始 16 位版本号）。事件按 `(arrival_time, connection_id)` 排序后处理。

任务要求的三类报文拒绝码如下，均带连接编号、绝对字节偏移和字段路径：

| 拒绝码 | 场景 | 典型字段路径 |
| --- | --- | --- |
| `MALFORMED_EXTENSION_HEADER` | 扩展开头不足 4 个实际字节 | `client_hello.extensions[]` |
| `MALFORMED_EXTENSION_LENGTH` | 单个扩展声明长度超过剩余实际字节 | `client_hello.extensions[i].length` |
| `MALFORMED_NO_SNI` | 无扩展区、无 SNI 扩展或 SNI 中没有 `host_name` | `client_hello.extensions.sni` |

其他外层截断或 SNI/ALPN 结构错误也会返回结构化 `MALFORMED_*` 码，不会抛出解析异常。

## 路由规则

每条解析成功的连接按自身 `arrival_time` 判定证书：

```text
certificate.enabled == true
AND certificate.valid_from <= event.arrival_time <= certificate.valid_until
```

有效期两端均包含。正常配置应恰好产出一张可用证书；如果交接边界出现多张可用证书，内核按 `(valid_from, fingerprint)` 确定性选择最近签发的一张。

路由拒绝码：

| 拒绝码 | 含义 |
| --- | --- |
| `MAPPING_MISSING` | SNI 未登记或映射已被移除 |
| `NO_USABLE_CERTIFICATE` | SNI 已登记，但没有启用且落在有效期内的证书 |
| `BACKEND_DISABLED` | 证书可用，但映射目标后端实例已停用 |

`NO_USABLE_CERTIFICATE` 的 `reason_codes` 会继续区分 `CERTIFICATE_EXPIRED`、`CERTIFICATE_NOT_YET_VALID`、`CERTIFICATE_DISABLED`、`CERTIFICATE_NONE`。只有成功路由的连接计入 `backend_usage()`；所有拒绝都不占用后端成功名额。

后端停用与映射缺失、证书不可用是不同拒绝码。后端恢复后，连接按当前证书、映射和启停声明重新计算，不会沿用停用期间的 `BACKEND_DISABLED`。

## 增量更新与重路由差异

```python
from gateway_router import GatewayRouter
from gateway_router.samples import build_sample_bundle

bundle = build_sample_bundle(seed=20261208)
scenario = bundle.scenario
router = GatewayRouter(
    scenario.events,
    scenario.mappings,
    scenario.backend_states,
    scenario.mapping_version,
)

result = router.update_mapping(
    "expired.monitor.local",
    {
        "backend": "collector-expired",
        "certificates": [{
            "fingerprint": "cert-expired-v0",
            "valid_from": 900,
            "valid_until": 1300,
            "enabled": True,
        }],
    },
    mapping_version=2,
)
```

`apply_update()` 支持同时提交：

- `mapping_updates`：替换或新增 SNI 映射。
- `mapping_removals`：移除 SNI 映射。
- `backend_updates`：提交后端启停声明。
- `mapping_version`：映射表版本；仅后端状态变化时默认不递增。

更新只重算依赖被改动 SNI 的连接。每条 `RouteChange` 给出连接编号、原/新状态、原/新路由目标、原/新拒绝码、证书指纹和变更来源：

- `certificate_validity`：证书有效期变化。
- `certificate_enabled`：证书启用标记变化。
- `mapping_entry`：SNI、后端或证书集合等映射条目变化。
- `backend_status`：后端启停声明变化。

`incremental_consistency_differences()` 用当前快照做一次全量重算并逐连接比较；返回空元组表示增量重路由与全量重算完全一致。

## 聚合账目

`GatewayRouter.aggregate()` 同时提供 `by_sni` 与 `by_backend` 两个维度。每个桶包含：

- `routed_success` 与 `rejection_total`。
- `rejections_by_category`：每条拒绝只按主归因计数一次，四类为 `malformed`、`certificate_expired`、`backend_disabled`、`mapping_missing`。
- `secondary_attribution_counts`：所有次要归因命中次数，不丢失多重原因。
- `all_attribution_counts`：主次归因全部命中次数。
- `rejection_codes`：具体拒绝码计数。

主归因优先级固定为：

```text
malformed > certificate_expired > backend_disabled > mapping_missing
```

其中报文畸形优先于证书过期，证书过期优先于映射缺失；后端停用作为独立路由检查保留。

## 裁决账目与回溯

`ledger_entry(connection_id)` 返回该连接最近一次生效结论。`ledger_history(connection_id=...)` 或 `ledger_history(sni=...)` 返回历代裁决。每条账目包含：

- 连接编号、全局修订号和该连接自己的版本序号。
- 逻辑裁决时刻、映射表版本。
- SNI、路由目标、后端。
- 匹配证书指纹与起止有效期。
- 拒绝码、字段路径、主归因、次要归因和具体原因码。

当前账目只保留最近结论；内部历史账目保留该连接的每一代结论，可用于回查重续期、映射更新和后端停启造成的变化。

## 内置样本

默认样本包含 10 条连接，覆盖全部验收分支：

| 连接 | 类别 | 预期结果 |
| --- | --- | --- |
| 7001 / 7002 | `valid` | 成功路由到 `collector-monitor` |
| 7003 | `certificate_boundary_start` | 有效期首时刻成功 |
| 7004 | `certificate_boundary_end` | 有效期末时刻成功 |
| 7005 | `malformed_extension_header` | `MALFORMED_EXTENSION_HEADER` |
| 7006 | `malformed_extension_length` | `MALFORMED_EXTENSION_LENGTH` |
| 7007 | `no_sni` | `MALFORMED_NO_SNI` |
| 7008 | `certificate_expired` | `NO_USABLE_CERTIFICATE` |
| 7009 | `mapping_missing` | `MAPPING_MISSING` |
| 7010 | `backend_disabled` | `BACKEND_DISABLED` |

`SampleBundle.to_dict()`、JSON fixtures 与十六进制字节均不含时间戳或随机环境污染，适合反复回归。

## 独立参考比对

```python
from gateway_router.reference import compare_with_reference

comparison = compare_with_reference(router)
print(comparison.equal)
print(comparison.first_difference)
```

参考路径自行解析 ClientHello 并自行执行证书筛选与路由，不使用主解析器或主裁决函数。比对逐连接覆盖解析状态、SNI、ALPN、版本、路由目标、后端、证书指纹、拒绝码、归因、偏移与字段路径。出现差异时，`first_difference` 给出首个不一致的连接编号、字段名、主实现值与参考值。

`demo` 会分别在初始样本和多次增量更新后执行：

1. 全量重算一致性检查。
2. 独立参考实现逐连接比对。
3. 固定种子确定性检查。
4. 内置样本分支完整性检查。
