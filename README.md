# SQLite 在线索引内核

连锁餐饮门店的数据库管理员要在营业高峰期间为订单库新增索引：订单头按门店标识与营业日期、菜品明细按菜品编码建立索引，而点单与出餐写入不能停顿。本项目管理一个纯标准库实现的 SQLite 在线索引内核，用确定性样本验证快照扫描、变更捕获、提交序回放、短锁切换、逐分区校验修复和中断恢复。

## 快速开始

环境只需要 Python 3.10+，不安装第三方包：

```bash
python3 main.py
```

默认命令等价于：

```bash
python3 main.py demo --workdir runtime
```

它会重建 `runtime/orders.db`，生成固定种子样本和事件流，完成在线索引构建，并把机器可读报告写到 `runtime/report.json`、摘要写到 `runtime/report.txt`。全部核对通过时退出码为 0。

只生成样本：

```bash
python3 main.py prepare --workdir runtime
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 项目结构

```text
main.py                         CLI 入口
config/index_definitions.json   索引、键排序规则与查询定义
order_index/config.py           定义加载与 SQL 标识符校验
order_index/sample.py           固定种子样本、CDC 触发器和事件流
order_index/builder.py          WAL 快照扫描、断点与提交序回放
order_index/writer.py           并发事务写入、唯一键准入和在线维护
order_index/gate.py             公平短写锁
order_index/index_store.py      实体化索引表与唯一键裁决
order_index/query.py            三阶段查询计划与可见性
order_index/verifier.py         独立基线重扫、逐分区比对和局部修复
order_index/pipeline.py         全流程编排与报告
tests/test_pipeline.py          完整流程、并发裁决和恢复测试
```

## 索引定义

`config/index_definitions.json` 中配置了三个索引：

- `orders_store_date`：订单头按 `(store_id, business_date)` 建非唯一索引。
- `items_dish_code`：菜品明细按 `dish_code` 建 `NOCASE` 非唯一索引。
- `items_order_dish_unique`：菜品明细按 `(order_id, dish_code)` 建 `NOCASE` 唯一索引，用于重复点单裁决。

键列支持 `BINARY`、`NOCASE`、`RTRIM` 排序规则和 `ASC`/`DESC` 顺序。索引数据存放在独立的 `_oidx_<id>` 表，并在该表上创建真实 SQLite lookup/unique 索引；查询计划会显示实际命中的索引名。

## 构建流程

1. **快照扫描**：用独立只读连接在 WAL 下开启读事务，记录快照事务位点和变更位点；按 `row_id` 分块顺序扫描，每块把索引条目和扫描游标放在同一写事务里提交。扫描期间另一个写连接可继续提交订单和菜品变更。
2. **变更捕获**：基表触发器把插入、更新、删除连同旧/新键值写入 `_cdc_log`，事务编号来自同事务的 `_cdc_txn` 序号。扫描结束后按键列判断事件是需插入、需删除、键值变更还是无关键列变化的冗余事件。
3. **提交序回放**：按 `(txn_id, change_id)` 顺序消费快照位点后的日志。同一行在一个回放批次中的多次变更按提交顺序执行，并在审计中合并为一条净变更；已正确、无净效果或删除不存在条目的变更记为跳过。
4. **短锁切换**：回放追平日志后，构建器持有公平写锁，在一个不可分割的 SQLite 事务中写入切换标记并把所有索引状态改为 `READY`。切换期间到达的写入按票号阻塞，释放后逐笔恢复；同一唯一键的重复写入按实际提交顺序保留先到者、拒绝后到者。
5. **在线校验与局部修复**：状态可用后，对基表做独立全量重扫，写入 `_baseidx_<id>` 基线表，再按稳定哈希分区逐键比较 `(row_id, key)`。缺失、陈旧、分区唯一性以及基表唯一冲突都会进入报告。只删除并重建受影响分区，其他分区保持不动。
6. **查询可见性**：构建前和构建中索引状态不是 `READY`，查询走基表；切换事务完成后查询走实体化索引。报告同时记录切换前、切换后的探针查询，避免看到半成品索引。
7. **中断恢复**：扫描游标、回放游标、事件游标、索引条目和进度在同一个 SQLite 事务中提交。进程退出后重新打开文件库即可从已提交断点继续；重启后的新读事务会结合首个变更日志的旧键值，重建未扫描区间在最初快照中的观察结果，因此扫描账目也能保持一致。

## 中断恢复演示

模拟扫描阶段退出：

```bash
python3 main.py demo --workdir crash_scan --simulate-crash scan --crash-after 2
# 退出码 75，断点已持久化
python3 main.py resume --workdir crash_scan
```

模拟回放阶段退出：

```bash
python3 main.py demo --workdir crash_replay --simulate-crash replay --crash-after 2
python3 main.py resume --workdir crash_replay
```

完整构建和恢复构建的最终报告除 `recovery` 元数据外逐字段一致；最终索引与独立基线、基表全量结果一致。

## 报告内容

`runtime/report.json` 的主要字段：

- `snapshot_scan`：快照位点、各索引扫描区间、扫描行数、初始条目数、扫描期变更日志数。
- `change_capture`：按索引分类的需插入、需删除、键值变更和冗余事件。
- `replay`：回放前后条目数、差异、实际净写入数、被合并/跳过清单、准入拒绝依据。
- `switch`：可用事务位点、切换期间阻塞事件、恢复执行状态及切换前后查询探针。
- `before_queries` / `during_queries` / `after_queries`：执行计划、命中索引、扫描行数和结果行。
- `verification`：独立基线、修复前逐分区差异、实际重建分区、修复后结果。
- `replay_order_check`：源变更提交序单调性和回放游标完整性。
- `final_checks`：无缺失、无陈旧、唯一约束、提交序、切换原子可见性总核对。

## 预期结果

固定种子下：快照扫描初始条目为 420，扫描期变更日志为 8 条；切换时两个同唯一键并发写入被短锁阻塞，先提交的条目保留，后提交的写入被拒绝。收尾阶段注入一次绕过在线维护的基表更新，校验器只定位并重建 `orders_store_date` 的受影响分区，最终缺失、陈旧和唯一性违规均为 0。
