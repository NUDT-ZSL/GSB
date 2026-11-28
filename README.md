# 列式存储与查询内核（本地可重复运行）

面向银行支付清算场景的最小列式存储内核：在接入真实列式引擎之前，用纯 Python
标准库跑通“按时间分区 → 定长列块切分 → 逐列编码选择 → 块级跳过索引 →
查询块排除 → 候选块解码过滤 → 多参数基准对比 → 本地持久化复用”整条链路。

无第三方依赖，仅需 Linux + Python 3.10+（开发环境为 WSL Ubuntu / Python 3.14）。

## 目录结构

```
config.json              全部数据量、值域、编码阈值、索引粒度与查询边界
main.py                  CLI 入口（build / query / benchmark / verify / inspect）
kernel/
  errors.py              稳定业务错误码与异常
  config.py              配置加载、校验与内容指纹
  model.py               列顺序、记录规范字节、列块模型
  generator.py           确定性交易流水与查询请求生成器（固定种子）
  codecs.py              raw / bitpack / dict / rle 四种物理编码
  stats.py               基数、重复度、游程、值域统计与编码选择
  tablet.py              受理时间按天分区、分区内定长切块（含尾块）
  skipindex.py           值域集合 / 最小最大值 / 空值标记跳过索引
  store.py               清单、编码字节落盘、指纹复用、损坏校验
  query.py               谓词校验、块排除、列裁剪、候选块解码、全量基准
  benchmark.py           编码档位 × 索引粒度全组合对比
tests/test_kernel.py     标准库 unittest，17 个用例
store/                   持久化产物（manifest.json + blocks.bin）
reports/                 可选 JSON 报告输出目录
```

## 快速开始

```bash
python3 main.py build                                   # 构建并持久化
python3 main.py inspect                                 # 查看切块/编码/索引明细
python3 main.py --out reports/query.json query          # 执行确定性查询集
python3 main.py --out reports/benchmark.json benchmark  # 9 组参数对比
python3 main.py verify                                  # 复用校验 + 编解码往返
python3 -m unittest discover -s tests -v                # 测试套件
```

`--profile {plain,balanced,compact}` 与 `--granularity 1|2|4` 可在子命令上覆盖
配置；`--out` 是全局参数，需放在子命令之前。

## 数据模型与确定性

8 个字段统一为 64 位有符号整数，物理列顺序固定：

| 列 | 含义 | 特征 |
| --- | --- | --- |
| `txn_id` | 交易编号 | `random.sample` 保证全局唯一 |
| `merchant_id` | 商户编号 | 有限枚举 + 可配置重复权重 |
| `accept_time_ms` | 受理时间 | 毫秒时间戳，记录按其升序排列 |
| `amount_cent` | 交易金额 | 以分为单位，集中金额区间加权 |
| `txn_type` / `status_code` | 类型 / 状态 | 枚举 |
| `terminal_id` | 终端号 | 可空，按 `null_fraction` 注入空值 |
| `clearing_batch` | 清算批次号 | 由受理时间所在天推导 |

所有随机性来自 `random.Random(seed)`，相同 `config.json` 产生字节级一致的
记录、查询、编码与索引结果。

## 链路要点

- **分区切块**：按天分区，分区内按 `block_row_count` 切分；不能整除时保留尾块
  并以 `is_tail` 与实际行数标记；每个块带逐列原始字节数、空值计数和
  SHA-256 行级校验摘要。
- **编码选择**：逐列统计基数、重复度、游程占比与最小位宽，按
  游程 → 字典 → 位宽打包 → 原始的顺序套用配置阈值，输出选中编码、依据统计量、
  编码后字节数与压缩前后比值。
- **跳过索引**：时间/金额列存 min/max/空值标记，其余列存出现值集合；
  `granularity=G` 将相邻 G 个块合并成一条索引，粒度越大条目越少、排除越弱。
- **查询执行**：先按索引条目整组排除并记录命中条目，仅对候选块解码查询所需列
  （其余列进入 `pruned_columns`），再应用无法下推的谓词，结果按
  `(accept_time_ms, txn_id)` 稳定排序。
- **独立基准**：`full_scan_baseline` 直接对原始记录逐行过滤，不经过编码与索引，
  每个查询逐行核对结果键完全一致。
- **持久化复用**：清单记录数据指纹（生成器+分区）、编码档位、索引粒度与各级
  SHA-256；指纹不符拒绝复用，参数变化时自动重建。

## 业务错误码

| 错误码 | 触发场景 | CLI 行为 |
| --- | --- | --- |
| `E1001_EMPTY_RECORDS` | 空交易流水或非法记录数 | exit 2，输出错误体 |
| `E2001_INVALID_QUERY_PARAM` | 金额/时间越界、类型错误、between 反向 | exit 2 |
| `E2002_UNKNOWN_COLUMN` | 谓词引用不存在的列 | exit 2 |
| `E2003_UNSUPPORTED_OPERATOR` | 不支持的运算符 | exit 2 |
| `W3001_ALL_BLOCKS_EXCLUDED` | 全部块被索引排除（含值不存在） | 结构化告警 + 空结果与命中条目 |
| `E4001_STORE_NOT_FOUND` | 持久化目录/清单/数据文件缺失 | exit 2 |
| `E4002_STORE_FINGERPRINT_MISMATCH` | 数据或布局指纹不一致，禁止复用 | exit 2 |
| `E4003_MANIFEST_CORRUPT` | 清单或编码字节校验和不匹配 | exit 2 |
| `E4004_INDEX_CORRUPT` | 索引自校验失败或与重建内容不符 | exit 2 |

非法查询与全排除查询都不会静默返回空：前者在谓词校验阶段拒绝，后者携带
`W3001` 与每条排除命中的索引条目。

## 验收结论

`benchmark` 对 3 个编码档位 × 3 个索引粒度共 9 组组合执行同一查询集，报告每组
扫描块数、解码字节数、压缩比以及 `all_results_consistent`；当前数据集上 9 组
组合与全量不压缩基准逐查询完全一致，且粒度从 1 增大到 4 时聚合扫描块数单调
不减，可直接观察“压缩/索引粒度 ↔ 查询解码代价”的取舍。
