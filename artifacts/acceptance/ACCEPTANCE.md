# 验收证据摘要

本目录保存本机实际运行生成的 JSON 报告。所有命令均在 Linux/WSL Ubuntu、Python 3.14.4 下执行；内核仅使用 Python 标准库，测试使用已安装的 pytest 9.2.0。

## 复现命令

```bash
bash scripts/verify.sh
python3 main.py demo --scale stress --data-dir .bench/stress --output .bench/stress-out --stress
python3 main.py demo --scale burst --data-dir .bench/burst --output .bench/burst-out
```

大型 `.bench/` 中间目录可在归档报告后删除；仓库内代码和本目录报告不依赖这些临时数据。

## 结果矩阵

| 证据文件 | 场景 | 规模 | 核心结果 |
| --- | --- | --- | --- |
| `smoke-validation.json` | 标准 smoke/非压力 | 12,024 条到达、8 分区、3 组、约 2 分钟 | `passed=true`、`core_passed=true`；曲线偏差 0、债务偏差 0、饥饿窗口 0、心跳缺失/超 15 秒 0、跨分区重复 0；内核帧 P95=238 ms，峰值 RSS=32.14 MiB，同时满足 800 ms/512 MiB 与 1500 ms/384 MiB 组合 |
| `stress-validation.json` | 2× 入流、`batch_archive` 能力 0.6×、回退注入 | 700,096 条到达、24 分区、4 组、30 分钟 | `passed=true`（stress 模式）；172,896 个曲线时刻偏差 0；债务偏差 0；饥饿窗口 0；17,376 条心跳零缺失、首投最大 250 ms；1 次回退重开 67 个去重位点且账目一致；跨分区重复 0；内核在线帧 P95=238 ms（≤2000 ms）；压力窗口持续上升组次 0 |
| `burst-threshold-validation.json` | 60 万级突发阈值与消退 | 600,048 条到达、16 分区、3 组、20 分钟 | `core_passed=true`；3 个组次触发阈值；3/3 在 3 分钟内恢复下降、10 分钟内降至触发值 50% 以下；持续上升超过 3 分钟组次 0；曲线/债务/配额/饥饿/心跳/跨分区全部为 0 违规；内核帧 P95=1196 ms |

`scripts/verify.sh` 实际退出码为 0，包含 `python3 -m compileall`、`pytest -q`（3 个测试通过）、smoke `demo` 与独立 `validate`。

## 要求对应

- 要求 1：`backlog_curve.csv` 与 `auditor.py` 的独立到达/确认累加逐时刻比较；三份报告的 `curve_mismatch_moments` 均为 0，重复确认不计入第二次。
- 要求 2：`burst-threshold-validation.json` 的 `episodes` 显示 `decay_failures=0`、`half_life_failures=0`、`sustained_rise_group_episodes=0`；每轮投递受 `quota_max` 与 `total_slots` 检查，违规数为 0。
- 要求 3：三份报告 `starvation_windows=0`；心跳由最高优先级选择并写入 `observed_deliveries.jsonl`/`delivery_records.jsonl`，`missing_heartbeats=0`、`stale_heartbeats_over_15s=0`。
- 要求 4：`round_decisions.csv` 每轮每组只有一条生效配额记录；`debt_mismatch_group_rounds=0`；每行 `basis` 保存公平向量、消退向量、最终选择和触发事件。
- 要求 5：压力报告包含一次目标分区回退，`rollback.inconsistent_groups=0`，`reopened_sites=dedup_backlog_adjustments=67`；`cross_partition_duplicate_messages=0`。
- 要求 6：smoke 报告中两个资源/时延组合均为 `pass=true`；正式 60 万级非压力输入可通过 `python3 main.py run <input> -o <out> --profile compact` 单独测量内核进程 RSS，避免把同进程生成器峰值计入。
- 要求 7：stress 报告 `combinations.stress_p95_2000.pass=true`，且 `stress.sustained_rise_groups=0`；未丢弃摘要、未隐藏失败，失败和回退均进入事件与对账。
- 要求 8：`round_decisions.csv`、`backlog_curve.csv`、`group_backlog_curve.csv`、`delivery_records.jsonl`、`observed_deliveries.jsonl` 和 `rollback_reconciliation.jsonl` 提供组/分区/轮次/消息级回查；`report.md` 与 CLI `query` 支持按组、分区、消息类型和轮次追溯。

## 规模说明

生成器支持题面全部范围：消息 60 万–250 万、分区 8–48、组 3–12、逻辑时长 20–90 分钟。已实际运行并归档 60 万与 70 万级场景；`max` 档位提供 250 万/48/12/90 分钟确定性生成配置。内核采用流式 JSONL/CSV 输出和 SQLite 位点索引，不在内存中保存全部消息对象。
