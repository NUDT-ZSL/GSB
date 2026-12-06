书法研究机构把高清碑帖扫描件切成若干字节分片存放在源站，研究员经边缘节点逐片浏览拓本细节，翻页时会连续请求同一碑帖的分片。边缘节点容量有限，源站回源链路在不同时段带宽与往返时延波动明显，近期研究员浏览热门碑帖时热门分片被长尾分片挤出缓存，反复回源导致翻页等待变长，管理员只能看到总回源次数，说不清是容量不足还是淘汰策略不当。节点保留分片清单、缓存容量与分片元数据、分片访问请求序列、回源链路带宽与往返时延采样、热度统计窗口配置，管理员需要一套本机可反复运行的组件，按分片热度与回源代价分配驻留优先级，逐请求裁定命中或回源，做预取与容量不足时的淘汰，并给逐请求可核对的命中率与回源时延账目。

任务环境与准备：
准备 Linux（WSL Ubuntu） 上的 Python 3 运行环境，安装 NumPy 用于链路采样与回源代价的数值换算。
在工作目录创建组件入口，读取生成器产出的分片清单、访问序列与链路采样文件，运行后在指定输出目录写入快照与账目文件。

业务要求：
1. 解析碑帖分片清单、边缘缓存容量与分片元数据以及访问请求序列，校验每条请求引用的分片在清单中存在且分片长度与校验摘要和元数据一致，输出每个分片的缓存键、字节长度与容量预算表，对引用不存在或元数据冲突的分片输出业务码 E_SHARD_REF 并列出冲突分片。
2. 按可配置的滑动窗口统计各分片访问热度与回源代价，回源代价依据该分片字节数与最近回源链路的带宽、往返时延采样换算为预计回源耗时，输出分片热度排序与回源代价分值，窗口边界处的计入与剔除须按逻辑时刻确定。
3. 依据分片热度与回源代价为各分片计算驻留优先级，热门且回源代价高的分片优先驻留，输出驻留分片集合与每个分片进入该优先级的依据，分片元数据声明的不可缓存标记必须让该分片优先级降到不驻留档。
4. 对访问序列中每次分片请求判定缓存命中或回源，命中时输出命中的分片版本与缓存键，回源时输出回源分片清单与回源发起逻辑时刻，并对相邻请求按预取规则给出被预取分片清单，预取不得改变当前请求的命中结论。
5. 在缓存容量不足以容纳新驻留分片时按优先级淘汰分片，输出被淘汰分片清单与淘汰后仍驻留集合，同一优先级下按最近最少使用裁定，淘汰后遗留下的碎片不得使容量预算与驻留分片字节之和出现不一致。
6. 逐请求汇总命中率与回源时延账目，回源时延由分片字节数与该时刻链路采样换算，输出按碑帖与分片类别分组的命中率，标记命中率低于配置阈值的分片类别并给出该类别中的高频回源分片。
7. 提供确定性样本生成器，按固定种子构造分片元数据、带热区与长尾两类访问模式的请求序列以及回源链路带宽与时延采样，并在生成时内嵌每个分片是否热点、每次请求应命中或应回源的真值，使采样结果在重复执行中逐字节一致。
8. 把逐分片缓存归属、逐请求命中或回源决策、淘汰记录与命中率回源时延账目持久化为带版本号的快照，重放同一访问序列得到相同账目，快照版本变化时可识别并区分新增与被覆盖的记录。

验收：
以生成器真值逐请求核对命中或回源与淘汰顺序，冷热两类样本命中率差异方向正确，快照重放账目一致。

---

# 实现与运行说明

本仓库已实现上述任务的本机可重复组件，入口为 `main.py`，包代码位于 `stele_cache/`，回归测试位于 `tests/`。

## 环境与一键验收

```bash
python3 -m pip install -r requirements.txt
python3 main.py demo
```

`demo` 会用固定种子 `20261207` 生成 `samples/hot_zone` 与 `samples/long_tail`，运行到 `outputs/`，再对照 `truth.json` 核对逐请求决策、版本、缓存键、预取和淘汰顺序，并执行字节级重放。当前固定种子结果为：

- 热区样本命中率约 `0.8203`；
- 长尾样本命中率约 `0.2000`；
- 两套样本真值、预算恒等式和重放哈希均通过。

也可以分步执行：

```bash
python3 main.py generate --output-dir samples --seed 20261207
python3 main.py run -i samples/hot_zone -o outputs/hot_zone
python3 main.py verify -i samples/hot_zone -o outputs/hot_zone
python3 main.py run -i samples/long_tail -o outputs/long_tail
python3 main.py verify -i samples/long_tail -o outputs/long_tail
python3 -m pytest -q
```

退出码：`0` 成功或核对通过；`1` 核对失败；`3` 输出 `E_SHARD_REF`；`4` 输入结构或内部错误。

## 输入文件

每个数据集目录包含：

- `cache_config.json`：容量、滑动窗口、评分权重和档位、预取、淘汰与命中率阈值。
- `shard_manifest.json`：分片 ID、碑帖、类别、序号、字节长度、SHA-256 摘要和载荷路径。
- `shard_metadata.json`：分片版本、长度、摘要、`cacheable`、碑帖和类别。
- `requests.jsonl`：按文件顺序处理的请求，使用 `seq` 与整数逻辑时刻 `logical_time_ms`。
- `link_samples.jsonl`：逻辑时刻、带宽 `bandwidth_bps` 和往返时延 `rtt_ms` 采样。
- `truth.json`：热点分片、不可缓存分片、逐请求期望决策和期望淘汰顺序。
- `shards/*.bin`：生成器产生的确定性载荷；校验时会重新计算 SHA-256。

引用不存在、清单与元数据长度/摘要冲突、载荷摘要不一致等情况会写入 `validation_report.json`，业务码固定为 `E_SHARD_REF`，并列出 `conflict_shard_ids` 与逐条 `conflicts`。

## 策略语义

- 滑动窗口默认采用 `(t-window_ms, t]`：左边界时刻的事件剔除，右边界当前请求计入；配置 `window_boundary="include_start"` 时采用闭左边界。所有判定均使用逻辑时刻。
- 回源代价使用 NumPy 换算：`cost_ms = rtt_ms + length_bytes * 8 / bandwidth_bps * 1000`，链路取请求时刻之前最近的采样。
- 热度为窗口访问次数，代价为上述预计回源毫秒；两者按饱和尺度归一化后加权得到 `priority_score`，再映射到 `P3_HIGH_PRIORITY`、`P2_MEDIUM_PRIORITY`、`P1_LOW_PRIORITY`。
- `cacheable=false` 的分片有效优先级强制为 `0`，档位强制为 `P0_NON_RESIDENT`，只回源、不进入缓存，也不参与预取准入。
- 缓存键为 `stele:<stele_id>:shard:<shard_id>:v<version>`；命中输出 `hit_cache_key` 与 `hit_version`。
- 每个请求先裁定当前命中/回源，再按相邻下一请求且同碑帖的规则生成预取；预取不改变当前请求结论，只可能使后续相邻请求以 `prefetch` 来源命中。
- 容量不足时按优先级档位淘汰；同档位按最近最少使用（访问顺序号、请求序号、逻辑时刻）裁定。整分片驻留保证 `cache_capacity_bytes = resident_bytes + free_bytes` 且驻留字节等于各分片长度之和。
- 账目按 `(stele_id, category)` 和类别聚合命中率；低于配置阈值的组/类别会被标记，并列出该类别高频回源分片。

## 主要产物

- `shard_budget_table.json`、`shard_budget.csv`：每个分片的缓存键、长度、摘要、优先级、窗口热度、代价分值和驻留状态。
- `capacity_budget.json`：容量预算、驻留集合、字节恒等式和碎片空闲字节。
- `heat_ranking.json`、`priority_plan.json`：热度/代价排序、分数依据、优先级档位和驻留集合。
- `request_decisions.jsonl`：逐请求决策、命中版本/键、回源清单与发起时刻、预取清单、淘汰记录和淘汰后集合。
- `request_accounts.jsonl`：逐请求命中率累计值、回源时延、字节、链路采样、预取代价和淘汰分片。
- `prefetch_events.jsonl`、`window_boundary_events.jsonl`：预取动作审计与窗口边界剔除事件。
- `evictions.jsonl`、`eviction_summary.json`：逐条淘汰记录、有序淘汰顺序、触发批次和最终驻留集合。
- `accounts.json`：总账目、碑帖/类别分组、低阈值标记和高频回源分片。
- `cache_ownership.json`：逐分片缓存归属、版本、键、准入来源和当前优先级。
- `cache_snapshot.json`：带 `snapshot_format_version` 与内容哈希 `snapshot_revision` 的完整版本化快照。
- `snapshots/snapshot_<revision>.json`、`snapshot_history.json`：内容寻址快照副本与修订历史。
- `snapshot_diff.json`：与上一快照的记录级比较，区分新增、覆盖、删除和未变记录，并标记格式版本变化。
- `verification_report.json`：真值核对、淘汰顺序、预算恒等式和重放哈希结果。

## 代码位置与测试

```text
main.py
stele_cache/cli.py         # generate/run/validate/verify/demo
stele_cache/generator.py    # 固定种子样本与真值
stele_cache/dataset.py      # 加载与 E_SHARD_REF 校验
stele_cache/link.py         # NumPy 链路代价换算
stele_cache/scoring.py      # 窗口、热度、代价和优先级
stele_cache/cache.py        # 优先级 + LRU 缓存
stele_cache/accounts.py     # 命中率与回源账目
stele_cache/pipeline.py    # 模拟和产物落盘
stele_cache/snapshot.py    # 快照差异
stele_cache/verify.py      # 真值与重放核对
tests/test_stele_cache.py   # 10 个回归/集成测试
scripts/run_demo.sh         # 一键脚本
```

验收命令 `python3 main.py verify` 会把当前输出与两次全新临时重放比较；`python3 -m pytest -q` 覆盖窗口边界、错误码、不可缓存、LRU 淘汰顺序、预算恒等式、预取隔离、快照差异和冷热剖面方向。
