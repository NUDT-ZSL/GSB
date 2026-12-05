# 极地冰芯条码可扩展哈希扩容裁决程序

本项目用 Python 标准库（`csv`、`json`、`sqlite3`、`random`、`unittest` 等）重建冰芯样本条码的低位比特可扩展哈希索引，复现桶分裂、目录翻倍、批次冲突裁决和分裂中途双读查询，并把逐桶状态、事件谱系、查询可见性、差异清单和条码历史写入本地 SQLite。

## 快速运行

```bash
cd /home/liang/feedback/uid42a8691e-default-987

# 1. 用固定种子生成 sample files（仓库中已附带生成结果，可重复生成）
python3 -m ice_core_adjudicator.sample_generator --data-dir data --seed 20261206

# 2. 重建索引、输出 CSV/Markdown/JSON，并写入 SQLite
python3 rebuild_ice_index.py rebuild --data-dir data --output-dir output

# 3. 按条码回查归属历史、双读记录和冲突
python3 rebuild_ice_index.py history --barcode IC-9000000032 \
  --db output/ice_core_index.sqlite3

# 4. 运行验收测试
python3 -m unittest discover -s tests -v

# 5. 两次纯分析与两次 SQLite 逻辑转储一致性检查
python3 rebuild_ice_index.py check-repeat --data-dir data
```

也可以直接执行 `bash run_demo.sh`，它会重新生成样本、重建产物并运行全部测试。

从任意当前目录调用绝对路径入口也可以：

```bash
cd /tmp
python3 /home/liang/feedback/uid42a8691e-default-987/rebuild_ice_index.py \
  rebuild --data-dir /home/liang/feedback/uid42a8691e-default-987/data \
  --output-dir /tmp/ice-core-output
```

## 输入文件

固定种子 `20261206` 生成在 `data/`：

- `data/ice_core_samples.csv`：全量条码真值，字段包括 `barcode`、`barcode_key`、`batch_id`、`drill_site`、`core_depth_m`、`sample_type`。
- `data/container_locations.csv`：条码对应的权威容器位置，包括 `container_id`、`rack`、`shelf`、`box`、`slot`、`container_location`。
- `data/handover_sequence.jsonl`：按 `arrival_seq` 排序的交接流；`op=insert` 为批次入库记录，`op=query` 为与扩容交错的查询。插入记录可包含同批次重复条码或相同容器位置冲突。
- `data/generation_manifest.json`：生成参数和计数。

程序也接受同结构的外部数据，通过 `--data-dir` 指定目录；容量和初始目录深度可用 `--capacity`、`--initial-depth` 调整。

## 索引语义

条码数值键的最低 `D` 位决定目录槽位：

```text
slot = barcode_key & ((1 << directory_depth) - 1)
```

每个桶保存局部深度 `d <= D` 和低 `d` 位前缀。插入使桶记录数超过 `capacity` 时：

1. 若 `d == D`，先执行 `DOUBLE-xxxx`：目录深度 `D -> D+1`。由于使用低位比特，旧槽 `i` 的两个新槽是 `i` 和 `i + 2**D`，不是相邻的 `i` 和 `i+1`。
2. 按第 `d` 位（下一个低位比特）把记录分为保留组和迁移组；源桶深度变为 `d+1`，新桶保存第 `d` 位为 1 的记录。
3. 重算所有指向源桶的目录槽位；输出每个旧/新目录槽位映射和指针变更。

冲突裁决在计数和分裂之前完成：

- 同批次同一条码多次到达：按 `arrival_seq` 最新记录获胜，唯一条码只占一个桶记录名额。
- 同批次不同条码报告同一容器位置：按到达序号由最新记录取得该位置；较早报告进入冲突清单和修正链。
- 裁决后的位置与 `container_locations.csv` 台账交叉核对；当前样例全部一致。

## 双读与差异裁决

每条显式查询都会关联其附近的扩容事件，并用事件前快照（旧目录/旧桶）和事件后快照（新目录/新桶）定位，输出：

- 旧/新目录深度、槽位、定位桶、是否命中、容器位置和判定；
- `BOTH_HIT`、`ONLY_NEW_HIT`、`ONLY_OLD_HIT`、`BOTH_MISS`；
- 查询时刻已提交索引结果、原始交接流最新报告位置及冲突窗口判定。

此外，每个分裂事件还生成：

- 全部受影响记录和每桶代表记录的提交前/后双读探针；
- `split_migration_in_progress` 阶段：记录已迁走但旧目录仍指向源桶，产生 `ONLY_NEW_HIT` 和漏检证据；
- `directory_pointer_rewrite_in_progress` 阶段：新目录深度已出现但子桶指针未全部重算，产生 `ONLY_OLD_HIT` 和漏检证据；
- 冲突覆盖窗口中查询读到被后续修正覆盖的位置，产生 `wrong_location` 证据。

这些过渡分支是对“分裂与查询交错”现场的可回溯裁决；最终重建后的权威索引仍逐条核对全量条码。当前固定样例结果为：

- 47 条真值条码最终全部 `OK`：漏检 0、错指 0；
- 11 次分裂、4 次目录翻倍；目录深度 `2 -> 6`，桶数 `4 -> 15`；
- 31 条显式查询、204 条双读/阶段可见性记录；
- 48 条过渡审计差异：42 条分裂/指针窗口漏检、6 条冲突覆盖窗口错指；每条均带 `SPLIT-xxxx`，需要时带 `DOUBLE-xxxx`。

关键验收样本：

- 低位碰撞链：`IC-9000000016` 触发 `SPLIT-0001` + `DOUBLE-0001`（深度 2→3），迁移 `IC-9000000004`、`IC-9000000012`；`DOUBLE-0001` 中 `B0001` 旧槽 `[0]` 映射新槽 `[0, 4]`。
- 翻倍时机链：`IC-9000000064` 触发 `SPLIT-0002` + `DOUBLE-0002`（3→4）；`IC-9000000128` 触发 `SPLIT-0003` + `DOUBLE-0003`（4→5）；最近批次 `IC-9000000096` 触发 `SPLIT-0011` + `DOUBLE-0004`（5→6）。
- 目录已足够深时的普通分裂：`IC-9000000017` 触发 `SPLIT-0004`，无目录翻倍；`B0002` 的别名槽 `[1,5,9,13]` 按第 2 位更新到保留桶和 `B0008`。
- 分裂中途双读：`MID-MIG-SPLIT-0001-IC-9000000004` 为 `ONLY_NEW_HIT`；`MID-PTR-SPLIT-0001-IC-9000000004` 为 `ONLY_OLD_HIT`。
- 重复/位置冲突：`IC-9000000032` 在 `BATCH-02` 有重复旧报告和最新修正；`history --barcode IC-9000000032` 可看到冲突、首次路由 `B0001`、`SPLIT-0002/0003` 保留和 `SPLIT-0011` 迁入 `B0015` 的完整历史。

## 扩容稳定性结论

程序区分两个概念：

- **本次输入重放已收敛**：所有超限桶都已分裂，最终无超容量桶、无不变量错误、47 条真值全部一致。
- **长期增长不收敛**：只要交接插入持续，可扩展哈希会继续增加桶；局部深度等于目录深度的桶再次溢出时必须翻倍目录。当前 `B0001`、`B0015` 位于目录深度边界；`B0002`、`B0005`、`B0008`、`B0009`、`B0010`、`B0011` 等已达到容量 4，下一条匹配记录会触发分裂。完整压力原因见 `output/12_bucket_utilization.csv`、`output/adjudication_report.json` 的 `stability.unconverged_buckets` 和 SQLite `stability_summary`。

## 输出产物

`output/` 中：

- `adjudication_report.json`：完整机器可读裁决结果；
- `冰芯索引裁决报告.md`：人读报告和谱系摘要；
- `01_final_buckets.csv`：最终桶局部深度、记录数、利用率、分裂次数；
- `02_directory_slots.csv`：最终目录槽位到桶的映射；
- `03_bucket_records.csv`：最终逐桶条码与容器位置；
- `04_conflicts.csv`：冲突条码、到达序号、赢家和裁决；
- `05_split_events.csv`、`06_split_migrations.csv`：分裂事件与迁移清单；
- `07_directory_doublings.csv`、`08_directory_slot_mappings.csv`：翻倍前后深度和桶槽位对照；
- `09_query_visibility.csv`：旧/新目录双读与分支判定；
- `10_final_reconciliation.csv`：全量条码最终真值核对；
- `11_discrepancies.csv`：漏检、错指及事件归属；
- `12_bucket_utilization.csv`：容量利用率和压力桶；
- `13_bucket_slot_table.csv`：桶视角的局部深度、记录数和全部最终目录槽位；
- `ice_core_index.sqlite3`：SQLite 状态库；
- `run_manifest.json`：参数、输入文件 SHA-256、输出文件哈希和摘要。

SQLite 主要表包括 `sample`、`container_location`、`sequence_operation`、`conflict`、`resolved_record`、`bucket`、`directory_slot`、`bucket_record`、`directory_doubling`、`bucket_slot_mapping`、`split_event`、`split_record`、`split_pointer_change`、`query_visibility`、`final_reconciliation`、`discrepancy`、`barcode_history`、`stability_summary` 和 `meta`，并提供 `bucket_slot_summary` 视图。

每次重建都会删除并重建 SQLite 表结构，所有 ID 和行顺序均由固定输入与确定性排序生成；`check-repeat` 会比较规范 JSON 哈希和 SQLite `iterdump()` 哈希。

## 代码结构

- `ice_core_adjudicator/sample_generator.py`：固定种子样本生成器。
- `ice_core_adjudicator/hash_index.py`：低位比特目录、桶、翻倍、分裂和快照视图。
- `ice_core_adjudicator/adjudicator.py`：加载、冲突裁决、时间线重放、双读审计、最终核对和稳定性判定。
- `ice_core_adjudicator/persistence.py`：SQLite schema、确定性落库和条码档案查询。
- `ice_core_adjudicator/reports.py`：CSV/Markdown/JSON 输出。
- `ice_core_adjudicator/pipeline.py`、`cli.py`：编排与命令行。
- `tests/test_ice_index.py`：标准库 `unittest` 验收测试。
