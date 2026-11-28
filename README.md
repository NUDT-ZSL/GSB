# 理赔单证分区倾斜识别与两阶段聚合

这是一个只依赖 Python 标准库的本地实验项目，用于在接入分布式计算平台前复现：

- 按固定种子生成理赔单证样本和初始分区声明；
- 按“记录键取模”或“案件号区间”路由，统计分区倾斜与热点键；
- 对热点键加盐拆分为受容量约束的子分区；
- 对子分区执行局部聚合，再合并并与单阶段全量聚合逐组核对；
- 比较拆分前后的最大记录数/均值比值与长尾耗时估算；
- 在批量追加或分区规则调整后，只重算受影响分区；
- 对缺字段、重复记录键、负金额和非法配置边界给出显式处置标记。

## 快速运行

要求 Python 3.10 或更高版本，不需要安装第三方包。

```bash
# 从仓库内配置和样本清单运行完整链路，JSON 输出到标准输出
python3 -m claim_skew run

# 也可以在仓库根目录直接运行
python3 main.py run

# 输出紧凑验收摘要
python3 -m claim_skew check

# 同时保存完整报告
python3 -m claim_skew run --output artifacts/report.json

# 用内置固定种子重新生成样本清单
python3 -m claim_skew generate

# 连同配置一起恢复为内置默认值
python3 -m claim_skew generate --force-config

# 运行标准库测试
python3 -m unittest discover -s tests -v
```

默认读取：

- 工程配置：`config/project.json`
- 样本清单：`samples/manifest.json`

也可以用 `--config` 和 `--manifest` 指定其他文件。`run` 或 `check` 的验收项
不通过时进程返回 `1`；输入文件或 JSON 结构错误时返回 `2`。

## 目录

```text
claim_skew/
  config.py       配置读取、边界值规范化与处置标记
  models.py       记录校验、重复键判定、处置台账
  generator.py    固定种子配置和样本生成器
  partitioning.py 分区路由、倾斜评估、加盐拆分、均衡计算
  aggregation.py  局部聚合、合并、独立全量聚合和逐组比较
  pipeline.py     全链路与两类增量场景编排
  cli.py          命令行入口
config/project.json
samples/manifest.json
tests/test_pipeline.py
main.py
```

## 输入约定

金额在样本中使用整数分 `loss_amount_cents`，避免浮点累计误差。读取器也接受
`loss_amount`（元），但最多精确到两位小数。业务分组键为：

```text
(insurance_type, institution, document_type)
```

即险种、机构、单证类型。每份被接受的单证贡献一份 `document_count` 和其
定损金额。

初始分区由 `partitioning` 声明：

```json
{
  "function": "record_key_mod",
  "partition_count": 8,
  "record_key_fields": ["case_no", "document_type"],
  "case_ranges": []
}
```

- `record_key_mod`：把 `record_key_fields` 拼接后做 SHA-256，再按分区数取模。
  使用 SHA-256 而非 Python 进程随机化的 `hash()`，保证跨运行稳定。
- `case_range`：使用声明的 `case_ranges` 左闭右闭区间匹配 `case_no`；未声明
  区间时，按排序后的案件号自动生成连续区间。
- 分区键缺失或案件号落在声明区间外时，记录进入确定性回退分区，并在
  `routing_fallbacks` 中标明原因，不会被丢弃。

热点键判定为单个源分区内同一分区键的记录数 `>= hot_key_threshold`。实际拆分
份数由容量约束决定：

```text
max(2, ceil(hot_key_record_count / max_records_per_subpartition))
```

记录按原始清单顺序，以“当前负载最小、同负载取较小子分区编号”的方式分配到
加盐键 `原键#salt-NN`。每个子分区记录数不超过
`max_records_per_subpartition`，并单独核对热点键守恒与全局分区守恒。

均衡报告还会结合并行槽位给出推荐份数：

```text
max(2,
    ceil(hot_key_record_count / max_records_per_subpartition),
    ceil(hot_key_record_count / ceil(total_record_count / parallel_slots)))
```

实际拆分只依赖热点键自身记录数和容量上限，因此追加其他分区记录不会让未受影响
分区产生不必要重拆分；槽位推荐用于继续调优时的参考值。

倾斜评估中的分区均值按初始声明分区数计算。拆分后的均衡度比值按声明的并行
槽位计算：

```text
max_record_count / (total_record_count / parallel_slots)
```

报告同时保留按实际活跃分区数计算的辅助比值，但严格改善验收使用槽位口径，
避免子分区数量变化本身扭曲均衡判断。

长尾耗时估算把拆分后的分区记录数按从大到小做确定性 LPT 调度到声明槽位，
以最重槽位的记录数乘以 `per_record_ms` 作为估算值。

## 异常与边界处置

原始记录始终进入分区、拆分和守恒台账。拒绝仅表示不进入业务金额汇总：

- 缺少必填字段：`MISSING_REQUIRED_FIELD:<字段列表>`；
- 重复 `record_id`：按清单顺序保留第一次出现，后续标记
  `DUPLICATE_RECORD_KEY`；
- 负定损金额：`NEGATIVE_LOSS_AMOUNT`；
- 金额类型或精度非法：`INVALID_LOSS_AMOUNT`；
- 分区键缺失：保留记录并记录 `MISSING_PARTITION_KEY` 路由回退；
- 配置中的非正数下限、热点阈值、子分区上限或并行槽位：
  `INVALID_CONFIG_VALUE`，报告声明值、实际回退值和原因。

`local_aggregation` 同时输出原始记录数、接受数、拒绝数和问题计数，因此
“接受数 + 拒绝数 = 原始数”始终可核验。拆分守恒使用全部原始记录，不受拒绝
状态影响。

## 增量重算

报告包含两个独立的增量场景：

1. `append`：在基础批次上追加配置声明的批次，只重建记录集合发生变化的源分区。
2. `routing_adjustment`：切换 `record_key_mod` 到 `case_range`，只重建新路由
   结果发生变化的源分区。

每个场景输出受影响的新旧分区与复用分区清单、受影响分区的拆分前后记录数、
重拆分热点键、重算局部聚合、重算守恒，以及与对应全量重算的逐组比较。未受影响
分区直接复用上一次结果。

## 输出与验收

完整 JSON 包含：

```text
skew_assessment          各分区记录数、键频次、倾斜比和热点键
split_plan               拆分份数、加盐键归属、容量与守恒校验
local_aggregation        各子分区的分组金额、份数和异常台账
merge_aggregation        两阶段合并结果
single_stage_aggregation 独立单阶段全量结果
consistency_check        任意不一致分组及金额/份数差异
balance_comparison       拆分前后比值、长尾耗时估算、推荐拆分份数
incremental_runs         追加和规则调整的局部重算结果
acceptance               最终验收布尔项
```

输出使用固定键排序、固定缩进和 UTF-8，不包含时间戳、绝对路径或随机值。
同一输入重复运行会生成逐字节相同的报告。
