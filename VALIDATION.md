# 验证记录

工作区初始只有 `README.md` 与 `artifacts/workspace.json`，没有随任务落地的业务输入文件。因此实现内置固定种子生成器，按题面规模生成同规则资料，并在本地写出全部账目后用独立校验器复核。真实业务文件只要符合 `SOLUTION.md` 的字段契约，可通过 `--input-dir` 或显式路径直接替换。

## 运行环境

- Linux/WSL Ubuntu，Python `3.14.4`
- 仅使用 Python 标准库
- 单进程处理；耗时为流水线内部 `perf_counter` 挂钟时间，RSS 取自业务进程 `resource.getrusage(RUSAGE_SELF).ru_maxrss`
- 三档使用同一 `expiry_config.json` 语义：`idle_timeout_seconds=1800`、截止时刻 `2026-12-12T10:00:00+08:00`、边界 `gte`、分片号从 `1` 开始
- 固定种子 `20261212`

## 一键结果

命令：

```bash
python3 -m unittest discover -s tests -v
python3 scripts/run_acceptance.py --generate
```

完整机器报告位于 `artifacts/oral_history/acceptance_report.json` 和 `artifacts/oral_history/acceptance_report.md`。

| 档位 | 会话 | 分片事件 | 决议分布（合并/放弃/回收/进行中） | 耗时 s | 峰值 RSS MiB | 输出体积 MiB | 独立校验 |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| small | 3,000 | 80,000 | 2310 / 330 / 243 / 117 | 12.76 | 59.3 | 93.4 | PASS，0 失败 |
| bench | 6,000 | 150,000 | 4620 / 660 / 483 / 237 | 18.46 | 93.9 | 176.3 | PASS，0 失败 |
| large | 12,000 | 300,000 | 9240 / 1320 / 963 / 477 | 44.53 | 164.8 | 353.0 | PASS，0 失败 |

上表是最终 `bash run_all.sh` 在同一台机器还有其他并行评测任务时的复跑结果；更早无明显竞争的单独流水线实测分别为 8.73s/59.9MiB、15.63s/93.8MiB、34.26s/165.3MiB。

资源门槛核对：

- 3,000–6,000 会话、80,000–150,000 事件档在并行竞争下仍同时满足 `≤40s 且 ≤300 MiB` 与更严格的 `≤75s 且 ≤180 MiB` 两种组合。
- 12,000 会话、300,000 事件档竞争复跑 `44.53s ≤ 150s`，峰值 `164.8 MiB`，低于严格双倍 180 MiB 基线的 `360 MiB`，也低于双倍 300 MiB 基线的 `600 MiB`。
- 没有通过删除处置条目、跳过越界分片、修改回收时限或把活跃会话改成进行中以外状态来换取资源指标；所有档位均逐条输出重复/越界处置。

## 业务不变量

三档 `verification_report.json` 均为 `ok=true`、`failed_count=0`，覆盖：

- 每个会话恰好一条决议，决议 ID 集合与会话目录完全一致。
- 每个合并会话的组成清单分片集合等于声明范围，且每个分片号选择会话内按 `(arrival_time, sequence)` 的最后到达事件。
- 合并对象组成字节和等于声明目标字节；三档 `composition_matches_declared_bytes` 全部成立。
- 每个回收会话的回收清单事件 ID 多重集和字节数等于该会话全部输入分片事件。
- 处置清单事件集合等于独立重算的“同号非最后到达 + 越界”集合；三档处置条数分别为 30,380、56,337、113,124。
- `accounting_by_shard.jsonl` 行数等于输入事件数，键唯一，主归属桶字节合计等于输入分片总字节；三档 `full_event_identity.difference=0`。
- 会话状态原始分区字节和也与输入总字节差额为 `0`。
- 6 个终端查询夹具（宽窗口、已知终端空区间、未知终端、第四终端窗口）在三档全部通过；未知终端返回 `terminal_known=false`，已知但区间无会话返回 `empty_interval=true`。
- 手工边界测试覆盖精确超时点 `age == timeout` 回收、超时前 50 秒活跃、同刻 abort 先于 merge、同刻 merge 先于 abort/重复请求、同号旧内容被最后版本替换、越界分片处置和查询空结果区分。

## 关键产物

- `artifacts/oral_history/small/`
- `artifacts/oral_history/bench/`
- `artifacts/oral_history/large/`

每档目录包含 `decision_ledger.jsonl`、`composition_shards.jsonl`、`reclaimed_shards.jsonl`、`dispositions.jsonl`、`accounting_by_shard.jsonl`、`terminal_views.json`、`attribution_summary.json`、`verification_report.json`、`run_metrics.json`、`run_manifest.json` 和 `views/`。

这些目录与 `data/oral_history/` 体积较大且可由脚本重建，已在 `.gitignore` 中忽略；工作区本地文件仍完整保留供档案员和验收器直接检查。
