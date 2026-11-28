# 餐饮订单库在线拆分迁移实验

本项目在本地用 Python 3 标准库模拟午市高峰的订单库改造：

- 点单终端继续向旧版扁平结构写入；
- 厨房出餐屏直接读取并更新新版订单明细；
- 迁移器把扁平订单拆成 `orders` 订单头与 `order_items` 菜品明细，并补齐 `kitchen_batch`；
- 数据迁移、逻辑时刻事件、兼容视图切换与迁移位点在同一 SQLite 事务中提交；
- 支持批次失败、提交前中断、提交后中断、逆序回滚和从位点续算；
- 用独立全量重建库逐订单、逐明细比对最终结果。

实现只使用 `sqlite3`、`json`、`hashlib`、`argparse`、`decimal` 等标准库，不安装第三方包，也不依赖运行前已有的数据文件。

## 快速开始

在 WSL Ubuntu 的当前目录执行：

```bash
python3 --version
python3 migration.py demo
```

`demo` 会自动完成：

1. 用固定种子 `20261129` 重建三份 schema、扁平订单快照和 8 条并发事件；
2. 运行一次无故障全量迁移，并生成独立全量基准；
3. 重置迁移库，向批次 3 注入失败；
4. 从位点续算，并向批次 4 注入提交前中断；
5. 逆序回滚批次 3、2、1 到 `committed_batch=0`，同时恢复旧版兼容视图；
6. 从批次 1 续算到批次 5；
7. 将迁移结果分别与独立基准、干净全量迁移结果逐订单逐明细比对。

结束时会打印六个检查项。全部为 `true` 表示验收通过。当前固定数据的结果哈希为：

```text
6e176525880461c131ef40adbcab894672ef15e5b967975e02f66a6c008a50b5
```

## 分步运行

```bash
# 生成确定性的三份 schema、快照、事件流和初始迁移库
python3 migration.py init

# 输出字段映射、关系拆分和每批视图切换计划
python3 migration.py plan

# 全量迁移
python3 migration.py migrate

# 与独立全量基准比对
python3 migration.py verify

# 查看位点、视图代际、哈希、未来批次残留和孤儿明细
python3 migration.py status
```

故障与恢复命令：

```bash
# 重新开始后，让批次 3 在数据/事件写入后、视图切换前失败
python3 migration.py init
python3 migration.py migrate --fail-batch 3
# 退出码 2；位点仍为 2

# 从批次 3 续算，让批次 4 在提交前中断
python3 migration.py resume --interrupt-batch 4
# 退出码 3；位点仍为 3，批次 4 无半迁移数据

# 逆序撤销批次 3、2、1，并恢复旧版视图
python3 migration.py rollback --to 0

# 从位点 0 续算至全部完成
python3 migration.py resume
python3 migration.py verify
```

也可以模拟已提交批次后的进程中断：

```bash
python3 migration.py init
python3 migration.py migrate --interrupt-after-commit 2
python3 migration.py resume
python3 migration.py verify
```

`rollback --to N` 只允许按已提交批次逆序撤销；每次撤销都会同时删除该批目标数据、恢复事件副作用、删除旁置/拒绝/归属审计记录、恢复旧源行的 `migrated_batch`、恢复位点和对应的兼容视图。

## 目标模式

`orders`：

- `order_id`, `order_no`, `channel`, `table_no`, `status`, `created_at`, `note`
- `total_amount_cents`

`order_items`：

- `item_id`, `order_id`, `line_no`, `dish_code`, `dish_name`, `quantity`
- `unit_price_cents`, `line_amount_cents`
- `kitchen_batch`，旧版缺省填充 `KITCHEN-PENDING`

三份版本描述在 `schemas/` 下：

- `v1_opening.json`：早期 POS 扁平表，金额单位为分；
- `v2_delivery.json`：外卖接入期，金额为元，并带配送费、骑手备注、优惠码；
- `v3_redesign.json`：订单头/明细拆表设计，带 `kitchen_batch` 和无落点扩展列。

归一逻辑依据字段语义、类型和名称/描述中的单位线索。元转分使用十进制定点 `ROUND_HALF_UP`，避免浮点误差。目标结构没有落点的 `table_note`、`delivery_fee_yuan`、`rider_note`、`promo_code`、`settlement_note`、`kitchen_station` 会保留在源快照并写入处置清单；事件写入携带这些列时记录到 `sidelined_writes`。

## 批次与视图

批次计划在 `reports/batch_plan.json`：

- 按 `legacy_orders.row_id` 连续区间分批，区间边界对齐订单，避免同一历史订单拆到多个批次；
- 最后一批覆盖未来追加的旧版暂存行；
- 每批明确 `switch_at`、源行范围、切换前后 POS/厨房可见结构；
- 完整批次事务顺序为：

```text
BEGIN IMMEDIATE
  -> 迁移本批源行
  -> 切换 pos_orders 兼容视图
  -> 通过新视图消费逻辑时刻 <= switch_at 的事件
  -> 中断注入点（可选）
  -> 写入迁移位点/批次审计
COMMIT
```

SQLite 单写者临界区使视图 DDL、数据和位点一起提交。批次进行期间到达的写入在事务边界排队，视图切换后通过新视图消费；因此不存在点单同时落在旧、新两个视图之间的无归属窗口。批次失败注入发生在视图切换前，事件保持未消费；提交前中断注入发生在事件消费后，事务会把数据、事件副作用和视图 DDL 一并撤销。

旧 POS 始终写入固定的 `pos_orders` v1 兼容视图。首批提交前该视图投影 `legacy_orders`；提交后切换为 `orders + order_items` 的 v1 投影，并通过 `INSTEAD OF INSERT` 触发器完成拆分写入。厨房应用直接访问目标表。

## 冲突与旁置

典型处置：

- 无 `order_id` 的明细：整行进入 `quarantine_items`，原因 `ORPHAN_DETAIL`，不写非空外键；
- 元金额损坏但单价和数量可信：按单价 × 数量重算行金额并记录冲突；
- 单价不可解析：整行旁置，不猜测；
- 同一订单头字段多值：取最小源 `row_id` 的非空值，冲突详情入报告；
- 订单含旁置明细：订单总额按已迁移有效明细重建；
- 事件缺 `order_id`：整条拒绝，原事件进入 `rejected_writes`；
- 事件带无落点列：可迁移字段继续写入，原列值进入 `sidelined_writes`。

`reports/dispositions.json` 和 `reports/dispositions.md` 会列出列级、行级、事件级处置，并检查是否存在“已标记迁移但既无目标行也无旁置记录”的半迁移源行。

## 输出文件

| 文件 | 内容 |
|---|---|
| `schemas/*.json` | 三份原始版本描述 |
| `seed/legacy_orders.jsonl` | 固定种子扁平快照 |
| `seed/events.jsonl` | 按逻辑时刻到达的 POS/KDS 事件 |
| `seed/manifest.json` | 种子、计数和输入文件 SHA-256 |
| `state/orders.db` | 迁移库、位点、批次审计、兼容视图 |
| `state/baseline.db` | 独立全量重建基准 |
| `state/clean_full.db` | 无故障全量迁移结果，用于恢复后对照 |
| `reports/schema_mapping.json/.md` | 字段来源、单位换算、关系映射、无落点列 |
| `reports/batch_plan.json` | 批次范围、时间、视图前后结构与事务边界 |
| `reports/write_attribution.jsonl` | 每条并发写入的目标归属、换算和语义保留结论 |
| `reports/dispositions.json/.md` | 不可迁移列、冲突行、拒绝/旁置及半迁移检查 |
| `reports/verification_clean.json` | 干净全量迁移 vs 独立基准 |
| `reports/verification_resumed.json` | 回滚续算 vs 独立基准 |
| `reports/clean_vs_resumed.json` | 回滚续算 vs 干净全量迁移 |
| `reports/rollback_resume.json` | 控制事件、批次尝试、逆序回滚记录、最终位点一致性 |
| `reports/run_summary.json/.md` | 最终验收摘要 |

比对结果会列出不一致订单号、明细 `(order_id, line_no)`、首个差异字段、期望值和实际值，并单独检查目标中的孤儿明细、金额乘除关系和厨房批次默认值填充。

## 自动化测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖完整 `demo`、固定种子重复运行、局部逆序回滚后续算，以及再次与独立基准比对。

## 代码结构

- `migration.py`：命令行入口；
- `kitchen_migration/schema.py`：三份 schema 与归一映射；
- `kitchen_migration/generator.py`：快照、事件、批次计划；
- `kitchen_migration/normalize.py`：拆分、金额换算、冲突裁决；
- `kitchen_migration/database.py`：目标库、兼容视图、事务迁移、回滚；
- `kitchen_migration/baseline.py`：独立全量重建；
- `kitchen_migration/verify.py`：逐订单逐明细比对；
- `kitchen_migration/reports.py`：审计与处置报告；
- `kitchen_migration/workspace.py`：完整验收编排。
