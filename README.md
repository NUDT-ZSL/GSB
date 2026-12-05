人口流动统计分析师在季度跨省流动汇总中，需要按流入省份、统计月份与年龄段组合条件对分区表做聚合。行政区划字典在统计期间持续演进：新增流动原因编码、部分分区因区划合并而被重组，同一查询模板若按最新字典解析，会引用当时尚不存在的列，并把已合并分区的数据重复计入。分析师希望同一查询会话绑定会话起始的字典版本，按该版本决定列与分区的可见性，只扫描当时有效的分区，并在字典切换前后对同一查询的聚合值逐分区归因，使季度口径前后一致且可追溯。

任务环境与准备：
准备 Python 3 运行环境，使用标准库 sqlite3 建立本地裁决轨迹存储，不安装第三方包。
在工作区创建目录 storage/ 用于存放生成的分区样本、字典版本文件与 SQLite 库；运行入口与样本生成器均以本地文件为输入输出，不访问外部服务。
使用固定整数种子生成全部样本，保证同一工作区重复执行的可见分区集合、解析列集合与差异归因清单一致。

业务要求：
1. 解析数据字典版本历史与分区元数据：每个版本记录列定义、编码域与生效逻辑时刻，每个分区记录分区名、覆盖区域、生效逻辑时刻与字典版本归属；建立以版本号为键的列索引，并标出每个分区所属字典版本及其生效时刻。
2. 每个统计查询在提交时绑定会话起始字典版本，按该版本解析查询语句中的列名与编码域；若语句引用了该版本尚未定义的列，返回确定性错误码 E_COL_UNDEFINED 并指出列名与版本号，不得静默跳过。
3. 比对分区生效逻辑时刻与会话字典版本，判定每个分区在该版本下是否可见；当分区因区划合并被重组时，按版本归属判定其归属版本，输出可见分区清单与被裁剪分区清单，并为每个被裁剪分区写明裁剪依据（生效时刻晚于会话版本或归属版本不符）。
4. 仅对可见分区下推统计谓词执行聚合，跳过被裁剪分区；当查询中的省份或月份参数写法与会话字典版本的编码域口径不一致时，先做参数归一化再判定分区可见性，归一失败返回 E_PARAM_NORMALIZE 并说明失败字段。
5. 对字典变更或分区合并事件，分别按切换前会话版本与切换后会话版本重算同一查询，逐分区比对聚合值，输出差异归因清单；归因需区分新增编码导致的口径变化、分区合并导致的行迁移以及参数归一化差异三类原因。
6. 实现确定性字典与分区变更样本生成器，按固定整数种子产出分区清单、字典版本历史、变更事件序列与待执行查询，生成结果写入工作区文件且重复执行唯一一致。
7. 实现独立于主逻辑的可见性参考判定器，按相同字典版本与分区生效时刻复算每个查询应解析的列集合与应扫描分区，并把与主逻辑的逐项差异输出为可定位的比对清单。
8. 持久化保存点栈与回滚无关的裁决轨迹：将会话版本绑定、列解析结果、分区可见性判定与差异归因写入本地 SQLite 库，按会话标识与字典版本可回放查询裁决过程，回放结果与首次执行逐字段一致。

验收：
以生成器真值核对可见分区与解析列集合；引用新增列、分区合并跨越会话起点与字典版本回退样本触发预期错误码与裁剪依据；独立参考判定器逐分区比对差异归因，回放裁决轨迹与首次执行一致。

## 本地实现与运行

本仓库提供纯 Python 标准库实现，不依赖第三方包，所有输入输出均在工作区本地完成。固定种子为 `20261206`。

```bash
# 一次性生成样本、执行主裁决、独立参考判定、真值/参考/SQLite 回放验收
python3 run_audit.py all

# 或分步执行
python3 run_audit.py generate
python3 run_audit.py adjudicate
python3 run_audit.py reference
python3 run_audit.py verify

# 按会话与字典版本回放裁决轨迹
python3 run_audit.py replay --session S_Q1_V1 --version 1
python3 run_audit.py replay

# 单元级验收测试
python3 -m unittest discover -s tests -v
```

**目录与产物**

- `migration_audit/generator.py`：固定种子生成字典版本、分区、事件、会话、查询、JSONL 分区样本和 `ground_truth.json`。
- `migration_audit/catalog.py`：加载元数据并建立 `version -> column name -> column definition` 列索引。
- `migration_audit/query_parser.py`：解析受限 SQL 中的 SELECT/WHERE/GROUP BY/ORDER BY 列引用。
- `migration_audit/normalization.py`：按会话版本编码域归一化省份、月份、年龄段和原因码。
- `migration_audit/engine.py`：会话绑定、列解析、参数归一化、可见性裁决、仅可见分区聚合。
- `migration_audit/attribution.py`：合并行迁移、新增编码口径、参数归一化展开的逐分区归因与对账。
- `migration_audit/reference.py`：不调用主裁决逻辑的独立参考判定器。
- `migration_audit/trajectory.py`：SQLite 轨迹、保存点日志和按会话/版本回放。
- `storage/`：生成文件、分区 JSONL、`trajectory.sqlite3` 与 `adjudication/` 报告。

**关键裁决契约**

- 列在会话绑定版本中不存在时返回 `E_COL_UNDEFINED`，载荷包含 `column`、`version`、`version_code` 和全部未定义列。
- 参数无法映射到当前版本编码域时返回 `E_PARAM_NORMALIZE`，载荷包含失败参数名、映射列、原值、版本和编码域。
- 可见条件为 `partition.effective_at <= session.started_at` 且 `partition.dictionary_version == bound_version`。
- 裁剪原因码为 `CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR` 或 `CLIP_DICTIONARY_OWNER_MISMATCH`。
- 归因类别为 `PARTITION_MERGE_ROW_MIGRATION`、`NEW_CODE_CALIBER`、`PARAM_NORMALIZATION_DIFF`。
- 最终验收报告 `storage/adjudication/verification_report.json` 中 `ok=true` 且 `mismatch_count=0`。
