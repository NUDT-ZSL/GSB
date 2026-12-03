# 音乐档案分片维护窗口迁移演练工具

纯 Python 3 标准库实现（无第三方依赖），在本地依据固定种子的副本布局、
访问热度偏斜与维护窗口，演练分发节点分片副本的批次迁出、逐批可用性核对、
风险阻断与不可迁移残留处置，并把全部结论写入可回查的持久化账目。

## 目录结构

```
shard_migration_drill/
├── migrator/
│   ├── __main__.py        # python3 -m migrator 入口
│   ├── cli.py             # generate / run / query / verify 子命令
│   ├── model.py           # 输入校验、副本聚合、脆弱分片、驱逐优先级
│   ├── planner.py         # 批次划分（水印+窗口）与逐批可用性风险模拟
│   ├── ledger.py          # 持久化账目、回查索引、验收核对
│   └── datagen.py         # 固定种子演练数据生成
├── tests/test_pipeline.py # 标准库 unittest 测试
└── data/                  # 演练输入与账目输出（运行后生成）
```

## 快速开始

```bash
cd shard_migration_drill
python3 -m migrator generate --data-dir data --inject-inconsistency
python3 -m migrator run    --data-dir data
python3 -m migrator verify --data-dir data
python3 -m migrator query  --data-dir data --shard SHARD-001
python3 -m migrator query  --data-dir data --batch B001
python3 -m unittest discover -s tests
```

`generate` 支持 `--seed --shard-count --node-count --maintenance-node
--window-seconds --inject-inconsistency`。同参数重复生成的
`shards.json / placements.json / heat.json / config.json` 逐字节一致
（文件内不写时间戳），可在已知布局上复算批次结论。

## 输入文件

- `shards.json`：分片编号、大小、声明副本数。
- `placements.json`：每个分片实际持有副本的节点列表。
- `heat.json`：每个分片在统计窗口内的请求数（Zipf 热度偏斜）。
- `config.json`：节点容量/水印、维护节点、窗口长度、迁移带宽。

## 关键规则

### 1. 一致性拒绝与脆弱分片

按分片编号聚合节点归属。声明副本数与实际节点归属不一致、归属表出现
未知分片/未知节点、同一分片重复节点归属、大小不一致等情况都会进入账目
`rejections`，附中文拒绝原因，被拒绝分片不参与排程但绝不静默丢弃。
实际可用副本数为 1 的分片标记为脆弱分片（`fragile_shard_ids`）。

### 2. 驱逐优先级分项

热度按请求量前 25% 划定热点阈值；实际副本数 ≤ 2 视为冗余不足。分层为：

| 分层 | 含义 | 迁出时机 |
| --- | --- | --- |
| 0 | 冷分片-冗余充足 | 最先 |
| 1 | 冷分片-冗余不足 | 次之 |
| 2 | 热点-冗余充足 | 再次 |
| 3 | 热点-冗余不足 | 延后（晚于全部冷分片） |
| 4 | 脆弱单副本 | 最后，独立成批并被风险阻断 |

优先级分项（分值越高越需要保护、越延后）：

```
priority = 0.4 * heat_score + 0.4 * redundancy_score + 0.2 * fragile_penalty
heat_score       = requests / max_requests
redundancy_score = 1 / 实际副本数
fragile_penalty  = 1（仅单副本）否则 0
```

排序键为 `(分层, 优先级升序, 分片编号)`，每个副本在账目 `eviction_order`
中记录分项数值、分层、热点阈值与中文 `rationale`，便于人工复核。

### 3. 批次划分

贪心装入批次，约束为：

- 每批迁出字节量 ≤ `batch_byte_watermark`（维护节点容量水印）；
- 累计迁移时长 ≤ `window_seconds`，时长 = `字节量 / 迁移带宽`；
- 脆弱单副本分片强制进入独立尾批，避免与安全副本混批连坐；
- 单副本超水印或窗口已耗尽时直接进入残留，并附判定依据。

每个批次记录字节量、预估时长、累计时长、窗口剩余及中文比较结论。

### 4. 逐批可用性风险模拟

按批次推进副本归属视图：若批次中某分片在维护节点上是唯一可用副本，
迁出后可用副本归零、请求无法命中，则该批次标记为风险批次并整体阻断，
批次内副本全部转入残留（`availability_risk_blocked` /
`blocked_with_risk_batch`），归属视图不更新；安全批次才真正迁出并更新视图。

### 5. 残留处置与最终核对

残留原因码与建议：

- `exceeds_watermark`：调高水印或拆分副本后再迁；
- `window_exhausted`：延后维护窗口；
- `availability_risk_blocked` / `blocked_with_risk_batch`：先扩充副本再排程。

残留清单只含未迁出副本，与已执行批次严格无交集。最终核对维护节点上
剩余副本是否全部已在残留中标记（无未标记必需副本）。

## 持久化账目与回查

`data/maintenance_ledger.json` 保存拒绝条目、告警、脆弱分片、
`eviction_order`（含分项与排序依据）、批次（含水印/窗口/风险结论）、
残留处置、最终归属视图、汇总与两个回查索引：

- `index_by_shard`：分片 -> 驱逐排名、分层、优先级、所在批次/残留原因；
- `index_by_batch`：批次 -> 副本列表、字节量、时长、窗口比较与风险分片。

`python3 -m migrator query --shard <编号>` 与 `--batch <编号>` 即返回
该分片为何被排在特定批次，以及该批次的风险结论。

## 验收映射

`verify` 子命令检查并输出每项布尔结论：批次清单覆盖全部待迁副本、
副本互不重复且与残留无交集、每批满足水印、脆弱单副本被阻断延后、
维护节点无未标记必需副本、批次窗口估算均未超窗。
