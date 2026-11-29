# 公益捐赠压缩编码协商离线预演

本项目用于在本机离线预演公益捐赠高峰时，网页、小程序、合作伙伴回调三类客户端经边缘代理访问上游捐赠受理集群时的内容编码协商、瞬断转投和压缩解码校验。实现只依赖 Python 标准库，不需要安装第三方包。

## 快速运行

```bash
# 1. 重新生成固定种子样本、基线与调整策略（可选，仓库中已有产物）
python3 scripts/generate_samples.py

# 2. 执行基线全量推演、增量重算和全量校验
python3 scripts/run_simulation.py

# 3. 运行测试
python3 -m unittest discover -s tests -v
```

默认产物：

- `data/samples.json`：固定种子样本，种子为 `20261130`
- `data/strategy_baseline.json`：基线策略补丁
- `data/strategy_adjusted.json`：高峰调整策略补丁
- `data/manifest.json`：样本与策略文件 SHA-256 清单
- `results/simulation_result.json`：完整结构化推演结果
- `results/run_summary.json`：运行摘要、重复运行校验和结果文件 SHA-256

入口支持替换输入和输出路径：

```bash
python3 scripts/run_simulation.py \
  --samples data/samples.json \
  --baseline-strategy data/strategy_baseline.json \
  --adjusted-strategy data/strategy_adjusted.json \
  --output results/simulation_result.json \
  --summary-output results/run_summary.json
```

## 固定样本

样本由 `donation_preflight/generator.py` 使用固定种子确定生成，时间、项目、金额和载荷内容均不依赖系统时间或随机状态。当前样本包含：

- 3 个捐赠渠道：`web`、`miniapp`、`partner`
- 7 个渠道客户端，声明可解码编码集合和偏好权重
- 3 个上游实例：`donation-a`、`donation-b`、`donation-c`
- 2 类接口：`donation_submit`、`project_query`
- 36 个按逻辑时刻排列的捐赠提交与项目查询请求
- 2 次瞬断和 2 次恢复事件

样本覆盖以下关键路径：

- `br`、`gzip`、`deflate`、`identity` 的选择
- 权重相同后按编码标识字典序决策
- 仅 `identity` 可用时的明文回退
- 交集为空且不允许明文回退时的不可传输
- 主实例瞬断后按备用实例清单重协商
- 转投后编码改变但仍可解码
- 转投后交集为空的独立归因
- 只重算部分请求并与全量结果比对

## 协商规则

对每个请求执行以下确定性规则：

1. 客户端可解码集合与目标实例该接口可提供集合求交集。
2. 交集非空时，按客户端偏好权重降序选择；权重相同按编码标识字典序升序选择。
3. 交集仅含 `identity`，或 `identity` 按权重胜出时，标记 `plaintext_fallback=true`。
4. 初次协商交集为空且接口允许明文回退时，选择 `identity` 透明回退。
5. 初次协商交集为空且接口不允许明文回退时，判定 `untransmittable`。
6. 发生瞬断转投后，必须使用备用实例该接口的编码清单重新求交；转投后交集为空始终判定 `failover_undecodable`，单独归因，不沿用主实例结论。

每个请求包含：

- 初次协商和转投协商的完整 `stages`
- 客户端集合、上游集合、交集
- 排名、权重比较轨迹、被淘汰编码及原因
- 唯一选定编码、客户端是否可解码
- 空交集时的完整集合对照和不匹配编码对
- 转投来源、去向、事件、原编码、新编码及是否一致

## 压缩与解码校验

非明文请求会按选定编码和接口声明级别压缩一份由请求字段确定性构造的 JSON 载荷，再按客户端声明的解码能力解码并比较 SHA-256。

后端映射：

| 编码 | 后端 | 说明 |
| --- | --- | --- |
| `gzip` | `zlib` | RFC 1952 gzip |
| `deflate` | `zlib` | RFC 1950 zlib 包装流 |
| `br` | `bz2` | `BR01` 前缀 + bz2 的离线可逆替身 |
| `identity` | 无 | 明文字节 |

Python 标准库不包含 Brotli 编解码器，因此本项目不调用外部命令、共享库或第三方包。`br` 在结果中明确标记为 `bz2_brotli_standin`，仅用于离线推演其协商、选择和可逆校验逻辑，不声称生成 RFC 7932 Brotli 字节流。

压缩校验失败或哈希不一致时，`failure_attribution` 唯一取值为：

- 非转投请求：`negotiation_selection_error`
- 转投请求：`failover_encoding_mismatch`

## 增量重算

调整策略支持三类参数：

```json
{
  "channel_weights": {
    "web": {"gzip": 10, "br": 3}
  },
  "interface_encodings": {
    "donation-c": {"project_query": ["gzip", "identity"]}
  },
  "interface_fallback": {
    "donation-c": {"project_query": true}
  }
}
```

处理流程：

1. 比较基线模型与调整模型的渠道权重、接口编码清单和回退策略，得到变更选择器。
2. 为每个请求解析实际事件路由，记录渠道以及主实例、转投链上实例的接口依赖。
3. 只重算依赖命中变更选择器的请求，其余请求复用基线结果。
4. 独立执行一次调整后全量重算。
5. 按请求递归比较所有字段，输出差异路径、全量值和增量值。
6. 若实际变化请求未被受影响集合覆盖，输出 `unaffected_request_changes` 并判定不一致。

当前固定样本的调整策略影响 20 个请求，增量重算 20 个，全量校验 36 个，逐字段差异为 0。

## 五类账目

每个请求按互斥主类别归入以下五类之一：

- `negotiation_hit`：协商命中非明文编码
- `plaintext_fallback`：明文回退
- `untransmittable`：初次协商不可传输
- `failover_undecodable`：转投后不可解码
- `decode_check_failed`：压缩解码或哈希校验失败

`summary.five_category_ledger` 同时给出总体账目和按“渠道 + 接口类型”分组的账目，每类均包含计数和逐请求 ID。`ledger_reconciliation` 校验分类计数、明细数量、分组汇总和总请求数；不一致时在 `deviation_request_ids` 中输出具体请求标识。

## 配置错误

非法声明不会中断整体推演。错误写入 `config_errors`，并带稳定业务错误码：

| 错误码 | 含义 |
| --- | --- |
| `CFG-001` | 非法内容编码标识 |
| `CFG-002` | 接口可提供编码声明为空 |
| `CFG-003` | 瞬断转投目标不是已声明备用实例 |
| `CFG-004` | 标识重复 |
| `CFG-005` | 引用不存在 |
| `CFG-006` | 压缩级别非法 |
| `CFG-007` | 偏好权重非法 |
| `CFG-008` | 事件类型非法 |
| `CFG-009` | 客户端可解码编码声明为空 |
| `CFG-010` | 字段类型或取值非法 |
| `CFG-011` | 逻辑时刻顺序非法 |
| `CFG-012` | 策略参数非法 |
| `CFG-013` | 策略参数引用不存在 |
| `CFG-014` | 策略参数含未知字段 |

## 结果结构

`results/simulation_result.json` 的主要顶层字段：

- `input`：种子、输入文件 SHA-256、对象计数和策略内容
- `baseline_report`：基线全量结果、配置错误、事件、逐请求轨迹、转投记录、不可传输清单、失败归因和五类账目
- `adjusted_full_report`：调整策略后的独立全量结果
- `incremental_comparison`：变更选择器、受影响请求、重算结果、复用请求、逐字段差异和一致性结论
- `run_summary`：运行级摘要，包含受影响请求数和账目守恒结论

输出使用 UTF-8、`sort_keys=true`、两空格缩进并以换行结束。结果不包含时间戳、随机数或绝对路径。入口会在同一次运行内重复计算两次并逐字节比较，摘要记录 `same_input_two_runs_byte_identical=true`。

## 测试覆盖

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子复现、四类编码可逆压缩、权重并列、明文回退、空交集不可传输、转投换码、转投空交集归因、非法配置不中断、五类账目守恒、增量复用和全量一致性。
