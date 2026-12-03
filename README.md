# 法律版本删除保护与墓碑回收内核

本项目实现一个只用 Python 3 标准库的本地内核：解析条文版本链和引用邻接表，裁决删除请求，写入墓碑与可见性快照，按逻辑时刻分批物理回收，并通过文献图邻接遍历逐对象核验。

## 快速运行

```bash
python3 -m legal_deletion generate --seed 20261204 --out data
python3 -m legal_deletion run --data-dir data --out output --retention 2 --batch-size 2
```

也可以一次完成生成、裁决、回收和核验：

```bash
python3 -m legal_deletion all --seed 20261204 --data-dir data --out output
```

主要产物：

- `data/version_objects.json`：条文/判例版本对象清单
- `data/reference_adjacency.json`：`source_version_id -> target_version_id` 引用邻接表
- `data/deletion_requests.json`：连续删除请求与默认保留期
- `data/protected_truth.json`：生成器按入向引用独立计算的保护真值
- `data/manifest.json`：确定性样本摘要
- `output/ledger.sqlite`：裁决、墓碑、回收批次、快照、核验和当前可见性的 SQLite 账本
- `output/verification_report.json`：逐对象与逐版本核验报告及差异明细
- `output/adjudication_comparison.json`：内嵌真值、独立参考实现与主裁决的逐请求比对
- `output/tombstones.json`、`output/reclamation_batches.json`、`output/visibility_snapshots.json`

重复运行生成器会得到字节一致的 JSON 文件。

## 裁决规则

主裁决遍历目标版本的全部入向引用：

- 无入向引用：`deletable`，裁决码 `0`
- 含快照/跨版本/判例类引用：`protected_snapshot`，裁决码 `1`
- 仅含协作者收藏/书签类引用：`protected_collaborator`，裁决码 `2`

两类引用同时存在时按快照优先，但保护引用清单仍列出两类全部来源。裁决及来源写入 `deletion_requests` 表。

接受删除后写入 `tombstones` 表并更新对象版本链头部；墓碑期遍历返回缺失标记且不暴露内容，版本链指针保留到物理回收。回收时在同一事务内解除指针、清空内容、写入批次账目并刷新 `current_visibility` 表/`current_visibility_live` 视图。

## 链构建业务码

拒绝链构建的错误逐条写入 `build_errors` 表，错误码均为整数：

| 错误码 | 名称 |
|---|---|
| 2001 | `version_chain_gap` |
| 2002 | `multiple_current_versions` |
| 2003 | `dangling_reference` |
| 2004 | `duplicate_version_id` |
| 2005 | `invalid_version_number` |
| 2006 | `current_version_not_found` |
| 2007 | `empty_document` |
| 2008 | `deletion_target_not_found` |

有错误的文档不会进入可执行版本链索引；悬空引用会拒绝已知端点所属对象的链。

## 历史查询

```bash
python3 -m legal_deletion query --db output/ledger.sqlite --request DEL-000005
python3 -m legal_deletion query --db output/ledger.sqlite --logical-time 17
python3 -m legal_deletion query --db output/ledger.sqlite --object LAW-005
```

查询结果会收窄到对应请求、逻辑时刻或对象，并同时返回相关裁决、墓碑、可见性快照、回收批次和核验条目。

## 中断续跑与单批回收

```bash
python3 -m legal_deletion run --data-dir data --out output --resume
python3 -m legal_deletion reclaim --db output/ledger.sqlite --logical-time 18 --batch-size 1
```

续跑要求输入摘要与账本中的摘要一致。同一逻辑时刻重复回收时只会看到尚未回收的墓碑，已回收版本不会再次进入候选。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖链缺号/悬空引用/多当前版本、快照优先、独立参考实现、同逻辑时刻批次去重、墓碑隐藏内容、回收后缺失标记与指针解除、确定性生成、SQLite 查询和续跑。
